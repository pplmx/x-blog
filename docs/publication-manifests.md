# Publication manifest experiment (walletless Ed25519)

Default-off experiment: sign snapshots of a post's public publication state
with a server-side Ed25519 key, store the canonical JSON and signature
append-only per post, append every new manifest to a self-managed local signed
hash-chain ledger, and expose public endpoints plus an offline verifier. No
wallet, public blockchain, smart contract, or external network/service is
involved.

See the experiment record and cleanup date in [experiments.md](./experiments.md).

## What a manifest proves — and what it does not

A valid manifest proves that the holder of the configured server key signed a
specific canonical payload at the recorded `signed_at` time. It proves the
included `content_sha256` value and public metadata are unchanged since
signing. It does **not** prove the content is true, that the signing key was
not compromised, or that the server clock was accurate. The local ledger adds
tamper-evident ordering across manifests and survives post deletion, but its
trust root is still the same server key; no external timestamp or consensus
service is contacted.

The manifest never contains the article body, comments, reader data, prompt
text, or keys other than the public key stored for verification. Only the
public fields listed below and hashes are returned.

## Configuration

| Setting                                    | Default   | Meaning                                                                                                                                                                                                                                                    |
| ------------------------------------------ | --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PUBLICATION_MANIFEST_ENABLED`             | `false`   | Enables manifest routes and signing when true. Disabled routes return `404`.                                                                                                                                                                               |
| `PUBLICATION_MANIFEST_PRIVATE_KEY`         | unset     | Raw 32-byte Ed25519 private key as unpadded base64url. Required for issuance; missing/invalid returns `503` for admin issuance, while public verification endpoints still work with historical keys. Server-side only; never returned, logged, or audited. |
| `NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED` | empty/off | Shows the editor manifest panel, admin ledger navigation, and public post signed-release section; pair with backend `PUBLICATION_MANIFEST_ENABLED`.                                                                                                        |

Generate a key once (store only in the untracked backend `.env` or secret
manager):

```bash
cd backend/nova
uv run python -c "import base64; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption; k=Ed25519PrivateKey.generate(); print(base64.urlsafe_b64encode(k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).rstrip(b'=').decode())"
```

## Payload and canonicalization

`canonicalization` is `xblog-canonical-json-v1`: UTF-8 JSON with sorted keys,
compact separators (`,` / `:`), `ensure_ascii=false`, and `allow_nan=false`.
The signature is Ed25519 over the exact canonical manifest bytes.

```json
{
  "schema": "xblog.publication-manifest.v1",
  "canonicalization": "xblog-canonical-json-v1",
  "version": 1,
  "signed_at": "2026-12-19T12:00:00Z",
  "previous_manifest_sha256": null,
  "key_id": "ed25519:<first 16 hex of sha256(public key)>",
  "site_url": "https://blog.example",
  "publication": {
    "slug": "welcome-to-x-blog",
    "url": "https://blog.example/posts/welcome-to-x-blog",
    "language": "zh",
    "title": "…",
    "excerpt": "…",
    "cover_image": null,
    "author": null,
    "category": "Tech",
    "series": null,
    "series_order": null,
    "tags": ["Nuxt", "FastAPI"],
    "published_at": "2026-12-01T00:00:00Z",
    "content_format": "text/markdown; charset=utf-8",
    "content_bytes": 1234,
    "content_sha256": "<sha256 of raw UTF-8 markdown body>"
  },
  "publication_sha256": "<sha256 of canonical publication object>"
}
```

The response envelope wraps the manifest:

```json
{
  "schema_version": "xblog.publication-manifest-envelope.v1",
  "manifest": { "...": "above payload" },
  "canonical_sha256": "<sha256 of canonical manifest bytes>",
  "signature": {
    "algorithm": "Ed25519",
    "key_id": "ed25519:…",
    "value": "<unpadded base64url raw 64-byte signature>"
  }
}
```

`previous_manifest_sha256` is the previous envelope's `canonical_sha256`,
forming a per-post hash chain. Changing the signing key issues a new chained
version even when content is unchanged; identical publication content under
the same key is idempotent and returns the latest manifest with
`reused: true` without adding an audit row.

The manifest covers only public fields: slug/URL, language, title, excerpt,
cover image URL, public author display name, category name, series slug/order,
sorted tag names, effective publish time, Markdown byte length/hash, and the
content format. Comments, views/likes, private metadata, and draft-only
history are excluded.

## Endpoints

Admin (requires admin token, `subject` to existing auth/role checks):

- `GET /api/admin/posts/{post_id}/manifest-status` — read-only comparison of
  the current saved post state with the latest stored manifest. Returns
  `xblog.publication-manifest-status.v1` with `eligible`, `status`
  (`ineligible` / `unsigned` / `current` / `changed` / `key_changed`),
  `current_publication_sha256`, `signing_key_id`, `changed_fields` (semantic
  names such as `title` / `slug` / `content` when `status` is `changed`),
  `versions` summaries (version, signed_at, key_id, canonical/publication
  hashes, newest first), and the latest manifest envelope when present. `404`
  when disabled or the post is missing; unauthenticated returns `401`.
- `GET /api/admin/publication-manifests/ledger` — paginated oldest-first admin
  view of the local ledger (`page` ≥ 1, `limit` 1–100, default 20) returning
  `entries`, `total`, `page`, `limit`, `total_pages`, and the `latest` entry
  (or null when empty); `404` when disabled; `401` without admin auth.
- `GET /api/admin/publication-manifests/coverage` — summarizes every publicly
  visible published post against its latest manifest:
  `xblog.publication-manifest-coverage.v1` with `total_published`, `counts`
  (`current` / `changed` / `unsigned` / `key_changed`), `signing_key_id`, and
  `attention` items (post id, slug, title, status, latest version) for posts
  needing review. `404` when disabled; `401` without admin auth.
- `POST /api/admin/posts/{post_id}/manifests` — issues a manifest for the
  current published, publicly visible post state. Returns
  `{"manifest": envelope, "reused": bool}`. Drafts/scheduled-future posts
  return `422`; missing posts `404`; disabled experiment `404`; missing/invalid
  signing key `503`; unauthenticated `401`. New versions write audit action
  `publication_manifest.issue` with post id/slug/version/manifest hash/key id
  (no private key or body).
- `POST /api/admin/publication-manifests/ledger/backfill` — appends existing
  manifests to an empty local ledger in deterministic
  `(signed_at, manifest publication slug, version)` order using each manifest's
  frozen historical slug, so later post renames do not rewrite its publication
  identity (same transaction, one signed ledger entry per manifest). Returns
  `{"appended": N, "ledger_size": M}`. On a
  non-empty ledger it is a no-op when every current manifest is already
  represented and returns `409` if unlogged manifests remain (existing entries
  are never reordered or rewritten); disabled experiment returns `404`;
  unauthenticated returns `401`; missing/invalid signing key returns `503`.
  Non-zero backfills write audit action `publication_manifest.ledger_backfill`.

Public (read-only; disabled experiment returns `404`; non-public posts return
`404` without revealing drafts):

- `GET /api/publication-manifests/keyring` — `xblog.publication-keyring.v1`
  with current and historical public keys (`key_id`, `algorithm`, unpadded
  base64url raw 32-byte `public_key`).
- `GET /api/publication-manifests/ledger` — `xblog.publication-ledger.v1`
  with all local ledger envelopes oldest-first.
- `GET /api/publication-manifests/ledger/latest` — latest ledger envelope;
  `404` when the ledger is empty.
- `GET /api/publication-manifests/ledger/{sequence}` — specific ledger entry
  envelope; `404` when missing.
- `GET /api/publication-manifests/bundle` — self-contained
  `xblog.publication-bundle.v1` JSON document with `exported_at`, the public
  keyring, all ledger entries, and manifest envelopes for currently public posts
  for offline verification without separate follow-up downloads. Ledger entries
  remain historical (including posts later unpublished or deleted), matching
  ledger retention, while manifest metadata follows the per-post visibility
  guard.
- `GET /api/publication-manifests/ledger/verify` — server-side chain check
  returning `{"schema_version": "xblog.publication-ledger-verification.v1",
  "valid": bool, "entries": N, "head_entry_hash": "..." | null, "errors":
  [{"sequence": N | null, "code": "...", "message": "..."}]}`. Validates row
  sequencing, canonical JSON, `entry_hash`, payload schema/key id/recorded
  timestamp, Ed25519 signature/public key match, previous-entry hash links,
  and that any still-existing Manifest's stored hash matches the ledger
  entry. Manifests are matched by the publication slug frozen into each
  manifest at signing time (not the post's current slug), so post renames and
  old-slug reuse keep historical links verifiable. Missing/deleted manifests
  are allowed; tampering with a ledger row or an existing manifest hash is
  reported. Truncating the tail of the ledger is not detectable without an
  external checkpoint.
- `GET /api/posts/{slug}/manifests` — newest-first `{post_slug, manifests}`.
- `GET /api/posts/{slug}/manifests/latest` — latest envelope; `404` when none.
- `GET /api/posts/{slug}/manifests/{version}` — specific version envelope;
  `404` when missing.
- Read-only MCP tool `get_post_manifest` (`slug`, optional `version`) returns the same
  latest/specific manifest envelope JSON for published posts when the experiment is
  enabled; disabled/unknown/unpublished/missing-version calls return `isError: true`.

The editor shows a manifest panel when the frontend flag is enabled; it loads
the current status on open and after saves, showing whether the saved
published content matches the latest manifest or has drifted / needs re-signing
after a key rotation, lists which public fields changed, plus the latest
version, key id, canonical hash, a link to the public latest manifest, and
the signed-version history with per-version JSON links while the post is
public. Issuing flushes unsaved edits through the normal autosave gate before
signing and shows the version, canonical hash, reused/issued state, and public
link. Signing is explicit; publishing/editing
does not automatically sign or alter existing manifests.

When the same frontend flag is enabled and a post has at least one manifest,
its public page renders a server-side signed-release section showing the
latest version, signed date, key id, canonical SHA-256, and links to the
latest manifest JSON and proof bundle. Posts without manifests (or backend
routes returning 404) hide the section without surfacing an error, and a
disabled flag makes no request or markup.

## Local signed publication ledger (self-managed, offline)

Every newly issued manifest appends one signed ledger entry in the same
database transaction (idempotent reuse of the latest manifest adds no entry).
Entries form one global append-only chain with contiguous `sequence` numbers:
each entry stores `previous_entry_hash` (null for sequence 1) and its own
`entry_hash = sha256(canonical_json)`; the canonical payload is signed with the
same configured Ed25519 manifest key. No external network, calendar, node, or
public chain is contacted.

```json
{
  "schema_version": "xblog.publication-ledger-entry-envelope.v1",
  "entry": {
    "schema": "xblog.publication-ledger-entry.v1",
    "canonicalization": "xblog-canonical-json-v1",
    "sequence": 1,
    "recorded_at": "2026-12-19T12:00:00Z",
    "event": "manifest.issued",
    "post": {
      "slug": "welcome-to-x-blog",
      "manifest_version": 1,
      "manifest_sha256": "<manifest canonical_sha256>"
    },
    "previous_entry_hash": null,
    "key_id": "ed25519:..."
  },
  "entry_hash": "<sha256 of canonical entry JSON>",
  "signature": {
    "algorithm": "Ed25519",
    "key_id": "ed25519:...",
    "value": "<unpadded base64url signature>"
  }
}
```

Ledger entries are deliberately retained when a post or its manifests are
deleted, preserving a local tamper-evident record of public slugs, manifest
versions, and hashes; the keyring endpoint unions keys stored on manifests
with keys stored on ledger entries so historical keys remain verifiable after
deletion. The portable JSON backup includes ledger entries and restores them
with signature/chain validation. Ledger history begins with the first manifest
issued after this feature is deployed; administrators can backfill pre-existing
manifests into an empty ledger from the `/admin/ledger` page (or the backfill
endpoint above), which shows entries, latest sequence/head hash, a ledger JSON
download, a self-contained proof-bundle download, a latest-checkpoint JSON
download, and the live `/ledger/verify` chain-verification status. The admin
ledger table asks the paginated admin endpoint for 20 entries per page with
previous/next controls while the summary cards use the response's `total` and
`latest` entry; downloads still return the complete ledger/bundle. The same
page loads `GET /api/publication-manifests/keyring` to list every historical
and currently configured Ed25519 public key, marks the active signing key id
reported by coverage, and offers a direct keyring JSON download. A signing
coverage panel summarizes current/changed/unsigned/key-rotated counts for
published posts and links posts needing attention to their editors, with an
inline retry when the coverage request fails.

## Offline verification

Fetch the manifest and keyring, then verify with the standalone script (no
private key, no network call required; uses the Python `cryptography` package):

```bash
curl -sS https://blog.example/api/posts/welcome-to-x-blog/manifests/latest -o manifest.json
curl -sS https://blog.example/api/publication-manifests/keyring -o keyring.json
curl -sS https://blog.example/api/publication-manifests/ledger -o ledger.json
# raw Markdown source for the same revision, e.g. from /posts/{slug}.md
cd backend/nova
uv run python scripts/verify_publication_manifest.py manifest.json \
  --keyring keyring.json --markdown post.md \
  --previous previous-manifest.json --ledger ledger.json
# or verify the self-contained bundle (embedded keyring + manifests + ledger):
curl -sS https://blog.example/api/publication-manifests/bundle -o bundle.json
uv run python scripts/verify_publication_manifest.py --bundle bundle.json
# save the latest ledger entry as a checkpoint and verify against it later:
curl -sS https://blog.example/api/publication-manifests/ledger/latest -o checkpoint.json
uv run python scripts/verify_publication_manifest.py --bundle bundle.json --checkpoint checkpoint.json
```

The script checks `canonical_sha256`, `publication_sha256`, the key id lookup,
Ed25519 signature, optional Markdown byte length/hash, and optional previous
manifest hash-chain link (and verifies the previous envelope too). When
`--ledger` is supplied it verifies the local ledger's sequence/hash
continuity, each entry signature, and that this manifest is present in the
ledger. With `--bundle` it validates the embedded keyring keys, every manifest
envelope signature/publication digest, per-post version chains linked through
`previous_manifest_sha256` (including chains whose post slug changed between
versions), the full ledger chain, and ledger inclusion for every manifest in
the bundle. With
`--checkpoint` (also available alongside `--ledger`) it verifies the saved
`/ledger/latest` entry's signature and hash and checks that the ledger still
contains the same entry at that sequence, so truncating or rewriting the ledger
after a checkpoint was saved is detected; newer entries after the checkpoint
are allowed. It prints `{"valid": true|false, "checks": [...], "errors": [...]}`
and exits non-zero on failure.

## Retention, deletion, and limitations

- Manifests are append-only per post and deleted with the post (including
  explicit purge via the additive-table cleanup convention). The portable JSON
  backup includes each manifest's canonical payload, signature, key id, public
  key, timestamps, and the local signed publication ledger so restores
  preserve historical verification keys and ordering; it never exports the
  signing private key. Restore verifies the manifest digest, signature,
  per-post hash chain, ledger entry chain/signatures, and rejects conflicts
  with existing immutable rows.
- No automatic signing, no timestamp authority/anchoring, no key rotation UI
  beyond configuring a new key (historical public keys remain in keyring via
  stored manifests and ledger entries), and no wallet/DID/public-chain or
  external-network integration; the ledger is local and self-managed.
- Detecting ledger truncation or rewrite requires an externally stored
  checkpoint saved earlier from `/ledger/latest` (or the full ledger); the
  verifier's `--checkpoint` option compares the current chain against it.
- Key custody is the trust root: lose the key and existing manifests still
  verify, but you cannot sign new versions with the same key id; rotate by
  configuring a new key (a new version is created) and keep old public keys
  available via the keyring.

Coverage: `backend/nova/tests/content/test_publication_manifest.py` covers disabled
gates, auth, Ed25519 signing and keyring verification, payload fields,
idempotent reissue, content updates/hash chain, key rotation, post-deletion
cleanup, key errors, status transitions, and the offline verifier; frontend
tests cover the editor panel status/error/drift states, API client, and public
manifest links. Ledger tests cover sequence/hash chains, public
endpoints, offline `--ledger` verification, post-deletion retention, and
backup round-trips; server verification tests cover valid chains, signature
tampering, and manifest-hash mismatches; frontend tests cover the
`/admin/ledger` page, empty/backfill states, verified/invalid verification
banners, coverage counts/attention/error-retry states, ledger/proof-bundle/
checkpoint download links, navigation visibility, and API client.
