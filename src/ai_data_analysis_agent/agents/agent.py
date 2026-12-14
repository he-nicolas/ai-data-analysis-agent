from dataclasses import dataclass

from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langsmith import traceable
from opentelemetry import trace

from ai_data_analysis_agent.core.answerability_checker import get_schema_context, is_answerable
from ai_data_analysis_agent.core.llm import get_llm
from ai_data_analysis_agent.core.logging import get_logger
from ai_data_analysis_agent.core.prompts import EXCEL_SYSTEM_PROMPT, SQL_SYSTEM_PROMPT
from ai_data_analysis_agent.tools.excel_tools import run_excel_pipeline
from ai_data_analysis_agent.tools.sql_tools import run_sql_pipeline

logger = get_logger(__name__)

REFUSAL_MESSAGE = "I can only help with questions related to the connected data sources."
STEP_LIMIT_MESSAGE = (
    "I couldn't finish this analysis within my step limit. "
    "Please try a more specific or simpler question."
)
# Max graph steps per question (each model call and each tool call is one step).
RECURSION_LIMIT = 25


@dataclass
class AgentContext:
    """Per-request context: the data source schema, built once per question."""

    schema: str


def _system_prompt_with_schema(base_prompt: str):
    """System prompt = static instructions + the current schema. The schema is not
    stored in the conversation history, so it never accumulates across turns and
    always reflects the current file (e.g. after a new upload)."""

    @dynamic_prompt
    def prompt(request: ModelRequest) -> str:
        return f"{base_prompt}\nSCHEMA OF THE CONNECTED DATA SOURCE:\n{request.runtime.context.schema}"

    return prompt


llm = get_llm()

# The schema is in the prompt, so the agents only need the execution tool: fewer steps,
# fewer tokens and lower latency than looking up tables/sheets one tool call at a time.
sql_agent = create_agent(
    model=llm,
    tools=[run_sql_pipeline],
    middleware=[_system_prompt_with_schema(SQL_SYSTEM_PROMPT)],
    context_schema=AgentContext,
    checkpointer=InMemorySaver(),
)

excel_agent = create_agent(
    model=llm,
    tools=[run_excel_pipeline],
    middleware=[_system_prompt_with_schema(EXCEL_SYSTEM_PROMPT)],
    context_schema=AgentContext,
    checkpointer=InMemorySaver(),
)


@traceable(name="agent_run")
def run_agent(user_input: str, session_id: str, data_source: str):
    if data_source == "[Example] Sales Excel":
        agent = excel_agent
        source_type = "excel"
    elif data_source == "[Example] Music Database":
        agent = sql_agent
        source_type = "sql"
    elif data_source == "Upload Excel":
        agent = excel_agent
        source_type = "excel"
    else:
        return "Invalid data source."

    session_id = session_id or "default-session"

    # Searchable dimensions on the request in Application Insights (no-op without telemetry).
    span = trace.get_current_span()
    span.set_attribute("app.data_source", data_source)
    span.set_attribute("app.source_type", source_type)
    span.set_attribute("app.session_id", session_id)

    config = {
        "configurable": {
            "thread_id": session_id,
            "session_id": session_id,
            "data_source": data_source,
        },
        "recursion_limit": RECURSION_LIMIT,
    }

    # Built once and shared by the answerability check and the agent's prompt.
    schema = get_schema_context(source_type, config)

    answerable = is_answerable(user_input, source_type, config, schema=schema)
    span.set_attribute("app.answerable", answerable)
    if not answerable:
        return REFUSAL_MESSAGE

    try:
        result = agent.invoke(
            {"messages": [("user", user_input)]},
            config=config,
            context=AgentContext(schema=schema),
        )
    except GraphRecursionError:
        logger.warning(f"Step limit ({RECURSION_LIMIT}) reached (data_source={data_source})")
        span.set_attribute("app.step_limit_reached", True)
        return STEP_LIMIT_MESSAGE

    return result["messages"][-1].content
