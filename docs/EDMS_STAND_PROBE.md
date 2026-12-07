# EDMS stand probe (recorded)

**Stand origin:** `не определено` (ждём capture со стенда)  
**Recorded at:** `не определено`

> Values of tokens, names, and document text are omitted. Fill gaps only from capture metadata.
> Этот файл перезапишет `scripts/edms_capture_import.py` после реального capture.
> Не коммитить результат sample JSON (`example.test`).

## How to import

From **repo root** (required so `mcp_servers` resolves):

```bash
uv run python scripts/edms_capture_import.py path/to/edms_capture_*.json
```

Other cwd: set `PYTHONPATH=<repo-root>` first. Without it the import fails with
`ModuleNotFoundError: mcp_servers`.

Dry-run on sample (temp dirs; then discard rewritten `docs/EDMS_*` if they change):

```bash
uv run python scripts/edms_capture_import.py tests/unit/data/edms_capture_sample.json \
  --raw-dir /tmp/edms-raw --fixtures-dir /tmp/edms-fixtures
```

## OpenSearch / full-search

- `GET /api/full-search` status: **не определено**
- Notes: нет

## docInArchive observations

- BASE / ARCHIVE / ALL / true / false: **не определено**

## JWT probe (no claim values)

- alg / kid / typ / claim_names / ttl_seconds / me↔sub / me↔tokenId: **не определено**

## JWKS path statuses

- `/.well-known/jwks.json` / `/api/.well-known/jwks.json` / `/oauth2/jwks`: **не определено**

## Error body key shapes (no values)

- no Authorization / bad token: **не определено**

## Expired token (manual follow-up)

Step 1 fires **two** invalid `me` calls (malformed + bad-signature) — once only;
do not loop (risk of auth lockout). Decide `sed_token_expired` from the **bools**,
not from snippet `interpretation`: `shape_equals_*`, `message_equals_*`,
`message_has_expired`. Same status+keys as bad-signature → no separate code
(one widget 401 path). Message-only / `expired` substring → do **not** invent a
code from locale strings; wait for SED if needed. Structural key/code difference
→ then consider `sed_token_expired`. pass2 still 200 → report SED accepts expired.

- malformed / bad-signature fingerprints: **не определено**
- expired pass1/pass2 bools (`shape_equals_*`, `message_equals_*`, `message_has_expired`): **не определено**
- `host_refreshed_during_wait`: **не определено** — if true and 401 → «отозванный или истёкший, не различить»

## Observations (screenshots — not stand facts until capture)

- JWT header `alg=HS256`, no `kid`/`typ` visible → model A closed; plan B final.
- `tokenId` ↔ `me.id` / `sub` appear aligned (UUID strings); `orgId` is string `"114"`.
- Confirm `exp−iat` / `iss` only from capture `jwt_probe` or expired step-1 log (`ttl_s`).
