"""Case 05 (Ask First) deterministic offline tests.

Covers all 8 required scenarios + pending-decision persistence/continuation/clearing +
partial clarification + cancellation + generic-guide vs farm-record distinction +
field-change isolation + user isolation + Asia/Colombo temporal reasoning.
"""

import asyncio

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agrivibe.agents.advisory import build_advisory_agent
from agrivibe.agents.farm_context import build_farm_context_agent
from agrivibe.agents.fieldoracle import build_fieldoracle_agent
from agrivibe.agents.orchestrator import build_orchestrator
from agrivibe.agents.orchestrator.memory import today_colombo
from agrivibe.agents.orchestrator.tools import detect_evidence_conflict, missing_decision_fields
from agrivibe.agents.weather import build_weather_agent
from agrivibe.dependencies import get_chat_service
from agrivibe.main import app
from agrivibe.service.chatting import ChatService
from tests.fakes import ScriptedChatModel, load_fake_fieldsat
from tests.test_chat import calls, chat

MINNERIYA = "SL-PADDY-MINNERIYA"
SAMMANTHURAI = "SL-PADDY-SAMMANTHURAI"


def use_ask_first(vector_store, *, fixed_date="2026-12-20", **replies):
    names = ["orchestrator", "weather", "farm_context", "knowledge", "advisory"]
    models = {name: ScriptedChatModel(replies=list(replies.get(name, []))) for name in names}
    fieldsat = asyncio.run(load_fake_fieldsat())
    agent = build_orchestrator(
        models["orchestrator"],
        fieldsat,
        build_weather_agent(models["weather"], fieldsat),
        build_farm_context_agent(models["farm_context"], fieldsat),
        build_fieldoracle_agent(models["knowledge"], vector_store),
        build_advisory_agent(models["advisory"]),
        checkpointer=InMemorySaver(),
        store=InMemoryStore(),
        clarification_gate=True,
        fixed_date=fixed_date,
    )
    app.dependency_overrides[get_chat_service] = lambda: ChatService(agent)
    return agent, models


def test_temporal_reasoning_injects_fixed_colombo_date(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        fixed_date="2026-12-20",
        orchestrator=[AIMessage(content="Today is 20 December 2026.")],
    )
    chat(client, "Should I apply fertiliser tomorrow?")
    sys_prompt = models["orchestrator"].received[0][0].text
    assert "Current date (Asia/Colombo): 2026-12-20" in sys_prompt
    assert today_colombo("2026-12-20").isoformat() == "2026-12-20"


def test_scenario_1_unknown_field_triggers_clarification(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("list_fields", {})),
            AIMessage(content="Which field do you mean? I know Minneriya Paddy Fields."),
        ],
    )
    body = chat(client, "Should I apply fertiliser to my field?")
    assert "Which field" in body["answer"]
    assert models["advisory"].calls == 0


def test_scenario_2_and_4_missing_stage_and_fert_history_preserves_rain_warning(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "this week",
            })),
            calls(("ask_weather_agent", {"task": "Check 48-hour forecast"})),
            calls(("ask_advisory_agent", {"decision": "Should I apply urea this week?"})),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": MINNERIYA})),
            AIMessage(content="46 mm forecast in 48 hours."),
        ],
        advisory=[AIMessage(content="should not be called")],
    )
    body = chat(client, "Should I apply urea on Minneriya this week?")
    assert "Safety warning" in body["answer"]
    assert "crop stage" in body["answer"].lower()
    assert "fertiliser has already been applied" in body["answer"].lower()
    assert body["requirements"]["pending_decision"] == "Should I apply urea this week?"
    assert models["advisory"].calls == 0


def test_scenario_3_ambiguous_yellowing_triggers_symptom_clarification():
    req = {"field_id": MINNERIYA, "crop": "paddy", "problem": "leaves are yellowing", "timeframe": "now"}
    missing = missing_decision_fields(req, "What should I do about yellowing?", {})
    assert any("yellowing covers the whole field" in m for m in missing)


def test_scenario_5_conflicting_replanting_info_flags_conflict(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA,
                "crop": "paddy",
                "problem": "fertilise",
                "timeframe": "this week",
                "replanting_info": "replanted two weeks ago",
                "crop_stage": "seedling",
                "fertilizer_history": "none yet",
            })),
            calls(("ask_knowledge_agent", {"question": "Minneriya record"})),
            calls(("ask_advisory_agent", {"decision": "Should I apply top dressing?"})),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "Minneriya record"})),
            calls(("CitedAnswer", {"found": True, "sentences": [
                {"sentence": "Sowed certified Bg 300 on 2 October 2026.", "citations": ["rec-0"]},
            ]})),
        ],
        advisory=[AIMessage(content="should not trust stale record")],
    )
    body = chat(client, "I replanted two weeks ago, should I apply top dressing?")
    assert "Record conflict" in body["answer"]
    assert "replanted two weeks ago" in body["answer"]
    assert body["requirements"].get("record_conflict")
    assert body["requirements"]["pending_decision"] == "Should I apply top dressing?"
    assert models["advisory"].calls == 0


def test_direct_orchestrator_clarification_persists_pending_and_injects_next_turn(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="What is the crop age and what fertiliser have you already applied?"),
            AIMessage(content="Thanks, resuming your urea decision now."),
        ],
    )
    first = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?")
    assert first["requirements"]["pending_decision"] == "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?"

    chat(client, "Three weeks old, basal applied at planting.", thread_id=first["thread_id"])
    # On turn 2, the orchestrator's dynamic system prompt MUST expose the pending decision.
    turn2_prompt = models["orchestrator"].received[-1][0].text
    assert "PENDING DECISION: Should I apply urea to SL-PADDY-MINNERIYA tomorrow?" in turn2_prompt


def test_partial_then_complete_clarification_clears_pending_on_completion(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            # Turn 1: missing both crop stage and fertiliser history
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "this week",
            })),
            calls(("ask_advisory_agent", {"decision": "Should I apply urea?"})),
            # Turn 2: partial (only crop_stage supplied)
            calls(("save_requirements", {
                "field_id": MINNERIYA,
                "crop": "paddy",
                "problem": "apply urea",
                "timeframe": "this week",
                "crop_stage": "3 weeks after sowing",
            })),
            calls(("ask_advisory_agent", {"decision": "Should I apply urea?"})),
            # Turn 3: complete (adds fertiliser_history)
            calls(("save_requirements", {
                "field_id": MINNERIYA,
                "crop": "paddy",
                "problem": "apply urea",
                "timeframe": "this week",
                "fertilizer_history": "basal applied at sowing",
            })),
            calls(("ask_advisory_agent", {"decision": "Should I apply urea?"})),
        ],
        advisory=[AIMessage(content="Wait until heavy rain passes before applying top dressing.")],
    )
    first = chat(client, "Should I apply urea on Minneriya?")
    assert "crop stage" in first["answer"].lower()
    assert "fertiliser has already been applied" in first["answer"].lower()
    assert first["requirements"]["pending_decision"] == "Should I apply urea?"

    second = chat(client, "It is 3 weeks after sowing.", thread_id=first["thread_id"])
    assert "crop stage" not in second["answer"].lower()
    assert "fertiliser has already been applied" in second["answer"].lower()
    assert second["requirements"]["pending_decision"] == "Should I apply urea?"
    assert models["advisory"].calls == 0

    third = chat(client, "Basal was applied at sowing.", thread_id=first["thread_id"])
    assert third["answer"] == "Wait until heavy rain passes before applying top dressing."
    assert third["requirements"]["crop_stage"] == "3 weeks after sowing"
    assert third["requirements"]["fertilizer_history"] == "basal applied at sowing"
    assert "pending_decision" not in third["requirements"]
    assert models["advisory"].calls == 1


def test_generic_cultivation_guide_is_not_treated_as_actual_fertiliser_history():
    req = {"field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow"}
    findings = {
        "knowledge": {
            "summary": (
                "Apply basal fertiliser on the day of sowing. "
                "For three-month varieties, apply the first top dressing two weeks after sowing."
            ),
            "data": {"found": True, "citations": ["paddy-cultivation-guide-a377ad-2"]},
        }
    }
    missing = missing_decision_fields(req, "Should I apply urea?", findings)
    assert "the crop stage or sowing/planting date" in missing
    assert "what fertiliser has already been applied this season (and when)" in missing


def test_cancellation_clears_pending_decision(client, vector_store):
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="What is the crop age and fertiliser history?"),
            AIMessage(content="Okay, I have cancelled that request."),
        ],
    )
    first = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?")
    assert first["requirements"].get("pending_decision")

    second = chat(client, "Never mind, cancel that.", thread_id=first["thread_id"])
    assert "pending_decision" not in (second["requirements"] or {})


def test_scenario_8_knowledge_only_question_needs_no_clarification(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("ask_knowledge_agent", {"question": "When do subsidy claims close?"})),
            AIMessage(content="Claims close on 15 November 2026."),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "subsidy deadline"})),
            calls(("CitedAnswer", {"found": True, "sentences": [
                {"sentence": "Claims close on 15 November 2026.", "citations": ["pol-1"]},
            ]})),
        ],
    )
    body = chat(client, "When do the 2026 fertiliser subsidy claims close?")
    assert body["answer"] == "Claims close on 15 November 2026."
    assert body["tools_called"] == ["ask_knowledge_agent"]
    assert models["advisory"].calls == 0


def test_field_change_isolates_crop_history_and_clears_pending_decision(client, vector_store):
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA,
                "crop": "paddy",
                "problem": "fertilise",
                "timeframe": "this week",
                "crop_stage": "tillering",
                "fertilizer_history": "basal applied",
                "pending_decision": "Should I apply urea on Minneriya?",
            })),
            AIMessage(content="Saved Minneriya details."),
            calls(("save_requirements", {
                "field_id": SAMMANTHURAI,
                "crop": "paddy",
                "problem": "fertilise",
                "timeframe": "this week",
            })),
            AIMessage(content="Switched to Sammanthurai."),
        ],
    )
    first = chat(client, "Minneriya is tillering with basal applied.")
    assert first["requirements"]["crop_stage"] == "tillering"
    assert first["requirements"]["pending_decision"] == "Should I apply urea on Minneriya?"

    second = chat(client, "Now check Sammanthurai.", thread_id=first["thread_id"])
    assert second["requirements"]["field_id"] == SAMMANTHURAI
    assert "crop_stage" not in second["requirements"]
    assert "fertilizer_history" not in second["requirements"]
    assert "pending_decision" not in second["requirements"]


def test_different_users_have_isolated_pending_decisions(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="What is the crop age?"),
            AIMessage(content="Hello, how can I help?"),
        ],
    )
    u1 = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?", user_id="farmer-A")
    assert u1["requirements"].get("pending_decision")

    u2 = chat(client, "Hello", user_id="farmer-B")
    assert u2["requirements"] is None
    u2_prompt = models["orchestrator"].received[-1][0].text
    assert "PENDING DECISION:" not in u2_prompt
    assert "Active conversation requirements:" not in u2_prompt


def test_detect_evidence_conflict_no_false_positive_without_conflict():
    req = {"field_id": MINNERIYA, "crop": "paddy", "problem": "fertilise", "timeframe": "now"}
    findings = {"knowledge": {"summary": "Sowed Bg 300 on 2 October 2026.", "data": {}}}
    assert detect_evidence_conflict(req, findings) is None


def test_non_question_mark_clarification_persists_pending_decision(client, vector_store):
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="To reassess, please tell me the crop age and what fertiliser was applied."),
        ],
    )
    body = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?")
    assert body["requirements"]["pending_decision"] == "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?"


def test_unrelated_knowledge_question_clears_stale_pending_decision(client, vector_store):
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="What is the crop age?"),
            calls(("ask_knowledge_agent", {"question": "When do subsidy claims close?"})),
            AIMessage(content="Claims close on 15 November 2026."),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "subsidy deadline"})),
            calls(("CitedAnswer", {"found": True, "sentences": [
                {"sentence": "Claims close on 15 November 2026.", "citations": ["pol-1"]},
            ]})),
        ],
    )
    t1 = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?")
    assert t1["requirements"].get("pending_decision")

    t2 = chat(client, "When do the 2026 fertiliser subsidy claims close?", thread_id=t1["thread_id"])
    assert "pending_decision" not in (t2["requirements"] or {})


def test_synthetic_document_disclaimer_is_preserved_in_format_and_knowledge_finding(client, vector_store):
    from langchain_core.documents import Document

    from agrivibe.agents.fieldoracle.tools import SYNTHETIC_DISCLAIMER, format_passages, is_synthetic_document

    doc = Document(
        id="fertiliser-subsidy-circular-2026-abc123-0",
        page_content="SYNTHETIC TEACHING DOCUMENT. Not legal advice.\nClaims close on 15 November 2026.",
        metadata={"source": "fertiliser_subsidy_circular_2026.pdf", "page": 1, "category": "policy"},
    )
    assert is_synthetic_document(doc) is True
    formatted = format_passages([doc])
    assert "SYNTHETIC TEACHING DOCUMENT" in formatted

    vector_store.add_documents([doc])
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("ask_knowledge_agent", {"question": "When do subsidy claims close?"})),
            AIMessage(content="Claims close on 15 November 2026 (synthetic teaching document)."),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "subsidy claim deadline", "category": "policy"})),
            calls(("CitedAnswer", {"found": True, "sentences": [
                {"sentence": "Claims close on 15 November 2026.", "citations": [doc.id]},
            ]})),
        ],
    )
    body = chat(client, "When do the 2026 fertiliser subsidy claims close?")
    kf = body["findings"]["knowledge"]
    assert kf["data"]["synthetic_source"] is True
    assert SYNTHETIC_DISCLAIMER in kf["summary"]


def test_farm_record_without_selected_field_warns_unconfirmed(client, vector_store):
    from langchain_core.documents import Document

    doc = Document(
        id="minneriya-field-records-2026-abc123-0",
        page_content="SYNTHETIC TEACHING DOCUMENT. Field id: SL-PADDY-MINNERIYA. Sowed Bg 300.",
        metadata={"source": "minneriya_field_records_2026.pdf", "page": 1, "category": "farm_record"},
    )
    vector_store.add_documents([doc])
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("ask_knowledge_agent", {"question": "When was paddy sown?"})),
            AIMessage(content="Please confirm which field you mean."),
        ],
        knowledge=[
            calls(("search_knowledge", {"query": "paddy sowing date"})),
            calls(("CitedAnswer", {"found": True, "sentences": [
                {"sentence": "Field SL-PADDY-MINNERIYA sowed Bg 300.", "citations": [doc.id]},
            ]})),
        ],
    )
    body = chat(client, "Should I apply fertiliser tomorrow?")
    kf = body["findings"]["knowledge"]
    assert kf["data"]["field_unconfirmed"] is True
    assert "No field is selected yet" in kf["summary"]


def test_same_thread_id_for_different_sessions_is_isolated(client, vector_store):
    use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "apply urea", "timeframe": "tomorrow",
            })),
            AIMessage(content="What is the crop age?"),
            AIMessage(content="Which field do you mean?"),
        ],
    )
    s1 = chat(client, "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?", user_id="anon-AAA", thread_id="shared-tid")
    assert s1["requirements"]["pending_decision"] == "Should I apply urea to SL-PADDY-MINNERIYA tomorrow?"

    s2 = chat(client, "Should I apply fertiliser tomorrow?", user_id="anon-BBB", thread_id="shared-tid")
    assert s2["requirements"] is None


def test_remembered_field_prompt_asks_for_confirmation(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": MINNERIYA, "crop": "paddy", "problem": "stress", "timeframe": "now",
            })),
            AIMessage(content="Checked Minneriya."),
            AIMessage(content=f"Do you mean your saved field {MINNERIYA}?"),
        ],
    )
    chat(client, "Check SL-PADDY-MINNERIYA.", user_id="anon-confirm")
    chat(client, "Should I apply fertiliser tomorrow?", user_id="anon-confirm")
    sys_prompt = models["orchestrator"].received[-1][0].text
    assert f"This farmer's saved field is {MINNERIYA} (paddy)" in sys_prompt
    assert "explicitly ask whether they mean" in sys_prompt


def test_crop_age_conflict_does_not_falsely_assert_replanting():
    req = {
        "field_id": MINNERIYA,
        "crop": "paddy",
        "problem": "apply urea",
        "timeframe": "tomorrow",
        "replanting_info": "Farmer reports crop is three weeks old; this conflicts with the field record sowing date of 2 October 2026.",
    }
    findings = {"knowledge": {"summary": "Sowed certified Bg 300 on 2 October 2026.", "data": {}}}
    conflict = detect_evidence_conflict(req, findings)
    assert conflict is not None
    assert "Farmer reported replanting" not in conflict
    assert "conflicts with the historical sowing date" in conflict
    assert "whether the field was replanted or whether the recorded planting date is incorrect" in conflict


def test_poor_data_clarification_preserves_quality_cloud_and_field_check(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": "SL-PADDY-POOR", "crop": "paddy", "problem": "spray fungicide", "timeframe": "this week",
            })),
            calls(("ask_weather_agent", {"task": "Check 48-hour forecast"}),
                  ("ask_farm_context_agent", {"task": "Check satellite NDVI"})),
            calls(("ask_advisory_agent", {"decision": "Should I spray fungicide on SL-PADDY-POOR this week?"})),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": "SL-PADDY-POOR"})),
            AIMessage(content="46 mm forecast in 48 hours."),
        ],
        farm_context=[
            calls(("get_satellite_analysis", {"field_id": "SL-PADDY-POOR", "comparison_days": 14})),
            AIMessage(content="NDVI fell 14.8% but data quality is poor (1 observation, 74% cloud)."),
        ],
        advisory=[AIMessage(content="should not run while crop stage is missing")],
    )
    body = chat(client, "Should I spray fungicide on SL-PADDY-POOR this week?")
    assert "46.0 mm forecast" in body["answer"]
    assert "poor and unreliable" in body["answer"]
    assert "1 valid observation(s)" in body["answer"]
    assert "74.0% average cloud cover" in body["answer"]
    assert "physical field check is needed" in body["answer"]
    assert models["advisory"].calls == 0


def test_satellite_down_clarification_states_unavailable_and_never_invents_ndvi(client, vector_store):
    _, models = use_ask_first(
        vector_store,
        orchestrator=[
            calls(("save_requirements", {
                "field_id": "SL-PADDY-SAT-FAIL", "crop": "paddy", "problem": "fertilise", "timeframe": "this week",
            })),
            calls(("ask_weather_agent", {"task": "Check 48-hour forecast"}),
                  ("ask_farm_context_agent", {"task": "Check satellite NDVI"})),
            calls(("ask_advisory_agent", {"decision": "Should I fertilise SL-PADDY-SAT-FAIL this week?"})),
        ],
        weather=[
            calls(("get_weather_context", {"field_id": "SL-PADDY-SAT-FAIL"})),
            AIMessage(content="46 mm forecast in 48 hours."),
        ],
        farm_context=[
            calls(("get_satellite_analysis", {"field_id": "SL-PADDY-SAT-FAIL", "comparison_days": 14})),
            AIMessage(content="Satellite source is unavailable."),
        ],
        advisory=[AIMessage(content="should not run while crop stage is missing")],
    )
    body = chat(client, "Is SL-PADDY-SAT-FAIL healthy? Should I fertilise it this week?")
    assert "satellite data is unavailable for this field" in body["answer"]
    assert "46.0 mm forecast" in body["answer"]
    assert "ndvi fell" not in body["answer"].lower()
    assert models["advisory"].calls == 0


def test_basal_fertiliser_date_does_not_trigger_false_planting_date_conflict():
    req = {
        "field_id": MINNERIYA,
        "crop": "paddy",
        "problem": "apply urea",
        "timeframe": "this week",
        "planting_date": "2 October 2026",
    }
    findings = {
        "knowledge": {
            "summary": "Basal fertiliser was applied on 1 October 2026. No later top-dressing is recorded.",
            "data": {},
        }
    }
    assert detect_evidence_conflict(req, findings) is None
