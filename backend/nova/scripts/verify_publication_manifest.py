#!/usr/bin/env python3
"""Verify a walletless publication manifest envelope offline.

Inputs are the JSON envelope returned by `/api/posts/{slug}/manifests/latest`
(or a saved manifest file) and the keyring file from
`/api/publication-manifests/keyring` (or one or more `--public-key` pairs).
Only the manifest and public keys are needed; no private key or network access
is required.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from opentimestamps.core.notary import (
    BitcoinBlockHeaderAttestation,
    PendingAttestation,
    VerificationError,
)
from opentimestamps.core.op import OpSHA256
from opentimestamps.core.serialize import BytesDeserializationContext, DeserializationError
from opentimestamps.core.timestamp import DetachedTimestampFile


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


def parse_bitcoin_block_header(text: str) -> tuple[bytes, int, int | None]:
    """Parse a raw 80-byte Bitcoin block header hex and optional JSON height."""
    stripped = text.strip()
    height: int | None = None
    if stripped.startswith("{"):
        data = json.loads(stripped)
        if not isinstance(data, dict):
            raise ValueError("block header JSON must be an object")
        raw_height = data.get("height")
        if raw_height is not None:
            if isinstance(raw_height, bool) or not isinstance(raw_height, int) or raw_height < 0:
                raise ValueError("block header height must be a non-negative integer")
            height = raw_height
        header_hex = data.get("header")
    else:
        header_hex = stripped
    if not isinstance(header_hex, str):
        raise ValueError("block header must be raw hex or JSON with a header string")
    cleaned = "".join(header_hex.split())
    if len(cleaned) != 160:
        raise ValueError("Bitcoin block header must be 80 bytes (160 hex characters)")
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError("Bitcoin block header is not valid hex") from exc
    merkle_root = raw[36:68]
    ntime = struct.unpack("<I", raw[68:72])[0]
    return merkle_root, ntime, height


def verify_anchor(
    anchor: object,
    canonical_sha: str,
    checks: list[str],
    errors: list[str],
    *,
    block_header: tuple[bytes, int, int | None] | None = None,
) -> None:
    if not isinstance(anchor, dict):
        errors.append("anchor must be a JSON object")
        return
    if anchor.get("schema_version") != "xblog.publication-manifest-anchor.v1":
        errors.append("anchor schema_version is unsupported")
    if anchor.get("provider") != "opentimestamps":
        errors.append("anchor provider is unsupported")
    if anchor.get("manifest_sha256") != canonical_sha:
        errors.append("anchor manifest_sha256 does not match the manifest")
    proof_b64 = anchor.get("proof")
    if not isinstance(proof_b64, str) or not proof_b64:
        errors.append("anchor proof must be a base64url string")
        return
    try:
        raw = b64url_decode(proof_b64)
    except ValueError, TypeError:
        errors.append("anchor proof is not valid base64url")
        return
    if anchor.get("proof_sha256") != hashlib.sha256(raw).hexdigest():
        errors.append("anchor proof_sha256 does not match the proof bytes")
    else:
        checks.append("ots_proof_sha256")
    try:
        ctx = BytesDeserializationContext(raw)
        detached = DetachedTimestampFile.deserialize(ctx)
        ctx.assert_eof()
    except DeserializationError, ValueError, TypeError:
        errors.append("anchor proof is not a valid OpenTimestamps detached timestamp")
        return
    if not isinstance(detached.file_hash_op, OpSHA256):
        errors.append("anchor proof must use SHA-256")
    elif detached.file_digest.hex() != canonical_sha:
        errors.append("anchor proof digest does not match the manifest hash")
    else:
        checks.append("ots_digest")
    attestations = [attestation for _msg, attestation in detached.timestamp.all_attestations()]
    pending = [item for item in attestations if isinstance(item, PendingAttestation)]
    bitcoin_attestations = [
        (msg, item)
        for msg, item in detached.timestamp.all_attestations()
        if isinstance(item, BitcoinBlockHeaderAttestation)
    ]
    bitcoin = [item for _msg, item in bitcoin_attestations]
    if not pending and not bitcoin:
        errors.append("anchor proof has no OpenTimestamps attestation")
    else:
        checks.append("ots_attestation")
    if pending:
        checks.append("ots_pending")
    if bitcoin:
        checks.append("ots_bitcoin_attestation")
        heights = sorted({item.height for item in bitcoin})
        if anchor.get("block_heights") != heights:
            errors.append("anchor block_heights do not match Bitcoin attestations")
        if block_header is not None:
            merkle_root, block_time, header_height = block_header
            matched = False
            for msg, attestation in bitcoin_attestations:
                if header_height is not None and attestation.height != header_height:
                    continue
                header = SimpleNamespace(hashMerkleRoot=merkle_root, nTime=block_time)
                try:
                    attestation.verify_against_blockheader(msg, header)
                except VerificationError:
                    continue
                matched = True
                break
            if matched:
                checks.append("ots_bitcoin_header")
            else:
                errors.append(
                    "Bitcoin block header merkle root/time does not match any attestation at the expected height"
                )
    elif block_header is not None:
        errors.append("Bitcoin block header provided but anchor has no Bitcoin attestation")


def verify_envelope(
    envelope: dict[str, Any],
    keys: dict[str, str],
    *,
    markdown: bytes | None = None,
    previous: dict[str, Any] | None = None,
    anchor: object | None = None,
    block_header: tuple[bytes, int, int | None] | None = None,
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

    if anchor is not None:
        verify_anchor(anchor, canonical_sha, checks, errors, block_header=block_header)
    elif block_header is not None:
        errors.append("Bitcoin block header requires --anchor")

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
    parser.add_argument("manifest", help="Manifest envelope JSON path, or - for stdin")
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
    parser.add_argument("--anchor", help="OpenTimestamps anchor JSON from the public anchor endpoint")
    parser.add_argument(
        "--bitcoin-header",
        help="Trusted raw 80-byte Bitcoin block header hex (or JSON {header, height}) matching the anchor",
    )
    args = parser.parse_args()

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
    anchor = load_json(args.anchor) if args.anchor else None
    block_header: tuple[bytes, int, int | None] | None = None
    if args.bitcoin_header:
        try:
            block_header = parse_bitcoin_block_header(Path(args.bitcoin_header).read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            checks, errors = [], [f"Bitcoin block header invalid: {exc}"]
        else:
            checks, errors = verify_envelope(
                envelope,
                keys,
                markdown=markdown,
                previous=previous,
                anchor=anchor,
                block_header=block_header,
            )
    else:
        checks, errors = verify_envelope(
            envelope,
            keys,
            markdown=markdown,
            previous=previous,
            anchor=anchor,
        )
    result = {"valid": not errors, "checks": checks, "errors": errors}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
