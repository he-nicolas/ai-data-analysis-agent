# ADR 0008: Local MCP server that exposes only the full agent

- Status: accepted
- Date: 2026-12-14

## Context

AI assistants such as Claude Desktop, Claude Code and IDE assistants can call external
tools through the Model Context Protocol (MCP). Making the agent available as an MCP
server lets these assistants answer questions about the data sources without the web
app.

Two choices shape the server:

- **Where it runs.** Locally over stdio, started by the MCP client, or remotely over HTTP
  as part of the Azure deployment.
- **What it exposes.** Only the full agent (question in, answer out), or also direct
  access such as running SQL or pandas code that the calling assistant writes itself.

## Decision

- **Local stdio server** (`aida-mcp`, `src/ai_data_analysis_agent/mcp_server.py`), built
  with the official MCP Python SDK. It runs the same agent code in-process and calls
  Azure OpenAI with the developer's `az login`, like a local run of the backend.
- **Only the full agent is exposed**, with three read-only tools:
  - `list_data_sources`: the example database and the example Excel sheet;
  - `get_schema`: tables or columns of a source, as the agent sees them;
  - `ask_question`: runs the answerability check and the SQL or Excel agent.
- **Each question starts a fresh conversation.** The calling assistant keeps the
  conversation and is asked, in the server instructions, to send self-contained questions.
- The SDK is a separate dependency group (`mcp`), so the backend image doesn't include it.

## Consequences

- Every MCP question passes the same guard, validation and sandbox as a question in the web
  app. The calling assistant cannot run its own SQL or code, so it can't bypass the
  answerability check or reach other tables or files.
- Nothing changes in Azure: no new public endpoint, and the backend stays internal-only.
- Only the example data sources are available. Uploaded files belong to a web session and
  are not reachable from MCP.
- Follow-up questions such as "and in 2012?" work only if the calling assistant rewrites
  them into a full question.
- A remote MCP endpoint would let assistants use the deployed agent without a local
  checkout. It would need a public endpoint with Entra ID sign-in for MCP clients (OAuth),
  so it is left for later.
