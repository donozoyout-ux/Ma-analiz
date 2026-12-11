# Controlled V6 CC0 staging transfer

Run from `backend`. The package SHA-256 is pinned in the transfer command. Plan mode verifies every local Parquet file and binds the plan to the configured Cloudflare S3 endpoint and bucket. The pilot is the smallest Parquet file by bytes, with the object key as the tie breaker.

```text
python -m app.jobs.v6_r2_transfer plan --inspect-r2
```

Before an execution phase, recheck that Cloudflare shows the public development URL disabled and no active custom domains. Review the plan and obtain approval for the corresponding phase digest. The digest scopes the approval to one phase and bucket. It does not grant permission by itself.

1. With pilot approval, run `python -m app.jobs.v6_r2_transfer pilot --approve <pilot-digest> --confirm-private-bucket`. The command conditionally writes one Parquet object and reads it back, checking size, SHA-256 and row count.
2. With the successful pilot readback and separate approval for the remainder, run `python -m app.jobs.v6_r2_transfer remaining --approve <remaining-digest> --confirm-private-bucket`. The command verifies the pilot again and processes the other Parquet files. After all readbacks pass, it writes the unchanged candidate manifest under the staging prefix.

Every write uses `If-None-Match: *`. A 412 response triggers a readback. An existing object is accepted only when its bytes and required metadata match. On a mismatch or transport failure, the command stops. A retry with the same approved plan verifies existing objects and resumes without overwriting them.

All keys belong to `staging/v6-cc0/`. The staged manifest retains its candidate status. These commands do not access PostgreSQL, activate the reader or import historical matches into the application database.
