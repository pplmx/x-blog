#!/usr/bin/env python3
"""Verify a walletless publication manifest envelope offline.

Inputs are the JSON envelope returned by `/api/posts/{slug}/manifests/latest`
(or a saved manifest file) and the keyring file from
`/api/publication-manifests/keyring` (or one or more `--public-key` pairs).
An optional `--ledger` file from `/api/publication-manifests/ledger` verifies
the local signed ledger chain and the manifest's inclusion in it. `--bundle
FILE` verifies a self-contained bundle from `/api/publication-manifests/bundle`
(embedded keyring, ledger, and all manifests). An optional `--checkpoint` file
from `/api/publication-manifests/ledger/latest` detects ledger truncation or
rewrites relative to a previously saved checkpoint. Only public data is needed;
no private key or network access is required.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode((value + "=" * (-len(value) % 4)).encode("ascii"))


def load_json(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_manifest_signature(canonical: bytes, signature_b64: str, public_key_b64: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(b64url_decode(public_key_b64))
        key.verify(b64url_decode(signature_b64), canonical)
        return True
    except InvalidSignature, ValueError, TypeError:
        return False


def verify_ledger_chain(
    document: object,
    keys: dict[str, str],
    *,
    allow_empty: bool = False,
) -> tuple[list[str], list[str], set[tuple[str, int, str]]]:
    checks: list[str] = []
    errors: list[str] = []
    identities: set[tuple[str, int, str]] = set()
    if not isinstance(document, dict):
        return [], ["ledger must be a JSON object"], identities
    if document.get("schema_version") != "xblog.publication-ledger.v1":
        errors.append("ledger schema_version is unsupported")
    entries = document.get("entries")
    if not isinstance(entries, list) or (not entries and not allow_empty):
        errors.append("ledger entries must be a non-empty list")
        return checks, errors, identities
    previous_hash: str | None = None
    for index, item in enumerate(entries):
        context = f"ledger.entries[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{context} must be a JSON object")
            previous_hash = None
            continue
        if item.get("schema_version") != "xblog.publication-ledger-entry-envelope.v1":
            errors.append(f"{context}.schema_version is unsupported")
        entry = item.get("entry")
        if not isinstance(entry, dict):
            errors.append(f"{context}.entry must be a JSON object")
            previous_hash = None
            continue
        canonical = canonical_json_bytes(entry)
        entry_hash = hashlib.sha256(canonical).hexdigest()
        if item.get("entry_hash") != entry_hash:
            errors.append(f"{context}.entry_hash does not match the canonical entry bytes")
        if entry.get("schema") != "xblog.publication-ledger-entry.v1":
            errors.append(f"{context}.entry.schema is unsupported")
        if entry.get("canonicalization") != "xblog-canonical-json-v1":
            errors.append(f"{context}.entry.canonicalization is unsupported")
        if entry.get("event") != "manifest.issued":
            errors.append(f"{context}.entry.event is unsupported")
        if entry.get("sequence") != index + 1:
            errors.append(f"{context}.entry.sequence must be {index + 1}")
        expected_previous = None if index == 0 else previous_hash
        if entry.get("previous_entry_hash") != expected_previous:
            errors.append(f"{context}.entry.previous_entry_hash does not match the prior entry")
        signature = item.get("signature")
        if not isinstance(signature, dict):
            errors.append(f"{context}.signature must be a JSON object")
        else:
            if signature.get("algorithm") != "Ed25519":
                errors.append(f"{context} unsupported signature algorithm")
            key_id = signature.get("key_id")
            if isinstance(key_id, str) and entry.get("key_id") != key_id:
                errors.append(f"{context} key_id mismatch")
            public_key = keys.get(key_id) if isinstance(key_id, str) else None
            if not public_key:
                errors.append(f"{context} no public key for key_id {key_id!r}")
            elif not verify_manifest_signature(canonical, str(signature.get("value", "")), public_key):
                errors.append(f"{context} Ed25519 signature verification failed")
        posted = entry.get("post")
        if not isinstance(posted, dict):
            errors.append(f"{context}.entry.post must be a JSON object")
        else:
            post_slug = posted.get("slug")
            post_version = posted.get("manifest_version")
            post_sha = posted.get("manifest_sha256")
            if not isinstance(post_slug, str) or not post_slug:
                errors.append(f"{context}.entry.post.slug is invalid")
            if isinstance(post_version, bool) or not isinstance(post_version, int) or post_version < 1:
                errors.append(f"{context}.entry.post.manifest_version is invalid")
            if not isinstance(post_sha, str) or len(post_sha) != 64:
                errors.append(f"{context}.entry.post.manifest_sha256 is invalid")
            elif (
                isinstance(post_slug, str)
                and post_slug
                and isinstance(post_version, int)
                and not isinstance(post_version, bool)
            ):
                identities.add((post_slug, post_version, post_sha))
        previous_hash = entry_hash
    if not errors:
        checks.append("ledger_chain")
    return checks, errors, identities


def verify_ledger(
    document: object,
    keys: dict[str, str],
    manifest_envelope: dict[str, Any],
) -> tuple[list[str], list[str]]:
    checks, errors, identities = verify_ledger_chain(document, keys)
    manifest = manifest_envelope.get("manifest")
    manifest = manifest if isinstance(manifest, dict) else {}
    publication = manifest.get("publication")
    publication = publication if isinstance(publication, dict) else {}
    manifest_sha = hashlib.sha256(canonical_json_bytes(manifest)).hexdigest() if manifest else None
    target = (publication.get("slug"), manifest.get("version"), manifest_sha)
    if target not in identities:
        errors.append("manifest is not present in the publication ledger")
    elif not errors:
        checks.append("ledger_inclusion")
    return checks, errors


def verify_checkpoint(
    checkpoint: object,
    keys: dict[str, str],
    ledger: object,
) -> tuple[list[str], list[str]]:
    """Compare a previously saved ledger entry with the current ledger."""
    checks: list[str] = []
    errors: list[str] = []
    if not isinstance(checkpoint, dict):
        return [], ["checkpoint must be a JSON object"]
    if checkpoint.get("schema_version") != "xblog.publication-ledger-entry-envelope.v1":
        errors.append("checkpoint schema_version is unsupported")
    entry = checkpoint.get("entry")
    if not isinstance(entry, dict):
        return checks, [*errors, "checkpoint entry must be a JSON object"]
    canonical = canonical_json_bytes(entry)
    entry_hash = hashlib.sha256(canonical).hexdigest()
    if checkpoint.get("entry_hash") != entry_hash:
        errors.append("checkpoint entry_hash does not match the canonical entry bytes")
    if entry.get("schema") != "xblog.publication-ledger-entry.v1":
        errors.append("checkpoint entry.schema is unsupported")
    if entry.get("canonicalization") != "xblog-canonical-json-v1":
        errors.append("checkpoint entry.canonicalization is unsupported")
    if entry.get("event") != "manifest.issued":
        errors.append("checkpoint entry.event is unsupported")
    signature = checkpoint.get("signature")
    if not isinstance(signature, dict):
        errors.append("checkpoint signature must be a JSON object")
    else:
        if signature.get("algorithm") != "Ed25519":
            errors.append("checkpoint unsupported signature algorithm")
        key_id = signature.get("key_id")
        if isinstance(key_id, str) and entry.get("key_id") != key_id:
            errors.append("checkpoint key_id mismatch")
        public_key = keys.get(key_id) if isinstance(key_id, str) else None
        if not public_key:
            errors.append(f"checkpoint has no public key for key_id {key_id!r}")
        elif not verify_manifest_signature(canonical, str(signature.get("value", "")), public_key):
            errors.append("checkpoint Ed25519 signature verification failed")
    sequence = entry.get("sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        errors.append("checkpoint entry.sequence is invalid")
        sequence = None
    entries = ledger.get("entries") if isinstance(ledger, dict) else None
    if sequence is not None:
        if not isinstance(entries, list):
            errors.append("cannot compare checkpoint with ledger entries")
        elif sequence > len(entries):
            errors.append(f"checkpoint sequence {sequence} is ahead of ledger ({len(entries)} entries)")
        else:
            ledger_item = entries[sequence - 1]
            if not isinstance(ledger_item, dict):
                errors.append(f"ledger entry at sequence {sequence} is invalid")
            else:
                ledger_entry = ledger_item.get("entry")
                matches = (
                    ledger_item.get("entry_hash") == entry_hash
                    and isinstance(ledger_entry, dict)
                    and canonical_json_bytes(ledger_entry) == canonical
                )
                if not matches:
                    errors.append(f"checkpoint does not match ledger entry at sequence {sequence}")
                elif not errors:
                    checks.append("checkpoint_match")
    return checks, errors


def verify_bundle(
    document: object,
    checkpoint: object | None = None,
) -> tuple[list[str], list[str]]:
    checks: list[str] = []
    errors: list[str] = []
    if not isinstance(document, dict):
        return [], ["bundle must be a JSON object"]
    if document.get("schema_version") != "xblog.publication-bundle.v1":
        errors.append("bundle schema_version is unsupported")
    else:
        checks.append("bundle_schema")
    keyring = document.get("keyring")
    keys: dict[str, str] = {}
    keyring_ok = True
    if not isinstance(keyring, dict) or keyring.get("schema_version") != "xblog.publication-keyring.v1":
        errors.append("bundle keyring schema_version is unsupported")
        keyring_ok = False
    else:
        items = keyring.get("keys")
        if not isinstance(items, list):
            errors.append("bundle keyring keys must be a list")
            keyring_ok = False
        else:
            for index, item in enumerate(items):
                context = f"bundle.keyring.keys[{index}]"
                if not isinstance(item, dict):
                    errors.append(f"{context} must be a JSON object")
                    keyring_ok = False
                    continue
                key_id = item.get("key_id")
                public_key = item.get("public_key")
                if item.get("algorithm") != "Ed25519":
                    errors.append(f"{context} unsupported algorithm")
                    keyring_ok = False
                if not isinstance(key_id, str) or not isinstance(public_key, str):
                    errors.append(f"{context} key_id/public_key must be strings")
                    keyring_ok = False
                    continue
                try:
                    raw = b64url_decode(public_key)
                except ValueError, TypeError:
                    raw = b""
                derived = "ed25519:" + hashlib.sha256(raw).hexdigest()[:16] if len(raw) == 32 else None
                if derived != key_id:
                    errors.append(f"{context} public_key does not match key_id")
                    keyring_ok = False
                    continue
                keys[key_id] = public_key
    if keyring_ok:
        checks.append("bundle_keyring")
    manifests = document.get("manifests")
    manifest_items = manifests if isinstance(manifests, list) else []
    if not isinstance(manifests, list):
        errors.append("bundle manifests must be a list")
    envelopes_ok = True
    manifest_entries: list[tuple[str, int, str, dict[str, Any]]] = []
    manifests_by_sha: dict[str, tuple[str, int]] = {}
    for index, envelope in enumerate(manifest_items):
        context = f"bundle.manifests[{index}]"
        if not isinstance(envelope, dict):
            errors.append(f"{context} must be a JSON object")
            envelopes_ok = False
            continue
        _env_checks, env_errors = verify_envelope(envelope, keys)
        if env_errors:
            errors.extend(f"{context}: {item}" for item in env_errors)
            envelopes_ok = False
        manifest = envelope.get("manifest")
        manifest = manifest if isinstance(manifest, dict) else {}
        publication = manifest.get("publication")
        publication = publication if isinstance(publication, dict) else {}
        slug = publication.get("slug")
        version = manifest.get("version")
        if (
            not isinstance(slug, str)
            or not slug
            or isinstance(version, bool)
            or not isinstance(version, int)
            or version < 1
        ):
            errors.append(f"{context} has invalid post slug/version")
            envelopes_ok = False
            continue
        canonical_sha = hashlib.sha256(canonical_json_bytes(manifest)).hexdigest()
        if canonical_sha in manifests_by_sha:
            errors.append(f"{context} duplicates another manifest in the bundle")
            envelopes_ok = False
            continue
        manifest_entries.append((slug, version, canonical_sha, manifest))
        manifests_by_sha[canonical_sha] = (slug, version)
    if isinstance(manifests, list) and envelopes_ok:
        checks.append("manifest_envelopes")
    # Link versions through previous_manifest_sha256 instead of grouping by
    # publication slug: a renamed post keeps one version chain whose older
    # snapshots still carry the historical slug, and a reused slug can also
    # start a separate version-1 chain.
    chain_ok = True
    successors: set[str] = set()
    for slug, version, _canonical_sha, manifest in manifest_entries:
        previous_hash = manifest.get("previous_manifest_sha256")
        if version == 1:
            if previous_hash is not None:
                errors.append(f"manifest chain for {slug} v1: previous_manifest_sha256 must be null")
                chain_ok = False
            continue
        predecessor = manifests_by_sha.get(previous_hash) if isinstance(previous_hash, str) else None
        if predecessor is None:
            errors.append(f"manifest chain for {slug} v{version}: previous_manifest_sha256 is missing from bundle")
            chain_ok = False
        elif predecessor[1] != version - 1:
            errors.append(
                f"manifest chain for {slug} v{version}: previous_manifest_sha256 points to version {predecessor[1]}"
            )
            chain_ok = False
        if isinstance(previous_hash, str):
            if previous_hash in successors:
                errors.append(
                    f"manifest chain for {slug} v{version}: previous_manifest_sha256 branches another manifest"
                )
                chain_ok = False
            else:
                successors.add(previous_hash)
    if manifest_entries and chain_ok:
        checks.append("manifest_chains")
    ledger_checks, ledger_errors, ledger_ids = verify_ledger_chain(
        document.get("ledger"),
        keys,
        allow_empty=not manifest_items,
    )
    errors.extend(f"bundle.ledger: {item}" for item in ledger_errors)
    checks.extend(ledger_checks)
    missing_ledger = False
    for slug, version, canonical_sha, _manifest in manifest_entries:
        if (slug, version, canonical_sha) not in ledger_ids:
            errors.append(f"manifest {slug} v{version} is not present in the publication ledger")
            missing_ledger = True
    if manifest_items and not missing_ledger and not ledger_errors:
        checks.append("ledger_inclusion")
    if checkpoint is not None:
        checkpoint_checks, checkpoint_errors = verify_checkpoint(
            checkpoint,
            keys,
            document.get("ledger"),
        )
        checks.extend(checkpoint_checks)
        errors.extend(checkpoint_errors)
    return checks, errors


def verify_envelope(
    envelope: dict[str, Any],
    keys: dict[str, str],
    *,
    markdown: bytes | None = None,
    previous: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    checks: list[str] = []
    errors: list[str] = []
    manifest = envelope.get("manifest")
    if not isinstance(manifest, dict):
        return [], ["manifest must be a JSON object"]
    canonical = canonical_json_bytes(manifest)
    canonical_sha = hashlib.sha256(canonical).hexdigest()
    if envelope.get("canonical_sha256") != canonical_sha:
        errors.append("canonical_sha256 does not match the canonical manifest bytes")
    else:
        checks.append("canonical_sha256")

    signature = envelope.get("signature")
    if not isinstance(signature, dict):
        errors.append("signature must be a JSON object")
    else:
        if signature.get("algorithm") != "Ed25519":
            errors.append("unsupported signature algorithm")
        key_id = signature.get("key_id")
        public_key = keys.get(key_id) if isinstance(key_id, str) else None
        if not public_key:
            errors.append(f"no public key for key_id {key_id!r}")
        elif not verify_manifest_signature(canonical, str(signature.get("value", "")), public_key):
            errors.append("Ed25519 signature verification failed")
        else:
            checks.append("signature")

    publication = manifest.get("publication")
    if not isinstance(publication, dict):
        errors.append("manifest.publication must be a JSON object")
        publication = {}
    if manifest.get("publication_sha256") != hashlib.sha256(canonical_json_bytes(publication)).hexdigest():
        errors.append("publication_sha256 does not match manifest.publication")
    else:
        checks.append("publication_sha256")

    if markdown is not None:
        digest = hashlib.sha256(markdown).hexdigest()
        if publication.get("content_sha256") != digest:
            errors.append("Markdown content_sha256 does not match the supplied file")
        elif publication.get("content_bytes") != len(markdown):
            errors.append("Markdown content_bytes does not match the supplied file")
        else:
            checks.append("content_sha256")

    if previous is not None:
        prev_manifest = previous.get("manifest")
        if not isinstance(prev_manifest, dict):
            errors.append("previous manifest must be a JSON object")
        else:
            prev_sha = hashlib.sha256(canonical_json_bytes(prev_manifest)).hexdigest()
            if manifest.get("previous_manifest_sha256") != prev_sha:
                errors.append("previous_manifest_sha256 does not match the previous manifest")
            else:
                checks.append("previous_manifest_sha256")
            prev_checks, prev_errors = verify_envelope(previous, keys)
            checks.extend(f"previous:{item}" for item in prev_checks)
            errors.extend(f"previous: {item}" for item in prev_errors)
    return checks, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", nargs="?", help="Manifest envelope JSON path, or - for stdin")
    parser.add_argument("--bundle", help="Self-contained bundle JSON from /api/publication-manifests/bundle")
    parser.add_argument("--keyring", help="Keyring JSON path from /api/publication-manifests/keyring")
    parser.add_argument(
        "--public-key",
        action="append",
        default=[],
        metavar="KEY_ID=BASE64URL",
        help="Explicit public key (repeatable)",
    )
    parser.add_argument("--markdown", help="Markdown source file to verify content hash/bytes")
    parser.add_argument("--previous", help="Previous manifest envelope JSON for hash-chain check")
    parser.add_argument("--ledger", help="Ledger JSON from /api/publication-manifests/ledger")
    parser.add_argument(
        "--checkpoint",
        help="Previously saved ledger entry JSON from /api/publication-manifests/ledger/latest",
    )
    args = parser.parse_args()

    if args.bundle:
        if args.manifest:
            parser.error("--bundle cannot be combined with a manifest argument")
        if args.keyring or args.public_key or args.markdown or args.previous or args.ledger:
            parser.error("--bundle cannot be combined with --keyring/--public-key/--markdown/--previous/--ledger")
        checkpoint = load_json(args.checkpoint) if args.checkpoint else None
        checks, errors = verify_bundle(load_json(args.bundle), checkpoint=checkpoint)
        result = {"valid": not errors, "checks": checks, "errors": errors}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not errors else 1
    if not args.manifest:
        parser.error("provide a manifest path or --bundle")
    if args.checkpoint and not args.ledger:
        parser.error("--checkpoint requires --ledger or --bundle")

    keys: dict[str, str] = {}
    if args.keyring:
        keyring = load_json(args.keyring)
        for item in keyring.get("keys", []):
            if (
                isinstance(item, dict)
                and isinstance(item.get("key_id"), str)
                and isinstance(item.get("public_key"), str)
            ):
                keys[item["key_id"]] = item["public_key"]
    for raw in args.public_key:
        if "=" not in raw:
            parser.error("--public-key must be KEY_ID=BASE64URL")
        key_id, public_key = raw.split("=", 1)
        keys[key_id] = public_key
    if not keys:
        parser.error("provide --keyring or at least one --public-key")

    envelope = load_json(args.manifest)
    markdown = Path(args.markdown).read_bytes() if args.markdown else None
    previous = load_json(args.previous) if args.previous else None
    checks, errors = verify_envelope(envelope, keys, markdown=markdown, previous=previous)
    if args.ledger:
        ledger = load_json(args.ledger)
        ledger_checks, ledger_errors = verify_ledger(ledger, keys, envelope)
        checks.extend(ledger_checks)
        errors.extend(ledger_errors)
        if args.checkpoint:
            checkpoint_checks, checkpoint_errors = verify_checkpoint(
                load_json(args.checkpoint),
                keys,
                ledger,
            )
            checks.extend(checkpoint_checks)
            errors.extend(checkpoint_errors)
    result = {"valid": not errors, "checks": checks, "errors": errors}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
