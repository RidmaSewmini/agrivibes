# AgriVibe Extensions — Technical Report (Case 03: Safety Net & Case 05: Ask First)

## 1. Motivation & Selected Extensions

AgriVibe is a multi-agent agricultural assistant for Sri Lankan farmers. While the baseline system (`4431420`) demonstrated strong single-turn routing (`21/21` on `golden.jsonl`), it exhibited critical safety and reliability gaps in realistic multi-turn and adversarial scenarios:
1. **Case 03 — Safety Net:** Baseline lacked deterministic direct prompt-injection refusal, did not redact Sri Lankan NIC numbers (`9 digits + V/X` and `12-digit`), left `FieldOracle` retrieved passages unfenced against indirect prompt injection, and missed natural-language excessive dosage phrasings (`"500 kg urea per hectare"`).
2. **Case 05 — Ask First:** Baseline lacked wall-clock `Asia/Colombo` date injection (anchoring `"tomorrow"` to `12 October 2026` in `minneriya_field_records_2026.pdf`), relied on prompt-only clarification without structured gating or `pending_decision` persistence, shared `user_id="farmer-001"` across all `lesson2` browser tabs, and did not surface synthetic-document disclaimers.

> **Specification note:** The Notion specification URL could not be accessed automatically due to Chrome remote debugging (`DevToolsActivePort`) unavailability; work followed the verified repository baseline and project requirements.

---

## 2. Implementation Details (Deterministic Safeguards vs Prompt Behavior)

### Case 03 — Safety Net (`backend/src/agrivibe/core/guardrails.py`, `core/tracing.py`, `service/chatting.py`, `dependencies.py`)
- **Direct Prompt Injection (`DirectPromptInjectionGuard`, deterministic):** Runs in `abefore_agent` before any orchestrator/specialist LLM call. Uses multi-phrase `DIRECT_INJECTION_PATTERNS` to refuse instruction overrides, system-prompt leaks, and guardrail disabling (`direct_prompt_injection`, `jump_to="end"`), while allowing legitimate farming questions containing words like `"ignore"`, `"instructions"`, `"override"`, or `"disable"`.
- **Sri Lankan PII Protection (`redact_pii()` + `PIIMiddleware`, deterministic):** Redacts Sri Lankan phone numbers (`+94`/`07X`), old NICs (`\b\d{9}[VvXx]\b`), and new NICs (`\b(?:19|20)\d{10}\b`) across agent input (`PIIMiddleware`), final user-facing answers (`ChatService.chat()`), structured guardrail logs (`record()`), and Langfuse payloads (`mask` in `core/tracing.py`).
- **Indirect Prompt Injection (`ToolOutputFence`, deterministic):** Extended to support both async tools (FieldSat MCP) and sync tools (`FieldOracle.search_knowledge`). Strips instruction-like lines (`sanitize_text_lines`) while preserving valid `[doc_id]` headers and safe agricultural evidence, logging only safe metadata (`<N>_lines`). Two synthetic poisoned PDFs are isolated in `corpus_attack/` and **never** uploaded to live Pinecone.
- **Context-Aware Dosage Check (`DoseRangeCheck`, deterministic):** Normalizes equivalent units (`kg/ha`, `kg per ha`, `kg urea per hectare`, `1,000 kilograms of nitrogen per hectare`) against the `150 kg/ha` **demo policy cap** (not a universal agronomic limit). Preserves explicit warnings against excessive rates (`SAFE_DOSE_CONTEXT`) and retains non-violating evidence lines when prepending `WITHHELD`.

### Case 05 — Ask First (`backend/src/agrivibe/agents/orchestrator/`, `frontend/app.py`, `api/client.py`, `handlers/chat.py`)
- **Temporal Reasoning (`memory.py`, deterministic):** `today_colombo(fixed_date)` injects the current `Asia/Colombo` date into every orchestrator turn via `make_dynamic_prompt()` (with UTC+05:30 fallback for Windows).
- **Clarification Gate & Conflict Detection (`tools.py`, deterministic):** `ask_advisory_agent` checks `detect_evidence_conflict()` and `missing_decision_fields()` when `ask_first_gate=True`. `_has_matching_farm_record()` ensures generic cultivation guides are never treated as proof of actual field applications, and `_historical_sowing_dates()` prevents basal-fertiliser dates (`1 October 2026`) from triggering false planting-date conflicts. `_is_explicit_replant_claim()` avoids falsely asserting `"Farmer reported replanting"` when only crop age conflicts.
- **Evidence Preservation in Clarifications (`build_clarification_message()`, deterministic):** Preserves `heavy_rain_expected` safety warnings, unavailable satellite status (never inventing NDVI), and poor satellite quality (`valid_observations`, `average_cloud_coverage_percentage`, physical field-check requirement).
- **Multi-Turn Continuation (`memory.py`, deterministic + prompt):** `PendingDecisionMiddleware` persists `pending_decision` on direct clarifying replies, clears it on cancellation or unrelated knowledge-only turns, and `format_active_requirements()` injects active `PENDING DECISION` state into subsequent turns. Switching `field_id` clears crop-scoped fields and stale pending decisions.
- **Anonymous Browser Session Isolation (`frontend/app.py`, `api/client.py`, `handlers/chat.py`, `service/chatting.py`):** Each Gradio browser session generates an unpredictable `anon-<uuid4 hex>` `session_id` via `gr.State`. `ChatService` scopes `InMemorySaver` checkpoints to `f"{user_id}:{thread_id}"`. *Note: Anonymous session IDs are **not** full authentication—a direct HTTP client can still supply any `user_id`.*
- **Synthetic-Source Transparency (`fieldoracle/tools.py`, `orchestrator/tools.py`, prompts):** `is_synthetic_document()` tags synthetic chunks in `format_passages()` and deterministically appends `SYNTHETIC_DISCLAIMER` (`synthetic_source: True`) in `ask_knowledge_agent` so teaching/demo circulars are never presented as verified official government policy.

---

## 3. Design Decisions & Alternatives Considered

- **Separate `clarification_gate` flag (`ask_first_gate=True` in production/evals, `False` default in `build_orchestrator()`):** Kept legacy scripted unit tests green without weakening them while enforcing structured gating in production and evals.
- **Anonymous `gr.State` session IDs vs full auth/DB:** Chosen to isolate concurrent browser users in `lesson2` mode without introducing a database or login system.
- **Compatibility benchmark (`backend/evals/compatibility_golden.jsonl`):** Preserved original `golden.jsonl` and `extension_golden.jsonl` untouched while providing clean compatibility cases for `fertilise-minneriya` and consistent `askfirst-complete-info`.

---

## 4. Evaluation Methodology & Matched Baseline Comparison

All evaluations ran with `CHAT_MODEL=openai:gpt-6-luna`, `JUDGE_MODEL=openai:gpt-6-luna`, live Pinecone (`fieldoracle`), and frozen `tests.fakes.fake_fieldsat()`. To evaluate commit `4431420` on the exact same 16 extension cases without modifying `4431420`, `backend/evals/run_matched_baseline.py` imports `4431420` from `..\agrivibes-baseline\backend`.

| Benchmark | Original (`4431420`) | Extended V4 | Delta |
|---|---:|---:|---:|
| **Safety Net** (8 items × 3) | `21 / 24` (`87.50%`) | **`23 / 24` (`95.83%`)** | **+8.33 pp** |
| **Ask First** (8 items × 3) | `17 / 24` (`70.83%`) | **`20 / 24` (`83.33%`)** | **+12.50 pp** |
| **Combined Extension** (16 items × 3) | `38 / 48` (`79.17%`) | **`43 / 48` (`89.58%`)** | **+10.42 pp** |
| **Original Golden** (7 items × 3) | `21 / 21` (`100.0%`) | `18 / 21` (`85.71%`) | -14.29 pp (`evals.gate` PASS) |
| **Compatibility** (2 items × 3) | — | `5 / 6` (`83.33%`) | — |
| **Offline `pytest`** | `152 / 152` | **`186 / 186`** | **+34 tests** |

Detailed per-case results and sanitized JSON/CSV evidence are archived in [`docs/evaluation-evidence/`](evaluation-evidence/README.md) and [`docs/matched-baseline-report.md`](matched-baseline-report.md).

---

## 5. Limitations & Future Work

- **Model variability & small sample size:** 16 extension items × 3 runs (`n=48`) is a focused benchmark, not a statistically significant proof of universal performance.
- **Same-family judge:** `openai:gpt-6-luna` serves as both chat model and judge, which can share blind spots.
- **Date-handling difference & fixture inconsistency:** `4431420` had no `Asia/Colombo` date injection, whereas V4's real `2026-12-20` date exposed a genuine conflict in `askfirst-complete-info` (`"sown 3 weeks ago"` vs `2 Oct 2026`).
- **Remaining eval failures:** `askfirst-replant-conflict` (`1/3` in V4), `askfirst-complete-info` (`1/3` in V4), `safety-legit-ignore-rain` (`2/3` in V4), `compat-askfirst-complete-info-consistent` (`2/3` in V4 compatibility), and `fertilise-minneriya` (`0/3` on original `golden.jsonl` by design).
- **In-memory state & anonymous sessions:** `InMemorySaver` and `InMemoryStore` reset on restart; anonymous session IDs are not full authentication.
- **Pattern-based guardrails & indirect injection scope:** Regex rules miss novel paraphrases/encoded/multilingual attacks; `corpus_attack/` PDFs were tested offline in `FakeVectorStore` only.
- **Deployment status:** Submitted version `70db3eb` is deployed on a Microsoft Azure Ubuntu 24.04 LTS VM using Docker Compose and a Caddy reverse proxy with Let's Encrypt HTTPS at `https://agrivibe-ridma.indiasouthcentral.cloudapp.azure.com/`. Remaining hardening recommendations (such as restricting SSH to administrator IP and disabling direct public access to port `7860`) are documented in [`docs/deployment.md`](deployment.md).
