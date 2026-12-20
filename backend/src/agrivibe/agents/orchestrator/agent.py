from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer

from agrivibe.agents.orchestrator.memory import (
    AgriVibeState,
    FarmerContext,
    PendingDecisionMiddleware,
    make_dynamic_prompt,
)
from agrivibe.agents.orchestrator.prompts import SYSTEM_PROMPT
from agrivibe.agents.orchestrator.tools import make_specialist_tools, save_requirements
from agrivibe.core.mcp import FieldSat, pick_tools


def build_orchestrator(
    model: BaseChatModel,
    fieldsat: FieldSat,
    weather_agent,
    farm_context_agent,
    knowledge_agent,
    advisory_agent,
    checkpointer: Checkpointer = None,
    store: BaseStore | None = None,
    guardrails=(),
    *,
    clarification_gate: bool = False,
    fixed_date: str | None = None,
):
    """Builds the orchestrator: the one agent the farmer talks to.

    Args:
        model: The chat model that decides which specialists to call and writes the reply.
        fieldsat: The FieldSat server's tools and instructions.
        weather_agent: Built by build_weather_agent.
        farm_context_agent: Built by build_farm_context_agent.
        knowledge_agent: Built by build_fieldoracle_agent, without a checkpointer.
        advisory_agent: Built by build_advisory_agent.
        checkpointer: Saves each thread's state (messages, requirements, findings).
        store: Long-term memory shared by every thread. Holds each farmer's saved field.
        guardrails: Middleware that runs before the rest (moderation, injection, PII, call limits).
        clarification_gate: Enables Case 05 structured Ask First checks before advisory_agent runs.
        fixed_date: Optional YYYY-MM-DD override for Asia/Colombo date injection (tests).

    Returns:
        A compiled agent graph. Run it with `ainvoke`, a `thread_id` and a `FarmerContext`.
    """
    tools = [
        *pick_tools(fieldsat.tools, "list_fields"),
        save_requirements,
        *make_specialist_tools(
            weather_agent,
            farm_context_agent,
            knowledge_agent,
            advisory_agent,
            clarification_gate=clarification_gate,
        ),
    ]
    return create_agent(
        model,
        tools=tools,
        system_prompt=fieldsat.prompt(SYSTEM_PROMPT),
        middleware=[*guardrails, make_dynamic_prompt(fixed_date), PendingDecisionMiddleware()],
        state_schema=AgriVibeState,
        context_schema=FarmerContext,
        checkpointer=checkpointer,
        store=store,
        name="orchestrator",
    )
