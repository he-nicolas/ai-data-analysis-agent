"""MCP server: lets MCP clients (Claude Desktop, Claude Code, IDEs) ask the data analysis
agent questions about the example data sources.

Runs locally over stdio, started by the MCP client. Every question goes through the same
path as the web app: answerability check first, then the SQL or Excel agent with its
validated, read-only execution. The client gets answers, never direct database or
code execution access.

    uv run --directory <project-dir> aida-mcp

Logs go to stderr (and logs/app.log): on stdio, stdout carries the MCP protocol.
"""

import uuid
from typing import Literal

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from ai_data_analysis_agent.core.answerability_checker import get_schema_context
from ai_data_analysis_agent.core.logging import get_logger

logger = get_logger(__name__)

DataSource = Literal["music_database", "sales_excel"]

# MCP name -> (name used by the agent, source type, description for the client).
DATA_SOURCES: dict[str, tuple[str, str, str]] = {
    "music_database": (
        "[Example] Music Database",
        "sql",
        "SQLite database of a digital music store: customers, employees, invoices, "
        "tracks, albums, artists, genres, media types and playlists.",
    ),
    "sales_excel": (
        "[Example] Sales Excel",
        "excel",
        "Excel sheet of 1,500 product sales orders from January 2023 to June 2025: "
        "products, regions, stores, customer types, salespeople, quantities, prices, "
        "discounts, payment methods, promotions, shipping and returns.",
    ),
}

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

mcp = MCPServer(
    name="ai-data-analysis-agent",
    instructions=(
        "Answers questions about a fixed set of data sources with a data analysis agent. "
        "Call list_data_sources first, optionally get_schema to see what a source "
        "contains, then ask_question. Each question is answered independently, so "
        "include all context in it (no follow-up references like 'and in 2012?'). "
        "Questions the data cannot answer are refused."
    ),
)


def _config(data_source: str) -> dict:
    agent_name = DATA_SOURCES[data_source][0]
    return {"configurable": {"data_source": agent_name, "session_id": str(uuid.uuid4())}}


@mcp.tool(annotations=READ_ONLY)
def list_data_sources() -> dict[str, str]:
    """List the data sources that questions can be asked about, with a short description."""
    return {name: description for name, (_, _, description) in DATA_SOURCES.items()}


@mcp.tool(annotations=READ_ONLY)
async def get_schema(data_source: DataSource) -> str:
    """Show the tables or columns of a data source, with types and example values."""
    _, source_type, _ = DATA_SOURCES[data_source]
    return await anyio.to_thread.run_sync(get_schema_context, source_type, _config(data_source))


@mcp.tool(annotations=READ_ONLY)
async def ask_question(question: str, data_source: DataSource) -> str:
    """Answer a natural-language question about a data source, e.g. "Which 3 artists
    have the most tracks?". The agent writes and runs a read-only SQL query or pandas
    analysis and returns the answer in plain text. Questions the data cannot answer
    (general knowledge, live data, changing the data) are refused.
    """
    question = question.strip()
    if not question:
        raise ValueError("question must not be empty")

    # Imported here: building the agents creates the LLM client, which needs the
    # provider settings. Listing tools and schemas works without them.
    from ai_data_analysis_agent.agents.agent import run_agent

    agent_name = DATA_SOURCES[data_source][0]
    session_id = str(uuid.uuid4())  # fresh conversation for every question
    logger.info(f"MCP question for {data_source}: {question[:100]}")
    return await anyio.to_thread.run_sync(run_agent, question, session_id, agent_name)


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
