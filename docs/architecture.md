# AgriVibe System Architecture (V4 — Safety Net & Ask First)

This document describes the verified runtime architecture of AgriVibe (`70db3eb`), deployed on Microsoft Azure using Docker Compose and Caddy HTTPS.

## Architecture Diagram

```mermaid
flowchart TB
    Farmer["Farmer / Reviewer (Browser)"] -->|"HTTPS :443"| Caddy["Caddy Reverse Proxy<br/>Let's Encrypt TLS<br/>agrivibe-ridma.indiasouthcentral.cloudapp.azure.com"]

    subgraph AzureVM["Azure Ubuntu 24.04 LTS VM (Docker Compose)"]
        Caddy -->|"HTTP 127.0.0.1:7860"| FE["Frontend: Gradio 6<br/>frontend/app.py<br/>anon session_id (gr.State)<br/>fresh thread_id on New Chat"]

        FE -->|"POST /chat, POST /feedback, GET /health<br/>(httpx, internal Docker network)"| BE["Backend: FastAPI<br/>agrivibe.main:app :8000 (internal)"]

        subgraph Backend["AgriVibe Backend"]
            CS["ChatService<br/>scopes checkpoint: user_id:thread_id<br/>redacts PII in final answer"]
            SN_IN["Safety Net Input Middleware<br/>InputModeration -> DirectPromptInjectionGuard<br/>-> PIIMiddleware (Phone, Old/New NIC)<br/>-> Model/Tool Call Limits"]
            ORCH["Orchestrator Agent<br/>make_dynamic_prompt (Asia/Colombo date,<br/>saved farm confirmation, pending_decision)<br/>PendingDecisionMiddleware"]
            GATE["Ask First Clarification Gate<br/>missing_decision_fields()<br/>detect_evidence_conflict()<br/>build_clarification_message()"]
            MEM["In-Memory State (Reset on Restart)<br/>InMemorySaver (per user_id:thread_id)<br/>InMemoryStore (per user_id)"]

            FC["Farm Context Agent<br/>ToolOutputFence + ToolErrorCounter"]
            WA["Weather Agent<br/>ToolOutputFence + ToolErrorCounter"]
            FO["FieldOracle RAG Agent<br/>ToolOutputFence + ToolErrorCounter<br/>Synthetic Document Tagging"]
            ADV["Advisory Agent<br/>DoseRangeCheck (150 kg/ha demo cap)<br/>return_direct=True"]

            CS --> SN_IN --> ORCH
            ORCH --- MEM
            ORCH -->|"ask_farm_context_agent"| FC
            ORCH -->|"ask_weather_agent"| WA
            ORCH -->|"ask_knowledge_agent"| FO
            ORCH -->|"ask_advisory_agent"| GATE -->|"complete & no conflict"| ADV
            GATE -.->|"clarification / conflict + rain/sat warnings"| CS
        end

        FS["FieldSat MCP Server (:8001/mcp, internal)<br/>FastMCP: list_fields, get_satellite_analysis, get_weather_context"]
        ORCH -->|"list_fields"| FS
        FC -->|"get_satellite_analysis"| FS
        WA -->|"get_weather_context"| FS
    end

    subgraph External["External APIs & Cloud Services"]
        OAI["OpenAI API<br/>openai:gpt-6-luna / text-embedding-3-small / omni-moderation-latest"]
        PC["Pinecone Vector Store<br/>index: fieldoracle + bge-reranker-v2-m3"]
        COP["Copernicus Data Space<br/>Sentinel-2 NDVI"]
        OM["Open-Meteo API<br/>Rainfall & Humidity"]
        LF["Langfuse Observability<br/>Traces, Scores, redact_pii() mask"]
    end

    Backend --> OAI
    FO --> PC
    FS --> COP
    FS --> OM
    Backend -.-> LF
```

## Component Notes

- **Ingress & TLS (`Caddy`):** Terminates HTTPS on port `443` using Let's Encrypt and proxies traffic to the Gradio frontend on `127.0.0.1:7860`.
- **Frontend (`frontend/app.py`, `api/client.py`, `handlers/chat.py`):** Generates an unpredictable anonymous `session_id` (`anon-<uuid4 hex>`) per browser session via `gr.State`, and clears `thread_id` when starting a new chat.
- **Safety Net (`backend/src/agrivibe/core/guardrails.py`):** Deterministic `DirectPromptInjectionGuard`, Sri Lankan `PIIMiddleware` + `redact_pii()` (phones + old 9-digit V/X & new 12-digit NIC), sync+async `ToolOutputFence` on FieldSat and FieldOracle, call limits, and context-aware `DoseRangeCheck` (150 kg/ha demo cap).
- **Ask First (`backend/src/agrivibe/agents/orchestrator/`):** `make_dynamic_prompt` injects `Asia/Colombo` date and active `pending_decision`; `PendingDecisionMiddleware` persists/clears pending decisions; `ask_advisory_agent` enforces `missing_decision_fields()` and `detect_evidence_conflict()` while preserving rain and satellite warnings.
- **Internal Network Boundary:** `backend` (`8000`) and `fieldsat` (`8001`) are exposed only on the internal Docker Compose network (`compose.yaml`).
