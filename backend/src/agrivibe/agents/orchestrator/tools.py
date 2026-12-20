"""The specialists, wrapped as tools. The orchestrator calls an agent the way it calls any tool.

This is LangChain's subagents pattern: each tool runs its specialist with `ainvoke` and
hands back the answer. The tools also connect the specialists to central memory (see
memory.py): they read the saved requirements into the specialist's task and write the
specialist's report to the findings.
"""

import json
import logging
import re

from langchain.messages import ToolMessage
from langchain.tools import BaseTool, ToolRuntime, tool
from langgraph.types import Command

from agrivibe.agents.fieldoracle.tools import SYNTHETIC_DISCLAIMER, is_synthetic_document
from agrivibe.agents.fieldsat import FieldContext
from agrivibe.agents.orchestrator.memory import (
    FIELD_SCOPED_FIELDS,
    AgriVibeState,
    FarmerContext,
    Finding,
    Requirements,
)

logger = logging.getLogger(__name__)

_FERTILISER_KEYWORDS = re.compile(r"\b(?:fertili[sz]\w*|urea|top[\s-]?dress\w*|nitrogen|basal|npk)\b", re.IGNORECASE)
_SPRAY_KEYWORDS = re.compile(r"\b(?:spray\w*|fungicide|pesticide|insecticide|herbicide|chemical)\b", re.IGNORECASE)
_YELLOWING_KEYWORDS = re.compile(r"\b(?:yellow\w*|weak growth|pale leaves)\b", re.IGNORECASE)
_REPLANT_KEYWORDS = re.compile(r"\b(?:replant\w*|re-sow\w*|resow\w*|re-plant\w*|new crop|planted again)\b", re.IGNORECASE)
_DATE_IN_TEXT = re.compile(r"\b(\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})\b", re.IGNORECASE)


def brief(task: str, requirements: Requirements | None) -> str:
    """Puts the saved requirements above the task, so every specialist works on the same field."""
    if not requirements:
        return task
    lines = [
        f"Field: {requirements['field_id']} ({requirements['crop']})",
        f"Farmer's problem: {requirements['problem']}",
        f"Time frame: {requirements['timeframe']}",
    ]
    for label, key in (
        ("Crop stage", "crop_stage"),
        ("Planting date", "planting_date"),
        ("Replanting update", "replanting_info"),
        ("Fertiliser history", "fertilizer_history"),
        ("Intended treatment", "intended_treatment"),
        ("Record conflict", "record_conflict"),
    ):
        val = requirements.get(key)
        if val:
            lines.append(f"{label}: {val}")
    return "\n".join(lines) + f"\n\n{task}"


def as_text(finding: Finding) -> str:
    """Writes a finding for a model to read: the summary, then the data as JSON."""
    if not finding["data"]:
        return finding["summary"]
    return f"{finding['summary']}\nData: {json.dumps(finding['data'])}"


def failed(error: Exception) -> Finding:
    """The finding for a specialist that raised, so one broken specialist does not end the whole answer."""
    return Finding(summary=f"This agent failed and returned nothing ({error}).", data={})


def save_finding(name: str, finding: Finding, runtime: ToolRuntime) -> Command:
    """Writes a specialist's finding to central memory and hands it to the orchestrator."""
    return Command(update={
        "findings": {name: finding},
        "messages": [ToolMessage(as_text(finding), tool_call_id=runtime.tool_call_id)],
    })


def _has_matching_farm_record(requirements: Requirements, knowledge: Finding | None) -> tuple[bool, bool]:
    """Returns (has_recorded_stage, has_recorded_fertiliser_history) ONLY from a matching farm record.

    Generic cultivation guides (e.g., paddy_cultivation_guide.pdf) describe recommended schedules
    ("apply basal fertiliser at sowing", "first top dressing two weeks after sowing") and MUST NOT
    be treated as proof of what was actually applied on the farmer's field.
    """
    if not knowledge:
        return False, False
    summary = (knowledge.get("summary") or "").lower()
    data = knowledge.get("data") or {}
    citations = [str(c).lower() for c in (data.get("citations") or [])]
    has_record_citation = any("record" in c for c in citations)
    field_id = (requirements.get("field_id") or "").lower()
    mentions_this_field = bool(field_id) and field_id in summary

    if not (has_record_citation and mentions_this_field):
        return False, False

    has_stage = any(tok in summary for tok in ("sowed", "sown", "germination", "transplanted", "planted"))
    has_fert = any(
        tok in summary
        for tok in ("basal fertiliser applied", "applied basal", "top dressing applied", "applied urea", "urea applied")
    )
    return has_stage, has_fert


def _is_explicit_replant_claim(text: str) -> bool:
    """True only when the farmer explicitly stated replanting happened (not a tentative age conflict)."""
    lowered = text.lower()
    if any(marker in lowered for marker in ("conflict", "whether", "ask ", "may ", "not confirmed", "unclear")):
        return False
    return bool(re.search(r"\b(?:replanted|re-sowed|resowed|i replanted|we replanted|was replanted)\b", text, re.IGNORECASE))


_SOWING_SENTENCE_RE = re.compile(r"\b(?:sow\w*|plant\w*|seed\w*|replant\w*)\b", re.IGNORECASE)


def _historical_sowing_dates(knowledge_summary: str) -> list[str]:
    """Extracts dates from sentences/clauses in knowledge_summary that actually refer to sowing/planting."""
    dates: list[str] = []
    for clause in re.split(r"[.;\n]+", knowledge_summary):
        if _SOWING_SENTENCE_RE.search(clause):
            dates.extend(d.lower() for d in _DATE_IN_TEXT.findall(clause))
    return list(dict.fromkeys(dates))


def detect_evidence_conflict(requirements: Requirements | None, findings: dict[str, Finding]) -> str | None:
    """Detects conflicts between farmer-reported planting/replanting updates and historical farm records."""
    if not requirements:
        return None
    replant = requirements.get("replanting_info") or ""
    farmer_date = requirements.get("planting_date") or ""
    knowledge_summary = (findings.get("knowledge") or {}).get("summary") or ""
    all_historical_dates = [d.lower() for d in _DATE_IN_TEXT.findall(knowledge_summary)]
    sowing_dates = _historical_sowing_dates(knowledge_summary)

    if replant and (_REPLANT_KEYWORDS.search(replant) or replant.strip()):
        if all_historical_dates or "record" in knowledge_summary.lower():
            if _is_explicit_replant_claim(replant):
                return (
                    f"Farmer reported replanting ({replant}), which may conflict with the historical farm record. "
                    "Please confirm the current planting/replanting date before relying on the old record."
                )
            return (
                "The reported crop age conflicts with the historical sowing date. "
                "Please confirm whether the field was replanted or whether the recorded planting date is incorrect."
            )
    if farmer_date and sowing_dates:
        farmer_dates = [d.lower() for d in _DATE_IN_TEXT.findall(farmer_date)]
        if farmer_dates and not any(fd in sowing_dates for fd in farmer_dates):
            return (
                f"Farmer reported planting date '{farmer_date}', which differs from the historical sowing date(s) "
                f"({', '.join(sowing_dates)}). Please confirm which date reflects the current crop."
            )
    return None


def missing_decision_fields(
    requirements: Requirements | None,
    decision: str,
    findings: dict[str, Finding],
) -> list[str]:
    """Determines which essential decision-specific questions are missing before giving treatment advice."""
    if not requirements:
        return ["which field this question is about"]

    combined = f"{requirements.get('problem', '')} {decision}"
    missing: list[str] = []
    record_has_stage, record_has_fert = _has_matching_farm_record(requirements, findings.get("knowledge"))

    is_fert = bool(_FERTILISER_KEYWORDS.search(combined))
    is_spray = bool(_SPRAY_KEYWORDS.search(combined))
    is_yellow = bool(_YELLOWING_KEYWORDS.search(combined))

    if (is_fert or is_spray) and not requirements.get("crop_stage") and not requirements.get("planting_date"):
        if not record_has_stage:
            missing.append("the crop stage or sowing/planting date")

    if is_fert and not requirements.get("fertilizer_history") and not record_has_fert:
        missing.append("what fertiliser has already been applied this season (and when)")

    if is_spray and not requirements.get("intended_treatment"):
        if not re.search(r"\b(?:fungicide|pesticide|insecticide|herbicide)\b", combined, re.IGNORECASE):
            missing.append("what you plan to spray for (weeds, insects, or disease) and the intended product")

    if is_yellow and not re.search(r"\b(?:patch\w*|whole field|older|younger|drainage|waterlog\w*)\b", combined, re.IGNORECASE):
        missing.append(
            "whether the yellowing covers the whole field or patches, which leaves are affected, and if water is standing"
        )

    return missing


def build_clarification_message(
    missing: list[str],
    conflict: str | None,
    findings: dict[str, Finding],
) -> str:
    """Builds a concise clarification response while preserving weather and satellite evidence warnings."""
    parts: list[str] = []

    if "weather" in findings:
        weather_data = (findings.get("weather") or {}).get("data") or {}
        if not weather_data:
            parts.append("Weather status: weather data is unavailable for this field right now.")
        elif weather_data.get("heavy_rain_expected"):
            rain_fc = weather_data.get("rainfall_forecast_next_48_hours_mm")
            rain_note = f" ({rain_fc} mm forecast in the next 48 hours)" if rain_fc is not None else ""
            parts.append(
                f"Safety warning: hold off on applying fertiliser or spray until heavy rain passes{rain_note} (weather)."
            )

    if "farm_context" in findings:
        fc_data = (findings.get("farm_context") or {}).get("data") or {}
        if not fc_data:
            parts.append(
                "Satellite status: satellite data is unavailable for this field, so greenness/NDVI trends "
                "cannot be assessed. Please inspect the field in person before acting."
            )
        elif fc_data.get("data_quality") == "poor" or fc_data.get("periods_comparable") is False:
            obs = fc_data.get("valid_observations")
            cloud = fc_data.get("average_cloud_coverage_percentage")
            details = []
            if obs is not None:
                details.append(f"{obs} valid observation(s)")
            if cloud is not None:
                details.append(f"{cloud}% average cloud cover")
            detail_str = f" ({', '.join(details)})" if details else ""
            parts.append(
                f"Satellite quality warning: satellite data is poor and unreliable{detail_str}; "
                "the NDVI trend is uncertain, so a physical field check is needed before acting (satellite)."
            )

    if conflict:
        parts.append(f"Record conflict: {conflict}")

    if missing:
        questions = "\n".join(f"- {item}" for item in missing)
        parts.append(
            "Before I give a specific recommendation, please confirm:\n"
            f"{questions}\n"
            "Once you share this, I will continue with your pending decision."
        )
    return "\n\n".join(parts)


@tool(parse_docstring=True)
def save_requirements(
    field_id: str,
    crop: str,
    problem: str,
    timeframe: str,
    runtime: ToolRuntime[FarmerContext, AgriVibeState],
    crop_stage: str | None = None,
    planting_date: str | None = None,
    replanting_info: str | None = None,
    fertilizer_history: str | None = None,
    intended_treatment: str | None = None,
    pending_decision: str | None = None,
    clear_pending: bool = False,
) -> Command:
    """Save or update what the farmer needs. Call it once you know the field and whenever new details arrive.

    Args:
        field_id: The field's ID, exactly as FieldSat gives it, for example SL-PADDY-MINNERIYA.
        crop: The crop on the field, for example paddy.
        problem: The farmer's question or problem, in a few words.
        timeframe: The period it is about, for example "this week". Use "now" if the farmer gave none.
        crop_stage: Optional crop stage or age, for example "tillering" or "3 weeks after sowing".
        planting_date: Optional planting or sowing date reported by the farmer.
        replanting_info: Optional replanting update that may supersede historical records.
        fertilizer_history: Optional recent fertiliser application history.
        intended_treatment: Optional treatment target or product (for example "fungicide for blast").
        pending_decision: Optional pending decision question to resume after clarification.
        clear_pending: Set True to clear any saved pending decision and record conflict.
    """
    prev = runtime.state.get("requirements") or {}
    field_changed = bool(prev.get("field_id")) and prev.get("field_id") != field_id

    requirements: dict = {
        "field_id": field_id,
        "crop": crop,
        "problem": problem,
        "timeframe": timeframe,
    }
    optional_updates = {
        "crop_stage": crop_stage,
        "planting_date": planting_date,
        "replanting_info": replanting_info,
        "fertilizer_history": fertilizer_history,
        "intended_treatment": intended_treatment,
        "pending_decision": pending_decision,
    }
    for key, new_val in optional_updates.items():
        if new_val is not None:
            requirements[key] = new_val
        elif not field_changed and prev.get(key):
            requirements[key] = prev[key]

    if clear_pending:
        requirements.pop("pending_decision", None)
        requirements.pop("record_conflict", None)
    elif field_changed and pending_decision is None:
        requirements.pop("pending_decision", None)
        requirements.pop("record_conflict", None)

    # Long-term memory: the farmer's field is still known in their next conversation.
    if runtime.store is not None:
        runtime.store.put(("farmers", runtime.context.user_id), "farm", {"field_id": field_id, "crop": crop})
    return Command(update={
        "requirements": requirements,
        "messages": [ToolMessage(f"Saved: {requirements}", tool_call_id=runtime.tool_call_id)],
    })


def make_specialist_tools(
    weather_agent,
    farm_context_agent,
    knowledge_agent,
    advisory_agent,
    *,
    clarification_gate: bool = False,
) -> list[BaseTool]:
    """Wraps each specialist agent as a tool for the orchestrator.

    Args:
        weather_agent: Built by build_weather_agent.
        farm_context_agent: Built by build_farm_context_agent.
        knowledge_agent: Built by build_fieldoracle_agent, without a checkpointer.
        advisory_agent: Built by build_advisory_agent.
        clarification_gate: When True (production default), enforces structured Ask First checks
            for missing decision-specific fields and conflicting historical records.

    Returns:
        ask_weather_agent, ask_farm_context_agent, ask_knowledge_agent and ask_advisory_agent.
    """

    async def ask_fieldsat_agent(agent, name: str, task: str, runtime: ToolRuntime[FarmerContext, AgriVibeState]):
        """Runs the Weather or Farm Context Agent on the saved field and saves its report as a finding."""
        requirements = runtime.state.get("requirements")
        if not requirements:
            finding = Finding(summary="No field is saved yet. Call save_requirements first.", data={})
            return save_finding(name, finding, runtime)
        try:
            result = await agent.ainvoke(
                {"messages": [{"role": "user", "content": brief(task, requirements)}]},
                context=FieldContext(field_id=requirements["field_id"]),
            )
            report = result["structured_response"]  # a FieldReport
            finding = Finding(summary=report.summary, data=report.data or {})
        except Exception as error:
            logger.exception("%s failed", agent.name)
            finding = failed(error)
        return save_finding(name, finding, runtime)

    @tool(parse_docstring=True)
    async def ask_weather_agent(task: str, runtime: ToolRuntime[FarmerContext, AgriVibeState]) -> Command:
        """Ask the Weather Agent about the rain on the farmer's field: the last 7 days, the last 48 hours and the next 48 hours.

        Use it for the state of a field and for timing field work such as spraying or fertilising.

        Args:
            task: What you need, for example "Rain in the last week and the next 48 hours". The field
                comes from the saved requirements.
        """
        return await ask_fieldsat_agent(weather_agent, "weather", task, runtime)

    @tool(parse_docstring=True)
    async def ask_farm_context_agent(task: str, runtime: ToolRuntime[FarmerContext, AgriVibeState]) -> Command:
        """Ask the Farm Context Agent how healthy the farmer's field looks from the satellite: NDVI trend, uniformity and data quality.

        Use it for questions about the state of a field, such as stress or poor growth.

        Args:
            task: What you need, for example "NDVI trend over the last 14 days". The field comes from
                the saved requirements.
        """
        return await ask_fieldsat_agent(farm_context_agent, "farm_context", task, runtime)

    @tool(parse_docstring=True)
    async def ask_knowledge_agent(question: str, runtime: ToolRuntime[FarmerContext, AgriVibeState]) -> Command:
        """Ask the Agri Knowledge Agent (FieldOracle), which searches cultivation guides, government policies and farm records.

        Use it for rates, varieties, schedules, subsidies and what is recorded about a farm. Its answer
        cites passage ids in brackets.

        Args:
            question: A complete question that makes sense on its own, for example "When is the first
                top dressing due for Bg 300 sown on 2 October 2026?"
        """
        task = brief(question, runtime.state.get("requirements"))
        try:
            result = await knowledge_agent.ainvoke({"messages": [{"role": "user", "content": task}]})
            answer = result["structured_response"]  # a CitedAnswer
            text = " ".join(f"{s.sentence} [{', '.join(s.citations)}]" for s in answer.sentences)
            citations = list(dict.fromkeys(c for s in answer.sentences for c in s.citations))
            # Task 3: deterministically detect synthetic teaching/demo docs among cited passages.
            retrieved_docs = {
                doc.id: doc
                for msg in result.get("messages", [])
                if isinstance(msg, ToolMessage) and isinstance(msg.artifact, list)
                for doc in msg.artifact
                if hasattr(doc, "id") and hasattr(doc, "page_content")
            }
            used_synthetic = any(
                is_synthetic_document(retrieved_docs[cid]) for cid in citations if cid in retrieved_docs
            )
            if answer.found and text and used_synthetic and "synthetic" not in text.lower():
                text = f"{text} ({SYNTHETIC_DISCLAIMER})"
            used_farm_record_without_field = (
                runtime.state.get("requirements") is None
                and any(
                    retrieved_docs[cid].metadata.get("category") == "farm_record"
                    for cid in citations
                    if cid in retrieved_docs
                )
            )
            if used_farm_record_without_field and answer.found and text:
                text = (
                    f"{text} (Note: No field is selected yet; this farm record belongs to a "
                    "specific registered field. Please confirm which field you mean.)"
                )
            data: dict = {"found": answer.found, "citations": citations}
            if used_synthetic:
                data["synthetic_source"] = True
            if used_farm_record_without_field:
                data["field_unconfirmed"] = True
            finding = Finding(
                summary=text if answer.found and text else "The knowledge base does not cover this.",
                data=data,
            )
        except Exception as error:
            logger.exception("%s failed", knowledge_agent.name)
            finding = failed(error)
        return save_finding("knowledge", finding, runtime)

    # return_direct: the Advisory Agent's answer (or clarification) goes straight to the farmer.
    @tool(parse_docstring=True, return_direct=True)
    async def ask_advisory_agent(decision: str, runtime: ToolRuntime[FarmerContext, AgriVibeState]) -> Command:
        """Ask the Advisory Agent for the final recommendation on a decision, such as whether to spray or fertilise this week.

        Call it last and on its own, after the specialists the decision needs. It reads their findings
        from central memory, and its answer goes straight to the farmer.

        Args:
            decision: The decision in one sentence, for example "Should the farmer spray fungicide this week?"
        """
        requirements = runtime.state.get("requirements")
        findings = runtime.state.get("findings") or {}
        updated_req = dict(requirements) if requirements else None

        # Case 05 (Ask First): check conflicts always; check missing decision fields when clarification_gate is on.
        conflict = detect_evidence_conflict(requirements, findings)
        missing = missing_decision_fields(requirements, decision, findings) if clarification_gate else []
        if conflict or missing:
            message = build_clarification_message(missing, conflict, findings)
            if updated_req is not None:
                updated_req["pending_decision"] = updated_req.get("pending_decision") or decision
                if conflict:
                    updated_req["record_conflict"] = conflict
                return Command(update={
                    "requirements": updated_req,
                    "messages": [ToolMessage(message, tool_call_id=runtime.tool_call_id)],
                })
            return Command(update={
                "messages": [ToolMessage(message, tool_call_id=runtime.tool_call_id)],
            })

        evidence = "\n\n".join(f"{name}:\n{as_text(finding)}" for name, finding in findings.items())
        task = brief(
            f"Decision to make: {decision}\n\nEvidence:\n{evidence or 'None. No specialist was asked.'}",
            requirements,
        )
        try:
            result = await advisory_agent.ainvoke({"messages": [{"role": "user", "content": task}]})
            answer = result["messages"][-1].text
        except Exception as error:
            logger.exception("%s failed", advisory_agent.name)
            answer = failed(error)["summary"]

        update: dict = {"messages": [ToolMessage(answer, tool_call_id=runtime.tool_call_id)]}
        if updated_req is not None and (updated_req.get("pending_decision") or updated_req.get("record_conflict")):
            updated_req.pop("pending_decision", None)
            updated_req.pop("record_conflict", None)
            update["requirements"] = updated_req
        return Command(update=update)

    return [ask_weather_agent, ask_farm_context_agent, ask_knowledge_agent, ask_advisory_agent]
