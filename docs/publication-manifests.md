# Publication manifest experiment (walletless Ed25519)

Default-off experiment: sign snapshots of a post's public publication state
with a server-side Ed25519 key, store the canonical JSON and signature
append-only per post, and expose public endpoints plus an offline verifier.
The core manifest flow needs no wallet, blockchain, smart contract, or external
service; an optional default-off OpenTimestamps anchor sidecar can submit
manifest hashes to public calendars and record Bitcoin block attestations.

See the experiment record and cleanup date in [experiments.md](./experiments.md).

## What a manifest proves — and what it does not

A valid manifest proves that the holder of the configured server key signed a
specific canonical payload at the recorded `signed_at` time. It proves the
included `content_sha256` value and public metadata are unchanged since
signing. It does **not** prove the content is true, that the signing key was
not compromised, or that the server clock was accurate. Timestamp anchoring
with OpenTimestamps is an optional sidecar (default off), not part of the
core manifest experiment.

The manifest never contains the article body, comments, reader data, prompt
text, or keys other than the public key stored for verification. Only the
public fields listed below and hashes are returned.

## Configuration

| Setting                                           | Default               | Meaning                                                                                                                                                                                                                                                    |
| ------------------------------------------------- | --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PUBLICATION_MANIFEST_ENABLED`                    | `false`               | Enables manifest routes and signing when true. Disabled routes return `404`.                                                                                                                                                                               |
| `PUBLICATION_MANIFEST_PRIVATE_KEY`                | unset                 | Raw 32-byte Ed25519 private key as unpadded base64url. Required for issuance; missing/invalid returns `503` for admin issuance, while public verification endpoints still work with historical keys. Server-side only; never returned, logged, or audited. |
| `NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED`        | empty/off             | Shows the **签发版本 Manifest / Issue version manifest** panel in the post editor; pair with backend `PUBLICATION_MANIFEST_ENABLED`.                                                                                                                       |
| `PUBLICATION_MANIFEST_ANCHOR_ENABLED`             | `false`               | Enables the optional OpenTimestamps anchor routes; requires `PUBLICATION_MANIFEST_ENABLED=true` too. Disabled routes return `404`.                                                                                                                         |
| `PUBLICATION_MANIFEST_OTS_CALENDARS`              | official pool origins | Comma-separated HTTPS origins submitted to and queried for upgrades. Only configured origins are ever contacted; non-root paths, credentials, queries, fragments, and plain HTTP return `503`.                                                             |
| `PUBLICATION_MANIFEST_OTS_TIMEOUT_SECONDS`        | `5`                   | Per-calendar network timeout in seconds (`1`–`30`); invalid values return `503` before any network call.                                                                                                                                                   |
| `NUXT_PUBLIC_PUBLICATION_MANIFEST_ANCHOR_ENABLED` | empty/off             | Shows OpenTimestamps anchor controls in the post editor when a manifest is issued; pair with backend `PUBLICATION_MANIFEST_ANCHOR_ENABLED`.                                                                                                                |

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

## OpenTimestamps anchor sidecar (default-off)

The sidecar stores detached OpenTimestamps (`.ots`) proofs for specific issued
manifest versions. It submits only the manifest's canonical SHA-256 digest to
configured calendars and never sends article content, comments, reader data,
or the signing private key. All anchor routes return `404` unless both
`PUBLICATION_MANIFEST_ENABLED` and `PUBLICATION_MANIFEST_ANCHOR_ENABLED` are
true.

Admin (requires admin token; issuing/refreshing writes audit action
`publication_manifest.anchor` when a proof is created or upgraded):

- `POST /api/admin/posts/{post_id}/manifests/{version}/anchor` — submits the
  manifest digest to the configured calendars and stores the merged proof.
  Returns `{"anchor": envelope, "reused": bool}`; repeating it reuses the
  existing anchor without contacting calendars again. All calendars
  unreachable returns `502`; no row is written.
- `POST /api/admin/posts/{post_id}/manifests/{version}/anchor/refresh` —
  queries the allowlisted calendar origins for pending attestations and
  upgrades the stored proof in place when calendars return Bitcoin block
  attestations. Returns `{"anchor": envelope, "upgraded": bool}`; an already
  Bitcoin-attested proof is a no-op without network calls. Missing anchor
  returns `404`; unreachable calendars return `502` without modifying the
  stored proof.

Public (read-only; non-public posts, missing manifests, and missing anchors
return `404`):

- `GET /api/posts/{slug}/manifests/{version}/anchor` — returns the anchor
  envelope:

```json
{
  "schema_version": "xblog.publication-manifest-anchor.v1",
  "provider": "opentimestamps",
  "manifest_sha256": "<manifest canonical_sha256>",
  "status": "pending",
  "proof": "<unpadded base64url .ots proof bytes>",
  "proof_sha256": "<sha256 of the proof bytes>",
  "attestations": [
    { "type": "pending", "uri": "https://a.pool.opentimestamps.org", "height": null }
  ],
  "block_heights": [],
  "created_at": "2026-12-19T00:00:00",
  "updated_at": "2026-12-19T00:00:00",
  "confirmed_at": null
}
```

`status` is `pending` while the proof contains only calendar attestations and
`bitcoin` once a `BitcoinBlockHeaderAttestation` is present; `block_heights`
lists the attested heights. A Bitcoin attestation proves the proof's
commitment reached a block merkle root only when the block header itself is
verified against a trusted Bitcoin node or header source; the server records
the calendar proof and block height but does not run a Bitcoin node or trust
an explorer response. The offline verifier checks the proof digest, canonical
hashes, and attestation shape; use `ots verify` with a trusted block header
source for independent blockchain verification.

Only configured HTTPS origin calendars are queried during refresh; pending
attestation URIs embedded in a stored proof that are not in the configured
list are ignored. Anchor proofs are included in the portable JSON backup with
their proof bytes, status, block heights, and timestamps; restore re-validates
each `.ots` proof and never downgrades an existing Bitcoin-attested anchor to
pending. Anchors are purged with their post.

## Offline verification

Fetch the manifest and keyring, then verify with the standalone script (no
private key, no network call required; uses the Python `cryptography` package):

```bash
 curl -sS https://blog.example/api/posts/welcome-to-x-blog/manifests/latest -o manifest.json
 curl -sS https://blog.example/api/publication-manifests/keyring -o keyring.json
 curl -sS https://blog.example/api/posts/welcome-to-x-blog/manifests/1/anchor -o anchor.json
 # raw Markdown source for the same revision, e.g. from /posts/{slug}.md
 cd backend/nova
 uv run python scripts/verify_publication_manifest.py manifest.json \
   --keyring keyring.json --markdown post.md \
   --previous previous-manifest.json --anchor anchor.json
# optional: trusted raw 80-byte block header hex from a node/explorer
# uv run python scripts/verify_publication_manifest.py manifest.json \
#   --keyring keyring.json --anchor anchor.json --bitcoin-header header.txt
```

The script checks `canonical_sha256`, `publication_sha256`, the key id lookup,
Ed25519 signature, optional Markdown byte length/hash, and optional previous
manifest hash-chain link (and verifies the previous envelope too), plus
optional OpenTimestamps anchor proof digest/attestation checks when
`--anchor` is supplied. When `--bitcoin-header` (raw 80-byte header hex or
JSON `{"header": "...", "height": 900123}`) is supplied with an anchor, the
script verifies that the attested commitment equals the header's merkle root
and matches an attested block height; it does not check proof-of-work or chain
ancestry, so the header itself must come from a trusted node/header source.
It prints
`{"valid": true|false, "checks": [...], "errors": [...]}` and exits non-zero
on failure.

## Retention, deletion, and limitations

- Manifests are append-only per post and deleted with the post (including
  explicit purge via the additive-table cleanup convention). The portable JSON
  backup includes each manifest's canonical payload, signature, key id, public
  key, timestamps, and optional OpenTimestamps anchor proofs so restores
  preserve historical verification keys and time anchors; it never exports the
  signing private key. Restore verifies the manifest digest, signature, and
  per-post hash chain, and rejects conflicts with existing immutable
  `(post, version)` rows.
- No automatic signing, no key rotation UI beyond configuring a new key
  (historical public keys remain in keyring via stored manifests), and no
  wallet/DID integration. The optional OpenTimestamps sidecar is explicit and
  manual; it is not an automatic timestamp authority or blockchain node.
- Key custody is the trust root: lose the key and existing manifests still
  verify, but you cannot sign new versions with the same key id; rotate by
  configuring a new key (a new version is created) and keep old public keys
  available via the keyring.

Coverage: `backend/nova/tests/test_publication_manifest.py` covers disabled
gates, auth, Ed25519 signing and keyring verification, payload fields,
idempotent reissue, content updates/hash chain, key rotation, post-deletion
cleanup, key errors, the optional OpenTimestamps anchor stamp/refresh/purge
paths, anchor backup round-trips, and the offline verifier (including
`--bitcoin-header` merkle-root checks); frontend tests cover the editor panel,
anchor controls, audit action, and API client.
