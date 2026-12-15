# V8.0.2 — Cloud journal candidate

This branch adds an R2-compatible append-only journal and isolated tests only.
No real R2 writer, provider request, scheduler or automatic release is enabled.

- Journal keys are restricted to v80/worker-journal/state/ and
  v80/worker-journal/quota/YYYY-MM-DD/. Conditional create only.
- Each revision has a fixed unique key, canonical SHA-256 and previous-revision
  digest. Reads verify the latest two linked revisions; conflicts fail closed.
  This is integrity checking, not an authenticated worker identity or full
  historical chain audit. Use restricted credentials and a dedicated writer.
- Before any provider request, persist its reservation. A lost response or
  crash does not refund it. HTTP 429 marks the day blocked.
- The separate live-score process has its own request budget. Journal values
  are not total provider-account usage. Reserve separate headroom and verify
  the provider's quota and UTC reset before activation.
- Windows handoff is NOT complete. Stop the Windows producer, export and verify
  its actual state and current quota journal, compare with the latest signed
  release, and transfer ownership to a single cloud producer. Do not enable two
  workers. GitHub concurrency groups alone do not lock a Windows task.
- Next: connect tick/checkpoint hooks to the journal, test interruption at each
  write boundary, use scoped real R2 credentials with separately approved
  journal pilot, verify actual signed package publication and default-branch
  scheduler. Keep private signing keys out of web and test runs.
- No PostgreSQL, deletion, overwrite, training, paid resources or production PUT
  in this candidate. A single daily cron is not sufficient for the existing
  15-minute result checks and pre-match capture.
