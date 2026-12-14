"""MCP server: tool list, schemas, and that questions reach the agent unchanged.

A real MCP client talks to the server in memory; only the agent (LLM calls) is mocked.
"""

import sys
import types

import pytest
from mcp import Client

from ai_data_analysis_agent import mcp_server

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_agent(monkeypatch):
    """Replaces agents.agent (which builds LLM clients on import) with a recorder."""
    calls = []

    def run_agent(user_input, session_id, data_source):
        calls.append((user_input, session_id, data_source))
        return f"answer for {data_source}"

    module = types.ModuleType("ai_data_analysis_agent.agents.agent")
    module.run_agent = run_agent
    monkeypatch.setitem(sys.modules, "ai_data_analysis_agent.agents.agent", module)
    return calls


def text(result) -> str:
    return result.content[0].text


async def test_offers_only_read_only_agent_tools():
    async with Client(mcp_server.mcp) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert set(tools) == {"list_data_sources", "get_schema", "ask_question"}
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False

    schema = tools["ask_question"].input_schema
    assert schema["required"] == ["question", "data_source"]
    assert schema["properties"]["data_source"]["enum"] == ["music_database", "sales_excel"]


async def test_list_data_sources():
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("list_data_sources")

    assert set(result.structured_content) == {"music_database", "sales_excel"}


@pytest.mark.parametrize(
    ("data_source", "expected"),
    [("music_database", "Customer"), ("sales_excel", "PaymentMethod")],
)
async def test_get_schema_reads_the_real_data(data_source, expected):
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("get_schema", {"data_source": data_source})

    assert not result.is_error
    assert expected in text(result)


async def test_ask_question_runs_the_agent_with_a_fresh_session(fake_agent):
    async with Client(mcp_server.mcp) as client:
        first = await client.call_tool(
            "ask_question", {"question": " How many customers? ", "data_source": "music_database"}
        )
        await client.call_tool(
            "ask_question", {"question": "Total revenue?", "data_source": "sales_excel"}
        )

    assert text(first) == "answer for [Example] Music Database"
    (q1, session1, source1), (q2, session2, source2) = fake_agent
    assert (q1, source1) == ("How many customers?", "[Example] Music Database")
    assert (q2, source2) == ("Total revenue?", "[Example] Sales Excel")
    assert session1 != session2


async def test_rejects_unknown_data_source_and_empty_question(fake_agent):
    async with Client(mcp_server.mcp) as client:
        unknown = await client.call_tool(
            "ask_question", {"question": "Hi", "data_source": "Upload Excel"}
        )
        empty = await client.call_tool(
            "ask_question", {"question": "  ", "data_source": "music_database"}
        )

    assert unknown.is_error and empty.is_error
    assert fake_agent == []
