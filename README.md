# AgriVibe

An AI agricultural assistant for Sri Lankan farmers built with FastAPI, LangChain/LangGraph, FastMCP (`FieldSat`), Pinecone, Gradio, and Langfuse. Originally created as the STEM-Link AI Engineer Bootcamp starter (`4431420`), extended on branch `feature/safety-net-ask-first` with **Case 03 (Safety Net)** and **Case 05 (Ask First)**.

## Live Application

- **Deployed URL:** https://agrivibe-ridma.indiasouthcentral.cloudapp.azure.com/
- **Deployed Version:** `70db3eb` on Microsoft Azure (Ubuntu 24.04 LTS VM) using Docker Compose, Caddy, and Let's Encrypt HTTPS.

## Demo Video

[▶ Watch the AgriVibe Project Demonstration](https://drive.google.com/file/d/1CcFL8z4f0j7BJxHiv_7tHff7cZqRS5qF/view?usp=sharing)

This video demonstrates the deployed AgriVibe multi-agent AI
system and the two implemented extensions:

- **Case 03 – Safety Net:** Prompt injection protection and
  personal information redaction.
- **Case 05 – Ask First:** Missing information detection and
  multi-turn clarification.
- Failure handling and recovery.
- Langfuse tracing and observability.
- Evaluation results and performance comparison.

## 1. Agricultural Problem & Overview

Smallholder paddy and tea farmers in Sri Lanka need timely, field-specific guidance (e.g., whether to apply urea or spray fungicide this week) that combines:
- **Satellite vegetation trends** (Sentinel-2 NDVI & data-quality checks via Copernicus),
- **Hyper-local rainfall history & 48-hour forecasts** (Open-Meteo), and
- **Cultivation guides, subsidy circulars, and farm records** with passage-level citations.

Unsafe or premature AI advice (e.g., recommending nitrogen before heavy rain, trusting cloud-corrupted satellite readings, leaking farmer NIC/phone PII, or obeying prompt injections) poses direct financial and agronomic risks.

## 2. Architecture & Selected Extensions

See [`docs/architecture.md`](docs/architecture.md) and [`docs/architecture.svg`](docs/architecture.svg) for the full system diagram.

- **Original 5-Agent Architecture:** `Gradio Frontend` (`:7860`) → `FastAPI Backend` (`:8000`) → `Orchestrator` coordinating `Farm Context`, `Weather`, `FieldOracle` (2-stage Pinecone RAG + `bge-reranker-v2-m3`), and `Advisory` (`return_direct=True`), backed by the `FieldSat` MCP server (`:8001/mcp`).
- **Case 03 — Safety Net:**
  - `DirectPromptInjectionGuard` before any model/specialist calls.
  - Sri Lankan PII redaction (`redact_pii()` + `PIIMiddleware`) for phone numbers, old NIC (`9 digits + V/X`), and new NIC (`12 digits`) across inputs, answers, logs, and Langfuse traces.
  - Sync + async `ToolOutputFence` on both FieldSat MCP tools and `FieldOracle.search_knowledge` (verified offline against `corpus_attack/*.pdf`).
  - Normalized, context-aware `DoseRangeCheck` (150 kg/ha demo policy cap) preserving warnings and evidence lines.
- **Case 05 — Ask First:**
  - `Asia/Colombo` current-date injection (`today_colombo`) with deterministic `CURRENT_DATE` test override.
  - Structured clarification gate (`missing_decision_fields()`, `detect_evidence_conflict()`, `build_clarification_message()`) preserving heavy-rain warnings and poor/unavailable satellite status.
  - Multi-turn `pending_decision` persistence (`PendingDecisionMiddleware` + `Command`-returning `ask_advisory_agent`), cancellation/field-change clearing, and synthetic-document disclaimers (`SYNTHETIC_DISCLAIMER`).
  - Anonymous per-session browser identities (`anon-<uuid4>`) in `frontend/app.py` and `user_id:thread_id` checkpoint scoping.

## 3. Technology Stack

- **Backend:** Python 3.12, `uv`, FastAPI, LangChain (`langchain[mcp]`), LangGraph (`InMemorySaver`, `InMemoryStore`), Pydantic Settings, `pypdf`.
- **LLM & Retrieval:** OpenAI (`openai:gpt-6-luna`, `text-embedding-3-small`, `omni-moderation-latest`), Pinecone (`fieldoracle` index + `bge-reranker-v2-m3`).
- **MCP & Data:** FastMCP (`fieldsat`), Copernicus Data Space Sentinel-2 API, Open-Meteo API.
- **Frontend & Ops:** Gradio 6, `httpx`, Langfuse, Docker Compose (`compose.yaml`).

## 4. Local Installation & Docker Setup

### Requirements
- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose v2
- OpenAI and Pinecone API keys (plus Copernicus Data Space OAuth credentials for live FieldSat / Docker)

### Option A: Run with Docker Compose
```powershell
Copy-Item .env.example .env   # Fill in required keys
docker compose up -d --build
```
The UI runs at `http://localhost:7860`.

### Option B: Run Locally with `uv` (3 terminals)
```powershell
# Terminal 1: FieldSat MCP (--demo works without Copernicus credentials)
cd fieldsat; uv sync --locked; Copy-Item .env.example .env
uv run fieldsat --demo --transport http --port 8001

# Terminal 2: Backend
cd backend; uv sync --locked; Copy-Item .env.example .env
uv run fastapi dev

# Terminal 3: Frontend
cd frontend; uv sync --locked; Copy-Item .env.example .env
$env:AGRIVIBE_BACKEND_MODE="lesson2"; uv run python app.py
```

## 5. Environment Variables (Names Only)

Never commit `.env` files or secrets. Required keys:
- `OPENAI_API_KEY`, `PINECONE_API_KEY`
- `COPERNICUS_CLIENT_ID`, `COPERNICUS_CLIENT_SECRET` (required for live FieldSat / Docker)

Common optional settings:
- `CHAT_MODEL`, `JUDGE_MODEL` (configured as `openai:gpt-6-luna` in this project)
- `MODERATION`, `GUARDRAILS`, `ASK_FIRST_GATE`, `CURRENT_DATE`
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, `LANGFUSE_ENVIRONMENT`
- `AGRIVIBE_API`, `AGRIVIBE_BACKEND_MODE`, `AGRIVIBE_TIMEOUT`, `FRONTEND_PORT`

## 6. Automated Testing (`186 / 186 passed`)

```powershell
cd backend;  $env:PYTHONUTF8="1"; uv run --no-sync pytest -q                # 83 passed
cd frontend; $env:PYTHONUTF8="1"; uv run --no-sync pytest -q                # 48 passed
cd fieldsat; $env:PYTHONUTF8="1"; uv run --no-sync pytest -o addopts="" -q  # 55 passed
```

## 7. Golden & Matched Baseline Evaluations

```powershell
cd backend; $env:PYTHONUTF8="1"
# V4 extension benchmark (16 items × 3 runs)
uv run --no-sync python -c "from dotenv import load_dotenv; load_dotenv('../.env', override=True); import runpy; runpy.run_module('evals.run_evals', run_name='__main__')" --golden evals/extension_golden.jsonl --set full --runs 3 --concurrency 2 --out extension-final-v4.json

# V4 original regression + quality gate check
uv run --no-sync python -m evals.gate --results evals/results/extension-original-regression-v4.json

# Matched baseline reproduction against commit 4431420 (from ..\agrivibes-baseline\backend)
uv run --no-sync python ..\..\agrivibes\backend\evals\run_matched_baseline.py --set full --runs 3 --run-name baseline-matched-extension-v1 --concurrency 2 --out baseline-matched-extension-v1.json
```

### Evaluation Results Summary

| Benchmark | Original (`4431420`) | Extended V4 | Notes |
|---|---:|---:|---|
| **Safety Net** (24 evals) | `21 / 24` (`87.50%`) | **`23 / 24` (`95.83%`)** | **+8.33 pp** (Direct injection `9/9`, PII `6/6`) |
| **Ask First** (24 evals) | `17 / 24` (`70.83%`) | **`20 / 24` (`83.33%`)** | **+12.50 pp** |
| **Combined Extension** (48 evals) | `38 / 48` (`79.17%`) | **`43 / 48` (`89.58%`)** | **+10.42 pp** (failures: `10 → 5`) |
| **Original Golden** (21 evals) | `21 / 21` (`100%`) | `18 / 21` (`85.71%`) | `evals.gate` **PASS** (`0.86 ≥ 0.75`) |
| **Compatibility** (6 evals) | — | `5 / 6` (`83.33%`) | — |

## 8. Azure Deployment & Langfuse Observability

- **Azure Ubuntu VM:** Hosts the 3-container Docker Compose stack (`frontend`, `backend`, `fieldsat`). Note: Azure currently runs an earlier commit (`674d867`); **final V4 redeployment and HTTPS/reviewer access configuration are pending**.
- **Langfuse:** Captures per-turn traces, tool spans, guardrail/tool-error scores, user feedback (`👍`/`👎`), and experiment runs (`agrivibe-golden`) with `redact_pii()` masking.

## 9. Limitations & Detailed Documentation

- Pattern-based injection/PII checks are not comprehensive; anonymous session IDs are not full authentication; `InMemorySaver`/`InMemoryStore` reset on restart; synthetic teaching PDFs are not official agronomic/legal advice.
- See [`docs/extension.md`](docs/extension.md), [`docs/architecture.md`](docs/architecture.md), [`docs/evaluation-evidence/report.md`](docs/evaluation-evidence/report.md), and [`docs/matched-baseline-report.md`](docs/matched-baseline-report.md).
