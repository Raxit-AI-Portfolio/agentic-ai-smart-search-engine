from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph

from agentic_core.nodes.contextualize_node import contextualize_node
from agentic_core.nodes.guardrail_node import guardrail_node
from agentic_core.nodes.intent_node import intent_node
from agentic_core.nodes.orchestrator_node import orchestrator_node
from agentic_core.nodes.planning_node import planning_node
from agentic_core.nodes.synthesis_node import synthesis_node
from agentic_core.routes.guardrail_routing import route_after_guardrail
from agentic_core.state.models.plan_models import Branch, CatalogEntry, StepResult
from agentic_core.state.state import RunContext, State

builder = StateGraph(State, context_schema=RunContext)

builder.add_node("contextualize_node", contextualize_node)
builder.add_node("guardrail_node", guardrail_node)
builder.add_node("intent_node", intent_node)
builder.add_node("planning_node", planning_node)
builder.add_node("orchestrator_node", orchestrator_node)
builder.add_node("synthesis_node", synthesis_node)

# The rewrite runs before the guardrail, so that the guardrail judges the only text the later nodes use.
builder.add_edge(START, "contextualize_node")
builder.add_edge("contextualize_node", "guardrail_node")
builder.add_conditional_edges("guardrail_node", route_after_guardrail, ["intent_node", END])
builder.add_edge("intent_node", "planning_node")
builder.add_edge("planning_node", "orchestrator_node")
builder.add_edge("orchestrator_node", "synthesis_node")
builder.add_edge("synthesis_node", END)

# Every node here is async (the underlying services use asyncpg/httpx/redis.asyncio),
# so the compiled graphs must be run via ainvoke/astream, not invoke/stream.

# For the CLI, the evals and the tests: needs no thread_id and remembers nothing.
graph = builder.compile()

# For the chat UI: remembers each conversation under its thread_id. Without the list of types, LangGraph logs a warning
# for each of them when it loads a checkpoint.
serializer = JsonPlusSerializer(allowed_msgpack_modules=[Branch, CatalogEntry, StepResult])
chat_graph = builder.compile(checkpointer=InMemorySaver(serde=serializer))
