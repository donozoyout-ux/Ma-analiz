# MA-ANALİZ: On-demand AI commentary (draft, production disabled)

The home screen displays **source-backed statistical previews** separately from
**published, calibrated model predictions**. A user may request a Turkish AI
interpretation of a still-prematch preview; the model can only select predefined
evidence IDs, and the server renders fixed text from verified input facts.

## Safety controls

- Default `AI_ON_DEMAND_PREVIEW_ENABLED` is **off**. Without explicit
  production approval, no Groq call and no R2/SQL read on this endpoint.
- Groq credentials and selected model come from existing private Render
  configuration; no keys are sent to the browser, logs or git.
- Only a *currently active* unpublished `PREVIEW` match on today's R2
  source-backed feed may be analyzed. Match ID and input SHA-256 must match;
  source observation and computation must precede real kickoff. After kickoff
  the endpoint rejects the request.
- A bounded global in-process budget of 10 Groq calls/hour and 10-minute cache
  per match/input revision avoids accidental repeated calls. A multi-worker
  rollout requires a shared durable budget, not implemented here.
- AI output uses the existing `daily_prediction_worker.commentary` schema:
  evidence ID/section validation prevents fabricated goals, odds, corners,
  cards, win percentages or freeform model prose from reaching the UI.
- Neither published prediction ledger nor PostgreSQL nor Cloudflare R2 is
  changed; `persistence=NOT_RUN`, `publication_status=UNPUBLISHED`.
- `MODEL_NOT_CALIBRATED` remains unchanged and AI commentary is *not*
  a probability forecast or betting recommendation.

## On-demand UI path

Go to General Overview → Analiz & AI → eligible daily statistical preview.
Click **AI yorumunu oluştur**. The response provides grounded commentary and
states that it is unpublished and unsaved. If AI is disabled, source evidence
is missing, or the match has started, the UI reports the reason and does not
claim an AI prediction.

## Deployment gates

1. Review the PR's backend, frontend and accessibility CI.
2. Independently check the Groq provider model/API access and costs.
3. Approve a controlled production deploy from the compatible release branch,
   *not* the nested V4.8 results archive branch.
4. In Render only after approval, set `AI_ON_DEMAND_PREVIEW_ENABLED=true`.
   No background cron or public auto-generation.
5. Validate a future prematch fixture with exact R2 receipt. Check browser
   layout at mobile (390px) and desktop (1280px); also test with feature
   disabled, missing data and live match cutoff.
6. Keep `AUTO_RETENTION_DELETE_ENABLED=false` and
   `OPERATIONAL_DELETE_ENABLED=false`.

The live production UI could not be visually opened in this assistant session;
review of React components and CI does not substitute for an actual screenshot.
