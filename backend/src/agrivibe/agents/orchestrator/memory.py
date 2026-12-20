"""Central memory: what the orchestrator and the specialists share, and for how long.

- Context (`FarmerContext`): who is asking. The app passes it with every run. Agents read it
  and never change it.
- State (`AgriVibeState`): one conversation, saved per thread_id by the checkpointer.
  `messages` belong to the orchestrator alone. `requirements` and `findings` are the shared
  workflow state: specialist tools read the requirements and write their findings.
- Store: what outlives a conversation. Each farmer's field, under ("farmers", user_id).
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated, Any, NotRequired, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware, ModelRequest, dynamic_prompt
from langchain_core.messages import AIMessage, HumanMessage

try:
    COLOMBO_TZ = ZoneInfo("Asia/Colombo")
except ZoneInfoNotFoundError:
    # Fallback keeps Windows environments without tzdata working reliably (Sri Lanka is fixed UTC+05:30).
    COLOMBO_TZ = timezone(timedelta(hours=5, minutes=30))

_DECISION_QUESTION_RE = re.compile(
    r"\b(?:should i|can i|could i|is it (?:safe|ok|okay|good) to|would you recommend|"
    r"do i need to|when should i|what should i do)\b",
    re.IGNORECASE,
)
_CANCELLATION_RE = re.compile(
    r"^\s*(?:cancel|never\s*mind|forget\s+it|drop\s+it|no\s+thanks|stop)\b",
    re.IGNORECASE,
)
_CLARIFICATION_HINT_RE = re.compile(
    r"\b(?:crop stage|crop age|how old|planting date|sowing date|replant|"
    r"fertili[sz]er history|already (?:been )?applied|last applied|which field|"
    r"what (?:are you|do you plan) (?:planning )?to spray|confirm|"
    r"whole field|patches|yellowing|older or younger|standing water|"
    r"please (?:tell me|share|provide|let me know)|to advise|to reassess|before i (?:can )?(?:recommend|advise))\b",
    re.IGNORECASE,
)


def today_colombo(fixed_date: str | None = None) -> date:
    """Returns today's date in Asia/Colombo, or the configured fixed YYYY-MM-DD date for deterministic tests."""
    if fixed_date:
        return date.fromisoformat(fixed_date)
    return datetime.now(UTC).astimezone(COLOMBO_TZ).date()


def is_decision_question(text: str) -> bool:
    """Returns True when a user message asks for an action recommendation."""
    return bool(_DECISION_QUESTION_RE.search(text or ""))


def is_cancellation(text: str) -> bool:
    """Returns True when a user message explicitly cancels a pending decision."""
    return bool(_CANCELLATION_RE.search(text or ""))


def looks_like_clarification(text: str) -> bool:
    """Returns True when an assistant message asks a clarifying question or requests missing details."""
    if not text:
        return False
    return bool(_CLARIFICATION_HINT_RE.search(text)) and ("?" in text or "please " in text.lower() or "to advise" in text.lower() or "to reassess" in text.lower())


@dataclass
class FarmerContext:
    """Who is asking. Passed with every run."""

    user_id: str


class Requirements(TypedDict):
    """What the orchestrator gathered from the farmer before calling specialists or advisory."""

    field_id: str
    crop: str
    problem: str
    timeframe: str
    # Case 05 (Ask First): optional decision-specific context retained across clarification turns.
    crop_stage: NotRequired[str | None]
    planting_date: NotRequired[str | None]
    replanting_info: NotRequired[str | None]
    fertilizer_history: NotRequired[str | None]
    intended_treatment: NotRequired[str | None]
    record_conflict: NotRequired[str | None]
    pending_decision: NotRequired[str | None]


# Fields that belong to a specific field/crop cycle and MUST be reset when the farmer switches fields.
FIELD_SCOPED_FIELDS = (
    "crop_stage",
    "planting_date",
    "replanting_info",
    "fertilizer_history",
    "record_conflict",
)


class Finding(TypedDict):
    """One specialist's report: a summary to read, and the data it is based on."""

    summary: str
    data: dict[str, Any]  # FieldSat's reply, or FieldOracle's found and citations; empty if it failed


def merge_findings(current: dict[str, Finding], update: dict[str, Finding]) -> dict[str, Finding]:
    """Combines the findings that specialists write.

    Specialists called in parallel finish in the same step, each under its own key, so
    their updates are merged instead of one replacing the other. An empty update clears
    the findings: the service sends one with every new message, so the evidence gathered
    for one question never leaks into the next.
    """
    if not update:
        return {}
    return current | update


class AgriVibeState(AgentState):
    """The orchestrator's state: its messages, plus the shared workflow state."""

    requirements: NotRequired[Requirements]
    findings: Annotated[dict[str, Finding], merge_findings]


def format_active_requirements(requirements: Requirements | None) -> str:
    """Formats the current thread's saved requirements and pending decision for the orchestrator prompt."""
    if not requirements:
        return ""
    lines = ["Active conversation requirements:"]
    for label, key in (
        ("Field", "field_id"),
        ("Crop", "crop"),
        ("Problem", "problem"),
        ("Timeframe", "timeframe"),
        ("Crop stage", "crop_stage"),
        ("Planting date", "planting_date"),
        ("Replanting info", "replanting_info"),
        ("Fertiliser history", "fertilizer_history"),
        ("Intended treatment", "intended_treatment"),
        ("Record conflict", "record_conflict"),
    ):
        val = requirements.get(key)
        if val:
            lines.append(f"- {label}: {val}")
    pending = requirements.get("pending_decision")
    if pending:
        lines.append(f"- PENDING DECISION: {pending}")
        lines.append(
            "IMPORTANT: A pending decision is waiting for clarification. When the farmer supplies "
            "the missing details, call save_requirements to merge them, gather any needed weather, "
            "satellite, and knowledge evidence for this turn, and call ask_advisory_agent to resume "
            "the pending decision. Do NOT ask 'What would you like advice about?'."
        )
    return "\n".join(lines)


def make_dynamic_prompt(fixed_date: str | None = None):
    """Builds the dynamic system-prompt middleware injecting saved farm memory, date, and pending state."""

    @dynamic_prompt
    def remember_the_farm(request: ModelRequest[FarmerContext]) -> str:
        """Adds the current Asia/Colombo date, saved field memory, and active thread requirements."""
        prompt = request.system_prompt or ""
        current = today_colombo(fixed_date).isoformat()
        prompt += (
            f"\n\nCurrent date (Asia/Colombo): {current}. "
            "Resolve relative dates such as 'today', 'tomorrow', or 'this week' against this date. "
            "Never assume a date inside historical farm records is today."
        )
        store = request.runtime.store
        saved = store.get(("farmers", request.runtime.context.user_id), "farm") if store else None
        if saved is not None:
            farm = saved.value
            prompt += (
                f"\nThis farmer's saved field is {farm['field_id']} ({farm['crop']}). "
                "If this is a new conversation and they have not named or confirmed a field yet, "
                f"explicitly ask whether they mean {farm['field_id']} before giving field-specific "
                "advice or calling field-specific tools."
            )
        state = request.state if isinstance(request.state, dict) else {}
        active = format_active_requirements(state.get("requirements"))
        if active:
            prompt += f"\n\n{active}"
        return prompt

    return remember_the_farm


class PendingDecisionMiddleware(AgentMiddleware[AgriVibeState, FarmerContext]):
    """Persists or clears `pending_decision` when the orchestrator responds directly (not via advisory)."""

    def after_agent(self, state: AgriVibeState, runtime) -> dict[str, Any] | None:
        messages = state.get("messages") or []
        human_msgs = [m for m in messages if isinstance(m, HumanMessage)]
        if not human_msgs or not messages:
            return None
        last_user = human_msgs[-1].text
        last_msg = messages[-1]
        if not isinstance(last_msg, AIMessage):
            return None
        last_text = last_msg.text

        req = dict(state.get("requirements") or {})

        # Explicit cancellation clears pending state immediately.
        if is_cancellation(last_user):
            if req.get("pending_decision") or req.get("record_conflict"):
                req.pop("pending_decision", None)
                req.pop("record_conflict", None)
                return {"requirements": req}
            return None

        # If the user asked a clearly unrelated knowledge-only question (no decision wording)
        # and the assistant gave a direct non-clarification answer, do not leave a stale pending decision.
        if req.get("pending_decision") and not is_decision_question(last_user) and not looks_like_clarification(last_text):
            last_turn = messages[max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage)):]
            tools_in_turn = [
                call["name"] for m in last_turn if isinstance(m, AIMessage) for call in getattr(m, "tool_calls", [])
            ]
            if tools_in_turn == ["ask_knowledge_agent"]:
                req.pop("pending_decision", None)
                req.pop("record_conflict", None)
                return {"requirements": req}

        # If the orchestrator directly asked for missing details, persist pending_decision so Turn 2 resumes.
        if req and looks_like_clarification(last_text):
            if not req.get("pending_decision"):
                if is_decision_question(last_user):
                    req["pending_decision"] = last_user.strip()
                    return {"requirements": req}
                if req.get("problem"):
                    req["pending_decision"] = req["problem"]
                    return {"requirements": req}
        return None


# Default dynamic prompt using live Asia/Colombo time.
remember_the_farm = make_dynamic_prompt()
