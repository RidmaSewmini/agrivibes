# Tracked Evaluation Evidence

Raw evaluation outputs under `backend/evals/results/` are git-ignored by `backend/.gitignore`. This directory preserves **sanitized** copies and machine-readable summaries for submission review.

## Contents

- `summary.json` — Machine-readable summary across all 5 formal evaluation runs.
- `comparison.csv` — Per-case matched comparison between commit `4431420` (`baseline-matched-extension-v1.json`) and extended V4 (`extension-final-v4.json`).
- `report.md` — Concise evaluation summary table and gate result.
- `baseline-original-full.json` — Original `4431420` on the 7 original golden items (`21/21`).
- `baseline-matched-extension-v1.json` — Original `4431420` on the 16 extension items (`38/48`).
- `extension-final-v4.json` — Extended V4 on the 16 extension items (`43/48`).
- `extension-original-regression-v4.json` — Extended V4 on the 7 original golden items (`18/21`; `evals.gate` PASS).
- `extension-compatibility-v4.json` — Extended V4 on the 2 compatibility items (`5/6`).

## Sanitization Notes

- All JSON files were processed through `agrivibe.core.guardrails.redact_pii()` before copying here.
- No API keys, `.env` values, or private infrastructure identifiers are included.
- Evaluation scores, pass/fail flags, tool trajectories, and judge reasons are preserved unaltered.
