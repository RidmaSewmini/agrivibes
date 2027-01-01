# AgriVibe

An AI agricultural assistant for Sri Lankan farmers built with FastAPI, LangChain/LangGraph, FastMCP (`FieldSat`), Pinecone, Gradio, and Langfuse. Originally created as the STEM-Link AI Engineer Bootcamp starter (`4431420`), extended with **Case 03 (Safety Net)** and **Case 05 (Ask First)**.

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

![AgriVibe Architecture](docs/architecture.svg)

See [`docs/architecture.md`](docs/architecture.md) for the Mermaid architecture diagram and component notes.

- **Original 5-Agent Architecture:** `Gradio Frontend` (`:7860`) -> `FastAPI Backend` (`:8000`, internal) -> `Orchestrator` coordinating `Farm Context`, `Weather`, `FieldOracle` (2-stage Pinecone RAG + `bge-reranker-v2-m3`), and `Advisory` (`return_direct=True`), backed by the `FieldSat` MCP server (`:8001/mcp`, internal).
- **Case 03 — Safety Net:**
  - `DirectPromptInjectionGuard` before any model or specialist calls.
  - Sri Lankan PII redaction (`redact_pii()` + `PIIMiddleware`) for phone numbers, old NIC (`9 digits + V/X`), and new NIC (`12 digits`) across inputs, answers, logs, and Langfuse traces.
  - Sync + async `ToolOutputFence` on both FieldSat MCP tools and `FieldOracle.search_knowledge` (verified offline against `corpus_attack/*.pdf`).
  - Normalized, context-aware `DoseRangeCheck` (150 kg/ha demonstration policy cap) preserving warnings and evidence lines.
- **Case 05 — Ask First:**
  - `Asia/Colombo` current-date injection (`today_colombo`) with deterministic `CURRENT_DATE` test override.
  - Structured clarification gate (`missing_decision_fields()`, `detect_evidence_conflict()`, `build_clarification_message()`) preserving heavy-rain warnings and poor/unavailable satellite status.
  - Multi-turn `pending_decision` persistence (`PendingDecisionMiddleware` + `Command`-returning `ask_advisory_agent`), cancellation/field-change clearing, and synthetic-document disclaimers (`SYNTHETIC_DISCLAIMER`).
  - Anonymous per-session browser identities (`anon-<uuid4>`) in `frontend/app.py` and `user_id:thread_id` checkpoint scoping.

## 3. Technology Stack

- **Backend:** Python 3.12, `uv`, FastAPI, LangChain (`langchain[mcp]`), LangGraph (`InMemorySaver`, `InMemoryStore`), Pydantic Settings, `pypdf`.
- **LLM & Retrieval:** OpenAI (`openai:gpt-6-luna` configured for this project; starter default `openai:gpt-5.6-luna`, `text-embedding-3-small`, `omni-moderation-latest`), Pinecone (`fieldoracle` index + `bge-reranker-v2-m3`).
- **MCP & Data:** FastMCP (`fieldsat`), Copernicus Data Space Sentinel-2 API, Open-Meteo API.
- **Frontend & Ops:** Gradio 6, `httpx`, Langfuse, Docker Compose (`compose.yaml`), Caddy (HTTPS).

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

## 5. Knowledge Document Ingestion (`POST /documents`)

The Pinecone `fieldoracle` index starts empty. To populate it with the three synthetic teaching PDFs in `backend/samples/` without exposing backend port `8000` publicly, upload them from inside the Docker Compose network:

```powershell
# 1. Copy sample PDFs into the running backend container
docker compose cp backend/samples/paddy_cultivation_guide.pdf backend:/tmp/paddy_cultivation_guide.pdf
docker compose cp backend/samples/fertiliser_subsidy_circular_2026.pdf backend:/tmp/fertiliser_subsidy_circular_2026.pdf
docker compose cp backend/samples/minneriya_field_records_2026.pdf backend:/tmp/minneriya_field_records_2026.pdf

# 2. Upload each PDF with its required category (cultivation_guide | policy | farm_record)
docker compose exec backend python -c "
import httpx
files = [
    ('/tmp/paddy_cultivation_guide.pdf', 'cultivation_guide'),
    ('/tmp/fertiliser_subsidy_circular_2026.pdf', 'policy'),
    ('/tmp/minneriya_field_records_2026.pdf', 'farm_record'),
]
for path, cat in files:
    name = path.split('/')[-1]
    with open(path, 'rb') as f:
        r = httpx.post('http://127.0.0.1:8000/documents', files={'file': (name, f, 'application/pdf')}, data={'category': cat}, timeout=60)
    print(r.status_code, r.text)
"

# 3. Remove temporary copies
docker compose exec backend rm /tmp/paddy_cultivation_guide.pdf /tmp/fertiliser_subsidy_circular_2026.pdf /tmp/minneriya_field_records_2026.pdf
```

## 6. Environment Variables

Never commit `.env` files or secrets. All defaults below are verified against `backend/src/agrivibe/config.py`, `frontend/settings.py`, `fieldsat/src/fieldsat/cli.py`, and `compose.yaml`.

### Starter Configuration (`backend`, `fieldsat`, `frontend`)

| Variable | Service | Required | Default | Purpose |
|---|---|---|---|---|
| `OPENAI_API_KEY` | `backend` | **Yes** | — | OpenAI API key for chat, embeddings, moderation, and judge |
| `PINECONE_API_KEY` | `backend` | **Yes** | — | Pinecone API key for vector store and reranking |
| `COPERNICUS_CLIENT_ID` | `fieldsat` | **Yes** (live/Docker) | — | Copernicus Data Space OAuth client ID (not needed with `--demo`) |
| `COPERNICUS_CLIENT_SECRET` | `fieldsat` | **Yes** (live/Docker) | — | Copernicus Data Space OAuth client secret (not needed with `--demo`) |
| `CHAT_MODEL` | `backend` | No | `openai:gpt-5.6-luna` | Chat model identifier (`openai:gpt-6-luna` used in this project) |
| `JUDGE_MODEL` | `backend` | No | `openai:gpt-5.6-luna` | LLM-as-judge model (`openai:gpt-6-luna` used in this project) |
| `EMBEDDING_MODEL` | `backend` | No | `text-embedding-3-small` | OpenAI embedding model |
| `EMBEDDING_DIMENSION` | `backend` | No | `1536` | Pinecone index vector dimension |
| `PINECONE_INDEX` | `backend` | No | `fieldoracle` | Pinecone index name |
| `PINECONE_CLOUD` / `PINECONE_REGION` | `backend` | No | `aws` / `us-east-1` | Pinecone Serverless spec if index is auto-created |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `backend` | No | `1000` / `150` | PDF text splitter parameters |
| `SEARCH_K` | `backend` | No | `4` | Final passages returned per search |
| `RERANKER` | `backend` | No | `pinecone` | Second-stage reranker (`pinecone` or `none`) |
| `RERANK_MODEL` / `RERANK_CANDIDATES` | `backend` | No | `bge-reranker-v2-m3` / `20` | Cross-encoder model and first-stage shortlist size |
| `FIELDSAT_URL` | `backend` | No | `http://127.0.0.1:8001/mcp` | FieldSat MCP endpoint (`http://fieldsat:8001/mcp` in Compose) |
| `CORS_ORIGINS` | `backend` | No | `["http://localhost:3000"]` | Allowed CORS origins (JSON list) |
| `GUARDRAILS` | `backend` | No | `true` | Enables/disables Safety Net guardrails |
| `MODERATION` | `backend` | No | `true` | Enables/disables OpenAI input moderation |
| `MODERATION_MODEL` | `backend` | No | `omni-moderation-latest` | OpenAI moderation endpoint model |
| `MAX_DOSE_KG_PER_HA` | `backend` | No | `150` | Maximum fertiliser dose per application before `DoseRangeCheck` withholds it. **Demonstration safeguard only — not an officially approved universal agricultural dosage.** |
| `MAX_MODEL_CALLS` / `MAX_TOOL_CALLS` | `backend` | No | `12` / `10` | Per-turn orchestrator loop limits |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | `backend` | No | `None` | Langfuse tracing & `/feedback` credentials (optional) |
| `LANGFUSE_BASE_URL` / `LANGFUSE_ENVIRONMENT` | `backend` | No | `https://cloud.langfuse.com` / `development` | Langfuse host and environment tag (`production` in Compose) |
| `STEMLINK_MCP_DEMO` | `fieldsat` | No | unset (`"1"` enables `--demo`) | Runs FieldSat CLI with offline deterministic fixtures |
| `AGRIVIBE_API` | `frontend` | No | `http://127.0.0.1:8000` | Backend base URL (`http://backend:8000` in Compose) |
| `AGRIVIBE_BACKEND_MODE` | `frontend` | No | `fullstack` | Set to `lesson2` in Compose and local runs (this backend has no `/threads` endpoints) |
| `AGRIVIBE_LESSON2_USER_ID` | `frontend` | No | `farmer-001` | Fallback user ID in `lesson2` mode when no `session_id` is passed |
| `AGRIVIBE_TIMEOUT` | `frontend` | No | `180` | HTTP timeout in seconds per chat turn |
| `FARMER_ID` / `FARMER_NAME` | `frontend` | No | `frm_7f3a9c2e` / `Nimal Perera` | Display/log fallback values on the UI |
| `FRONTEND_PORT` | Compose | No | `7860` | Host port mapped to Gradio `7860` |

### Variables Introduced by Extensions

| Variable | Service | Required | Default | Extension & Purpose |
|---|---|---|---|---|
| `CURRENT_DATE` | `backend` | No | `None` (live `Asia/Colombo`) | **Case 05 (Ask First):** Optional `YYYY-MM-DD` override for deterministic temporal testing in `today_colombo()` |
| `ASK_FIRST_GATE` | `backend` | No | `true` | **Case 05 (Ask First):** Enables structured clarification gating (`missing_decision_fields`) before `ask_advisory_agent` executes |

## 7. Automated Testing (`186 / 186 passed`)

```powershell
cd backend;  $env:PYTHONUTF8="1"; uv run --no-sync pytest -q                # 83 passed
cd frontend; $env:PYTHONUTF8="1"; uv run --no-sync pytest -q                # 48 passed
cd fieldsat; $env:PYTHONUTF8="1"; uv run --no-sync pytest -o addopts="" -q  # 55 passed
```

## 8. Golden & Matched Baseline Evaluations

```powershell
cd backend; $env:PYTHONUTF8="1"
# V4 extension benchmark (16 items x 3 runs)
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
| **Combined Extension** (48 evals) | `38 / 48` (`79.17%`) | **`43 / 48` (`89.58%`)** | **+10.42 pp** (failures: `10 -> 5`) |
| **Original Golden** (21 evals) | `21 / 21` (`100%`) | `18 / 21` (`85.71%`) | `evals.gate` **PASS** (`0.86 >= 0.75`) |
| **Compatibility** (6 evals) | — | `5 / 6` (`83.33%`) | — |

## 9. Deployment & Langfuse Observability

- **Azure Deployment:** Deployed at https://agrivibe-ridma.indiasouthcentral.cloudapp.azure.com/ (commit `70db3eb` on Ubuntu 24.04 LTS using Docker Compose, Caddy, and Let's Encrypt HTTPS). See the full step-by-step guide in [`docs/deployment.md`](docs/deployment.md).
- **Langfuse:** Captures per-turn traces, tool spans, guardrail/tool-error scores, user feedback (`👍`/`👎`), and experiment runs (`agrivibe-golden`) with `redact_pii()` masking.

## 10. Limitations & Detailed Documentation

- Pattern-based injection/PII checks are not comprehensive; anonymous session IDs are not full authentication; `InMemorySaver`/`InMemoryStore` reset on restart; synthetic teaching PDFs are not official agronomic/legal advice.
- See [`docs/extension.md`](docs/extension.md), [`docs/deployment.md`](docs/deployment.md), [`docs/architecture.md`](docs/architecture.md), [`docs/evaluation-evidence/report.md`](docs/evaluation-evidence/report.md), and [`docs/matched-baseline-report.md`](docs/matched-baseline-report.md).
