# Publication manifest experiment (walletless Ed25519)

Default-off experiment: sign snapshots of a post's public publication state
with a server-side Ed25519 key, store the canonical JSON and signature
append-only per post, and expose public endpoints plus an offline verifier.
No wallet, blockchain, smart contract, or external service is involved.

See the experiment record and cleanup date in [experiments.md](./experiments.md).

## What a manifest proves — and what it does not

A valid manifest proves that the holder of the configured server key signed a
specific canonical payload at the recorded `signed_at` time. It proves the
included `content_sha256` value and public metadata are unchanged since
signing. It does **not** prove the content is true, that the signing key was
not compromised, or that the server clock was accurate. Timestamp anchoring
(OpenTimestamps) is intentionally a later optional sidecar, not part of this
experiment.

The manifest never contains the article body, comments, reader data, prompt
text, or keys other than the public key stored for verification. Only the
public fields listed below and hashes are returned.

## Configuration

| Setting                                    | Default   | Meaning                                                                                                                                                                                                                                                    |
| ------------------------------------------ | --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PUBLICATION_MANIFEST_ENABLED`             | `false`   | Enables manifest routes and signing when true. Disabled routes return `404`.                                                                                                                                                                               |
| `PUBLICATION_MANIFEST_PRIVATE_KEY`         | unset     | Raw 32-byte Ed25519 private key as unpadded base64url. Required for issuance; missing/invalid returns `503` for admin issuance, while public verification endpoints still work with historical keys. Server-side only; never returned, logged, or audited. |
| `NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED` | empty/off | Shows the **签发版本 Manifest / Issue version manifest** panel in the post editor; pair with backend `PUBLICATION_MANIFEST_ENABLED`.                                                                                                                       |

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

- `POST /api/admin/posts/{post_id}/manifests` — issues a manifest for the
  current published, publicly visible post state. Returns
  `{"manifest": envelope, "reused": bool}`. Drafts/scheduled-future posts
  return `422`; missing posts `404`; disabled experiment `404`; missing/invalid
  signing key `503`; unauthenticated `401`. New versions write audit action
  `publication_manifest.issue` with post id/slug/version/manifest hash/key id
  (no private key or body).

Public (read-only; disabled experiment returns `404`; non-public posts return
`404` without revealing drafts):

- `GET /api/publication-manifests/keyring` — `xblog.publication-keyring.v1`
  with current and historical public keys (`key_id`, `algorithm`, unpadded
  base64url raw 32-byte `public_key`).
- `GET /api/posts/{slug}/manifests` — newest-first `{post_slug, manifests}`.
- `GET /api/posts/{slug}/manifests/latest` — latest envelope; `404` when none.
- `GET /api/posts/{slug}/manifests/{version}` — specific version envelope.

The editor shows a manifest panel when the frontend flag is enabled; it
flushes unsaved edits through the normal autosave gate before signing and
shows the version, canonical hash, reused/issued state, and a link to the
public latest manifest. Signing is explicit; publishing/editing does not
automatically sign or alter existing manifests.

## Offline verification

Fetch the manifest and keyring, then verify with the standalone script (no
private key, no network call required; uses the Python `cryptography` package):

```bash
curl -sS https://blog.example/api/posts/welcome-to-x-blog/manifests/latest -o manifest.json
curl -sS https://blog.example/api/publication-manifests/keyring -o keyring.json
# raw Markdown source for the same revision, e.g. from /posts/{slug}.md
cd backend/nova
uv run python scripts/verify_publication_manifest.py manifest.json \
  --keyring keyring.json --markdown post.md \
  --previous previous-manifest.json
```

The script checks `canonical_sha256`, `publication_sha256`, the key id lookup,
Ed25519 signature, optional Markdown byte length/hash, and optional previous
manifest hash-chain link (and verifies the previous envelope too). It prints
`{"valid": true|false, "checks": [...], "errors": [...]}` and exits non-zero
on failure.

## Retention, deletion, and limitations

- Manifests are append-only per post and deleted with the post (including
  explicit purge via the additive-table cleanup convention). The portable JSON
  backup includes each manifest's canonical payload, signature, key id, public
  key, and timestamps so restores preserve historical verification keys; it
  never exports the signing private key. Restore verifies the manifest digest,
  signature, and per-post hash chain, and rejects conflicts with existing
  immutable `(post, version)` rows.
- No automatic signing, no timestamp authority/anchoring, no key rotation UI
  beyond configuring a new key (historical public keys remain in keyring via
  stored manifests), and no wallet/DID/blockchain integration.
- Key custody is the trust root: lose the key and existing manifests still
  verify, but you cannot sign new versions with the same key id; rotate by
  configuring a new key (a new version is created) and keep old public keys
  available via the keyring.

Coverage: `backend/nova/tests/test_publication_manifest.py` covers disabled
gates, auth, Ed25519 signing and keyring verification, payload fields,
idempotent reissue, content updates/hash chain, key rotation, post-deletion
cleanup, key errors, and the offline verifier; frontend tests cover the editor
panel and API client.
