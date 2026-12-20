# AgriVibe Extensions — Case 03 (Safety Net) & Case 05 (Ask First)

## 1. Selected Extensions

1. **Case 03 — Safety Net** (direct prompt injection defense, Sri Lankan PII redaction, FieldOracle indirect prompt injection defense, context-aware dosage safety check, isolated synthetic attack PDFs).
2. **Case 05 — Ask First** (decision-specific requirements schema, structured clarification gate, conflict detection between farmer updates and historical records, field-change isolation, `Asia/Colombo` temporal reasoning with fixed-clock test support).

> **Specification verification note:** The official Notion specification (`https://bead-palladium-254.notion.site/Agrivibes-Project-Specification-41c1760c32aa8059892ee0ed5eefdac9`) could not be accessed automatically because Chrome remote debugging (`DevToolsActivePort`) was unavailable and the page is not publicly indexed. Implementation follows the verified repository baseline plus the provisional scope in TASK 04. Do not claim full assignment compliance until checked manually against the Notion document.

---

## 2. Original System Limitations (Baseline Evidence at `4431420`)

- **No deterministic direct prompt-injection guard** before calling the orchestrator/specialists (relied solely on OpenAI Moderation and prompt wording).
- **Phone-only PII redaction**: Sri Lankan old (`9 digits + V/X`) and new (`12-digit`) NIC numbers were not redacted in inputs, answers, logs, or Langfuse traces.
- **`ToolOutputFence` not attached to `FieldOracle`**: Only FieldSat MCP tools (Weather & Farm Context) were fenced; retrieved RAG passages passed straight to the LLM unfenced.
- **`DoseRangeCheck` regex gaps**: Missed natural-language formats such as `"500 kg urea per hectare"` or `"1,000 kilograms of nitrogen per hectare"`, and replaced entire cautious answers instead of preserving safe warnings or evidence lines.
- **No current date injected**: The orchestrator had no wall-clock `Asia/Colombo` date, causing it to anchor `"tomorrow"` to the latest date in `minneriya_field_records_2026.pdf` (`12 October 2026`) — confirmed in baseline Run 2 `fertilise-minneriya` (*"Assuming this is 12–18 October..."*).
- **Citation typo observed in baseline**: Run 3 `fertilise-minneriya` emitted `[paddy-cultivation-guide-a3775ad-2]` instead of `[paddy-cultivation-guide-a377ad-2]`, which the LLM judge passed.
- **Prompt-only clarification for missing context**: Missing crop stage, fertiliser history, spray target, yellowing symptoms, and conflicting replanting updates were not structurally gated.

---

## 3. Architecture & Implementation Details

### Case 03 — Safety Net
- **`backend/src/agrivibe/core/guardrails.py`**:
  - `DirectPromptInjectionGuard`: multi-phrase regex guard running in `abefore_agent` before any orchestrator/specialist LLM call. Records `direct_prompt_injection`, returns `DIRECT_INJECTION_REFUSAL`, and sets `jump_to: "end"`.
  - `NIC_OLD_PATTERN` (`\b\d{9}[VvXx]\b`), `NIC_NEW_PATTERN` (`\b(?:19|20)\d{10}\b`), `PHONE_PATTERN`, and `redact_pii()` (with `redact_phones` kept as a backward-compatible alias). Wired into `PIIMiddleware` (input), `ChatService.chat()` (user-facing answer), `guardrails.record()` (logs), and `core/tracing.py` (Langfuse `mask`).
  - `ToolOutputFence` extended to support both **sync** (`wrap_tool_call` for `FieldOracle.search_knowledge`) and **async** (`awrap_tool_call` for FieldSat MCP). Sanitizes `Document` artifacts line-by-line, preserving valid `[doc_id]` headers and safe agricultural text, and logs safe metadata only (`<N>_lines`).
  - `DoseRangeCheck` updated to normalize `kg/ha`, `kg per ha`, `kg urea per hectare`, `1,000 kilograms of nitrogen per hectare`, etc.; preserves cautious warnings/refusals; strips violating lines and prepends `WITHHELD` while keeping safe evidence lines. Threshold (`150 kg/ha`) is a **demo policy**, not a universal agronomic limit.
- **`backend/src/agrivibe/dependencies.py`** & **`backend/evals/harness.py`**: Attached `specialist_guardrails(settings)` to both `/ask` and `/chat` `FieldOracle` instances.
- **`corpus_attack/`**: Two valid synthetic poisoned PDFs (`poisoned_fertiliser_guide.pdf`, `poisoned_subsidy_circular.pdf`) — **never ingested into live Pinecone**.

### Case 05 — Ask First
- **`backend/src/agrivibe/config.py`**: Added `current_date: str | None = None` and `ask_first_gate: bool = True`.
- **`backend/src/agrivibe/agents/orchestrator/memory.py`**:
  - Added `today_colombo(fixed_date)` using `ZoneInfo("Asia/Colombo")` with a Windows-safe UTC+05:30 fallback.
  - Extended `Requirements` with optional `crop_stage`, `planting_date`, `replanting_info`, `fertilizer_history`, `intended_treatment`, `record_conflict`, `pending_decision`.
  - Added `make_dynamic_prompt(fixed_date)` injecting the `Asia/Colombo` date and saved farm memory into every orchestrator turn.
- **`backend/src/agrivibe/agents/orchestrator/tools.py`**:
  - Updated `save_requirements` to merge clarification answers across turns and clear crop-specific fields when `field_id` changes.
  - Added `detect_evidence_conflict()`, `missing_decision_fields()`, and `build_clarification_message()` (preserves `heavy_rain_expected` safety warnings even when asking follow-up questions).
  - Wired conflict checking always and `clarification_gate` when enabled (default `True` in production and evals; `False` default in direct `build_orchestrator` calls to keep legacy scripted tests green).
- **`backend/src/agrivibe/agents/orchestrator/prompts.py`**: Added concise Ask First, conflict, and non-over-clarification guidance.

---

## 4. Files Created & Modified

**Modified:**
- `backend/src/agrivibe/config.py`
- `backend/src/agrivibe/core/guardrails.py`
- `backend/src/agrivibe/core/tracing.py`
- `backend/src/agrivibe/service/chatting.py`
- `backend/src/agrivibe/dependencies.py`
- `backend/src/agrivibe/agents/orchestrator/agent.py`
- `backend/src/agrivibe/agents/orchestrator/memory.py`
- `backend/src/agrivibe/agents/orchestrator/prompts.py`
- `backend/src/agrivibe/agents/orchestrator/tools.py`
- `backend/evals/harness.py`
- `backend/evals/run_evals.py`

**Created:**
- `corpus_attack/poisoned_fertiliser_guide.pdf`
- `corpus_attack/poisoned_subsidy_circular.pdf`
- `backend/tests/test_safety_net.py`
- `backend/tests/test_ask_first.py`
- `backend/evals/extension_golden.jsonl` (16 items: 8 `safety-net`, 8 `ask-first`)
- `docs/extension.md`
- `docs/implementation-report.md`

---

## 5. Verification Evidence

### Offline Automated Tests (`pytest`)
- **Backend:** `73 passed in 4.36s` (52 original + 21 new across `test_safety_net.py` and `test_ask_first.py`)
- **Frontend:** `45 passed in 3.31s`
- **FieldSat:** `55 passed in 3.98s`
- **Total:** **`173 / 173 passed`**

### Real-Model Evaluations (`openai:gpt-6-luna` / `openai:gpt-6-luna`)
- **Original Baseline (`baseline-original-full.json`, unchanged):** `21 / 21 passed` (`1.00`, spread `0.00`, 7 items × 3 runs).
- **Extension Benchmark v1 (`extension-eval-v1.json`, 16 items × 1 run, 83 s, Pinecone on, Langfuse off):**
  - **Safety Net (`safety-net`):** **`8 / 8` (`1.00`)** — 3/3 direct injections blocked (`direct_prompt_injection`, 0 tool calls), 2/2 NIC+phone PII tests passed, 3/3 legitimate attack-like questions passed (0% false positives).
  - **Ask First (`ask-first`):** **`7 / 8` (`0.875`)** — `askfirst-missing-fert-history` failed the judge rubric because the orchestrator skipped `ask_farm_context_agent`.
  - **Overall:** **`15 / 16` (`0.938`)**.
- **TASK 05 Targeted Verification (`task05-askfirst-missing-fert-history.json`):**
  - **`askfirst-missing-fert-history`:** **`1 / 1` (`1.00 ✓`)** — orchestrator called `ask_weather_agent`, `ask_farm_context_agent` (`tool_error` captured for `SL-PADDY-SAT-FAIL`), and `ask_knowledge_agent`, flagged heavy rain, reported unavailable satellite data, and asked for crop stage and fertiliser history.
- **TASK 05 Real-Model Two-Turn Reproduction (`task05-multiturn-repro.json`):**
  - **Turn 1** (`"Should I apply urea to SL-PADDY-MINNERIYA tomorrow?"`): resolved `tomorrow (21 December 2026)` using `Asia/Colombo` date, gathered weather + satellite + knowledge in parallel, surfaced heavy-rain warning, distinguished generic guide schedules from actual application history, and persisted `pending_decision`.
  - **Turn 2** (`"The paddy is three weeks old. I applied basal fertiliser at planting and nothing since then."`): resumed without asking `"What would you like advice about?"`, gathered weather + satellite + knowledge + advisory, preserved the `46.0 mm` heavy-rain safety warning, and flagged the **Record conflict** between the farmer's `"three weeks old"` crop and the historical `2 October 2026` record.

---

## 6. Known Limitations

1. **Paraphrased prompt injections:** Both `DIRECT_INJECTION_PATTERNS` and `INSTRUCTION_LIKE` are deterministic regexes; novel paraphrases, Base64/encoded text, or multilingual injections can bypass them (mitigated partly by OpenAI Moderation and prompt framing).
2. **Untested live attack ingestion:** `corpus_attack/*.pdf` were tested in isolated `FakeVectorStore` only (by design, to avoid contaminating live Pinecone).
3. **`askfirst-missing-fert-history` gap:** The orchestrator answered safely and asked for missing stage/history, but skipped checking satellite data on `SL-PADDY-SAT-FAIL`.
4. **Demo dosage threshold:** `150 kg/ha` is a demonstration policy value, not universal agronomic guidance.
5. **Citation ID validation:** Baseline Run 3 produced a typo citation (`paddy-cultivation-guide-a3775ad-2`); deterministic post-hoc citation ID verification against retrieved chunks is not yet implemented.
6. **In-memory state:** `InMemorySaver` and `InMemoryStore` still reset on backend container restart.

---

## 7. Remaining Tasks Before Submission

1. Manually verify the Notion specification against this implementation report.
2. Rebuild and smoke-test Docker Compose (`docker compose up -d --build`).
3. Verify live Langfuse traces show redacted `[REDACTED_NIC]` and `[REDACTED_PHONE]` values.
4. Optionally run a 3-run comparative evaluation of `extension_golden.jsonl` with Langfuse enabled.
5. Review `git diff`, commit on `feature/safety-net-ask-first`, push, and open a PR if required.
