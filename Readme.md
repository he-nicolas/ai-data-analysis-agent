# AI Data Analysis Agent

An LLM agent that answers natural-language questions about a SQL database or an Excel spreadsheet. Ask a question, and it generates and safely executes the SQL query or pandas code needed to answer it, or declines if the connected data can't answer the question.

## Overview

The project has two agents that share a common structure:

1. Read the schema of the connected data source (tables/columns for SQL, sheets/columns and their values for Excel).
2. Check whether the question can actually be answered from that schema (`answerability_checker.py`) before doing anything else.
3. Give the schema to the agent in its system prompt and let it generate a SQL query or pandas snippet.
4. Validate the generated code/query before executing it.
5. Execute it under constraints (read-only DB connection, sandboxed subprocess, timeouts, result size limits) and return a formatted answer.

A FastAPI backend exposes this over HTTP, and a Streamlit app provides a chat UI on top of it.

## Architecture

### Inside the app

```mermaid
flowchart TB
    User["Streamlit chat UI"] -->|HTTP| API["FastAPI backend"]

    API --> Guard{"answerability_checker<br/>(schema-aware guardrail)"}
    Guard -->|no| Refuse["Scope-refusal message"]
    Guard -->|yes| Agent["LangGraph agent<br/>(SQL or Excel)"]

    Agent --> SQLTools["SQL tools"]
    Agent --> ExcelTools["Excel tools"]

    SQLTools --> Validate1["Query validation<br/>(sql_validation.py)"]
    Validate1 --> ReadOnlyDB[("SQLite, opened<br/>read-only")]

    ExcelTools --> Validate2["Code validation<br/>(excel_validation.py)"]
    Validate2 --> Sandbox["Subprocess sandbox<br/>(CPU/memory/time limits)"]

    Agent -.trace.-> LangSmith[("LangSmith tracing")]
```

### Deployment on Azure

```mermaid
flowchart LR
    User["User (browser)"] -->|"HTTPS"| Login["Entra ID sign-in<br/>(assigned users only)"]

    subgraph Azure["Azure"]
        subgraph Env["Container Apps environment"]
            Frontend["Frontend<br/>Streamlit<br/>public ingress"]
            Backend["Backend<br/>FastAPI + agent<br/>internal ingress only"]
        end
        OpenAI["Azure OpenAI<br/>gpt-4.1-mini, EU Data Zone<br/>API keys disabled"]
        KV["Key Vault<br/>login client secret,<br/>LangSmith API key"]
        Insights["Application Insights<br/>+ Log Analytics"]
    end

    Login --> Frontend
    Frontend -->|"HTTPS"| Backend
    Backend -->|"managed identity"| OpenAI
    Backend -->|"managed identity"| Insights
    Frontend -.->|"secret reference"| KV
    Backend -.->|"secret reference"| KV
    Backend -.->|"traces"| LangSmith[("LangSmith<br/>EU")]

    GitHub["GitHub Actions"] -->|"push images"| GHCR[("GHCR")]
    GHCR -->|"pull images"| Env
    GitHub -->|"OIDC: update<br/>container apps"| Env
    GitHub -->|"OIDC: evaluation runs"| OpenAI
```

## Production on Azure

The whole environment, including the Entra ID app registration for the sign-in, is defined in Bicep (`infra/`) and deployed with `infra/deploy.sh`. New app versions are deployed by the CD workflow.

| Component | Setup |
|---|---|
| Frontend | Container App with public HTTPS ingress and Entra ID sign-in (Container Apps built-in authentication), 0.25 vCPU / 0.5 GiB |
| Backend | Container App with internal ingress only, reachable from the frontend but not from the internet, 1 vCPU / 2 GiB |
| Scaling | 0 to 1 replica per app; both scale to zero when idle |
| Models | Azure OpenAI (Microsoft Foundry), gpt-4.1-mini for the agent and the guard, Data Zone Standard deployments, so prompts are processed in the EU |
| Secrets | Key Vault in RBAC mode: the client secret of the sign-in and the optional LangSmith API key |
| Monitoring | Application Insights on a Log Analytics workspace (OpenTelemetry), LangSmith on its EU endpoint |
| Images | GHCR, `linux/amd64`, tagged with the commit SHA |
| Delivery | GitHub Actions with OIDC federation; no Azure credentials stored in GitHub |

### Security

- **Sign-in**: only users assigned to the "AI Data Analysis Agent" enterprise application in Entra ID can open the frontend. Everyone else is stopped by Entra ID before a request reaches the app.
- **Network**: only the frontend is public. Azure OpenAI and Key Vault keep their public endpoints but accept only Entra ID tokens of identities with a role on them. Private endpoints were considered and left out for now; see [ADR 0003](docs/adr/0003-azure-container-apps-deployment.md).
- **No keys**: API key access is disabled on Azure OpenAI and Application Insights. The apps use user-assigned managed identities, and GitHub Actions uses OIDC federation.
- **Least privilege**: each identity has only the roles it needs.

  | Identity | Allowed to |
  |---|---|
  | `aida-backend-id` | call Azure OpenAI, send telemetry, read the LangSmith secret (this one secret only) |
  | `aida-frontend-id` | read Key Vault secrets (the sign-in client secret) |
  | `aida-github-deployer-id` | update the container apps, only from the GitHub environment `production` |
  | `aida-github-evaluator-id` | call Azure OpenAI, only from the GitHub environment `evaluation` |

- **Data**: Application Insights records token counts and timings, but not prompt or completion content. LangSmith, when enabled, stores full traces in its EU region.
- **Containers**: images run as a non-root user; the safety measures below (read-only database, sandboxed pandas execution) apply in production as well.

### Design decisions

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-azure-openai-provider.md) | Azure OpenAI as LLM provider, keyless via Entra ID |
| [0002](docs/adr/0002-container-images.md) | Multi-stage, non-root container images built from `uv.lock` |
| [0003](docs/adr/0003-azure-container-apps-deployment.md) | Azure Container Apps, internal backend, identity-based access instead of private networking |
| [0004](docs/adr/0004-frontend-entra-id-login.md) | Entra ID sign-in on the frontend with Container Apps built-in authentication |
| [0005](docs/adr/0005-cd-with-github-oidc.md) | CD with GitHub Actions and OIDC federation |
| [0006](docs/adr/0006-opentelemetry-application-insights.md) | OpenTelemetry to Application Insights, alongside LangSmith |
| [0007](docs/adr/0007-guard-model.md) | gpt-4.1-mini as the answerability guard |
| [0008](docs/adr/0008-mcp-server.md) | Local MCP server that exposes only the full agent |

## Project structure

```
.github/workflows/
  ci.yml                     # Lint + unit tests, on every push/PR
  cd.yml                     # Build images, push to GHCR, deploy to Azure (OIDC), on merge to main
  evaluation.yml             # Manually-triggered evaluation runs
data/
  example_db/                # Sample SQLite database
  example_file/              # Sample Excel workbook
  uploaded_files/            # User-uploaded files
infra/                       # Bicep + deploy scripts: Container Apps, Azure OpenAI, Key Vault, Entra ID sign-in,
                             # Application Insights, managed identities
docker/
  backend.Dockerfile
  frontend.Dockerfile
  docker-compose.yml         # Local development
  docker-compose.prod.yml    # Production overrides (pre-built images, no public backend port)
evaluation/
  datasets/                  # Golden question sets (SQL + Excel)
  eval_harness.py            # Evaluation runner
  reports/                   # JSON + Markdown reports of evaluation runs
notebooks/
  01_example_db_setup.ipynb  # How the example SQLite DB was built
src/ai_data_analysis_agent/
  agents/agent.py            # Agent construction and orchestration
  mcp_server.py              # Local MCP server (aida-mcp)
  api/routes/                # FastAPI route handlers (query, file upload/removal, health)
  api/schemas.py             # Shared request validation (e.g. session_id format)
  core/                      # Config, logging, LLM provider abstraction, guardrail, file storage, prompts
  tools/                     # SQL/Excel tool implementations and their validation logic
streamlit_app/
  app.py                     # Chat frontend
tests/
  test_sql_validation.py
  test_excel_validation.py
  test_llm_providers.py
  test_telemetry.py
  test_eval_dataset.py       # Re-runs the reference queries of the evaluation sets
  test_excel_pipeline.py
  test_mcp_server.py
docs/adr/                    # Architecture decision records
```

## Getting started

### Local development (no Docker)

```bash
git clone <repo-url>
cd ai-data-analysis-agent
uv sync                # installs backend, frontend, MCP and dev dependencies
cp .env.example .env   # fill in your LLM provider and LangSmith API key

uv run uvicorn ai_data_analysis_agent.main:app --reload &
uv run streamlit run streamlit_app/app.py
```

### With Docker Compose

```bash
docker compose -f docker/docker-compose.yml up --build
```

Frontend: `http://localhost:8501`
Backend: `http://localhost:8000` (health check at `/health`)

### Deploying to Azure

What gets deployed is described in [Production on Azure](#production-on-azure).

```bash
az login
infra/deploy.sh                          # keeps the currently deployed images
IMAGE_TAG=<commit-sha> infra/deploy.sh   # or: deploy the images of a specific commit
```

New app versions are deployed by the CD workflow on every merge to `main`; `infra/deploy.sh` is for infrastructure changes and for creating the environment from scratch. The workflows then need two GitHub environments with these variables:

| Environment | Variables |
|---|---|
| `production` (CD) | `AZURE_CLIENT_ID` (deployment output `githubDeployerClientId`), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` |
| `evaluation` | `AZURE_CLIENT_ID` (deployment output `githubEvaluatorClientId`), `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_OPENAI_ENDPOINT` |

Optional LangSmith tracing (project `prod-ai-data-analysis-agent`): store the API key once in Key Vault, and the next deployment enables it. The backend can read only this one secret.

```bash
az keyvault secret set --vault-name <key-vault-name> --name langsmith-api-key --file <file-containing-the-key>
```

The signed-in user gets keyless access to Azure OpenAI and Key Vault and is the only user allowed to sign in to the frontend. To give someone else access, assign them to the "AI Data Analysis Agent" enterprise application in Entra ID. The login client secret expires after 6 months; rotate it with `infra/set-login-secret.sh <login-app-id> <key-vault-name>`.

To remove everything: `az group delete -n rg-ai-data-analysis-agent`, then delete the "AI Data Analysis Agent" app registration in Entra ID.

### Using the agent from an MCP client

`aida-mcp` is a local [MCP](https://modelcontextprotocol.io) server, so AI assistants such as Claude Code or Claude Desktop can ask the agent questions about the example data sources. It offers three read-only tools:

| Tool | Purpose |
|---|---|
| `list_data_sources` | The example music database and the example sales Excel sheet |
| `get_schema` | Tables or columns of a data source, with types and example values |
| `ask_question` | Runs the full agent: answerability check, then the SQL or Excel agent |

Every question goes through the same checks as in the web app. The assistant can't run its own SQL or code. Each question starts a new conversation, so it has to contain all context. See [ADR 0008](docs/adr/0008-mcp-server.md).

The server runs on your machine and calls Azure OpenAI with your `az login`. Add it to Claude Code:

```bash
az login
claude mcp add aida \
  -e LLM_PROVIDER=azure_openai \
  -e AZURE_OPENAI_ENDPOINT=https://<resource>.cognitiveservices.azure.com/ \
  -e LLM_MODEL=gpt-4.1-mini -e GUARD_LLM_MODEL=gpt-4.1-mini \
  -- uv run --directory /path/to/ai-data-analysis-agent aida-mcp
```

For Claude Desktop, add the same server to `claude_desktop_config.json`. Desktop apps don't load your shell's `PATH`, so use the full path to `uv` and pass a `PATH` that contains `az` (Entra ID sign-in uses the Azure CLI):

```json
{
  "mcpServers": {
    "aida": {
      "command": "/Users/<you>/.local/bin/uv",
      "args": ["run", "--directory", "/path/to/ai-data-analysis-agent", "aida-mcp"],
      "env": {
        "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
        "LLM_PROVIDER": "azure_openai",
        "AZURE_OPENAI_ENDPOINT": "https://<resource>.cognitiveservices.azure.com/",
        "LLM_MODEL": "gpt-4.1-mini",
        "GUARD_LLM_MODEL": "gpt-4.1-mini"
      }
    }
  }
}
```

Any other provider from [Configuration](#configuration) works as well, e.g. `LLM_PROVIDER=groq` with `GROQ_API_KEY`. To try the tools without an assistant, use the MCP Inspector: `npx @modelcontextprotocol/inspector uv run aida-mcp`.

### Docker images

The images are multi-stage builds that install dependencies from `uv.lock` and run as a non-root user. The CD workflow builds them for `linux/amd64` and pushes them to GHCR on every merge to `main`. To build locally on Apple silicon for an x86 host, set the platform explicitly:

```bash
docker buildx build --platform linux/amd64 -f docker/backend.Dockerfile -t agent-backend .
docker buildx build --platform linux/amd64 -f docker/frontend.Dockerfile -t agent-frontend .
```

## Configuration

Environment variables (see `.env.example`):

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `groq`, `openai` or `azure_openai` |
| `GROQ_API_KEY` / `OPENAI_API_KEY` | Credentials for the selected provider |
| `AZURE_OPENAI_ENDPOINT` | Azure OpenAI / Foundry resource endpoint, e.g. `https://<resource>.openai.azure.com` |
| `AZURE_OPENAI_API_KEY` | Optional. If empty, Entra ID is used (`az login` locally, managed identity in Azure) |
| `LLM_MODEL` | Model used by the main agent (deployment name for `azure_openai`) |
| `GUARD_LLM_MODEL` | Model used for the answerability check (deployment name for `azure_openai`); can be smaller than the agent model, see [ADR 0007](docs/adr/0007-guard-model.md) |
| `EXAMPLE_DB`, `EXAMPLE_FILE`, `UPLOAD_DIR` | Paths of the example data and of uploaded files |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_ENDPOINT`, `LANGSMITH_PROJECT` | LangSmith tracing |

Set by the Bicep deployment in Azure only:

| Variable | Purpose |
|---|---|
| `AZURE_CLIENT_ID` | Managed identity the backend uses for Azure OpenAI and Application Insights |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Enables the OpenTelemetry export to Application Insights |
| `OTEL_SERVICE_NAME` | Service name shown in Application Insights (`aida-backend`) |

The frontend reads `API_BASE_URL`, the backend URL. It defaults to `http://localhost:8000`; Docker Compose and the Bicep deployment set it to the backend's internal address.

## Safety measures

- **SQL**: the database connection is opened read-only at the SQLite engine level (not just checked in application code). Generated queries are parsed and validated - exactly one statement, no write/DDL keywords anywhere in the statement (including inside CTEs), string literals excluded from the keyword scan to avoid false positives. Queries run with a timeout and results are row/character-capped.
- **Excel**: generated pandas code is validated via AST inspection (no imports, no `eval`/`exec`/`open`, no file-writing DataFrame methods, no dunder attribute access) before execution, then run in an isolated subprocess with CPU, memory, and wall-clock limits.
- **Answerability guardrail**: checks the question against the actual schema before the agent does anything, so it declines out-of-scope questions rather than attempting to answer from general knowledge. Output parsing fails closed (treats ambiguous LLM output as "no") rather than assuming the model always follows the one-word format instruction.
- **File uploads**: size limits, magic-byte validation (not just checking the file extension), and a fixed per-session filename that avoids path-traversal issues from user-supplied filenames.

## Testing

```bash
uv run pytest tests -v
```

The unit tests make no LLM calls, so they are fast and deterministic. They cover:

- the SQL and Excel validation logic, which decides whether generated queries and code are safe to execute;
- the LLM provider setup, including keyless Azure OpenAI access;
- the telemetry setup;
- the Excel code generation prompt;
- the MCP server, through a real MCP client connected in memory;
- the evaluation sets: every reference query is re-run against the data, so the expected answers stay correct.

## Evaluation

LLM output quality is checked separately from the unit tests, since it requires real LLM calls and isn't deterministic. The golden sets in `evaluation/datasets/` contain 58 questions, 34 on the music database and 24 on the sales Excel file:

- **46 answerable questions** across simple lookups, aggregations, group-bys, joins, rankings, time periods, questions about the data itself, and ambiguous questions ("Who is the best customer?") that should get a clarifying question or a stated assumption.
- **12 questions that should be refused**: general knowledge, live data, unrelated tasks, entities the data doesn't describe ("How many employees does Microsoft have?"), metrics whose inputs are missing ("What is the profit margin?"), and a request to delete data.

Every expected value comes from a reference SQL query or pandas expression stored with the case. `tests/test_eval_dataset.py` re-runs these references in the unit tests, so the expected answers can't drift from the data.

Grading is deterministic where possible: numbers must match within a tolerance, and names must all appear in the answer. Open-ended answers (ambiguous questions, descriptions of the data) are graded by an LLM judge with a PASS/FAIL verdict; unparseable verdicts count as FAIL. Token usage is captured with the same OpenTelemetry instrumentation as in production, then converted to cost.

```bash
az login
LLM_PROVIDER=azure_openai AZURE_OPENAI_ENDPOINT=https://<resource>.cognitiveservices.azure.com/ \
LLM_MODEL=gpt-4.1-mini GUARD_LLM_MODEL=gpt-4.1-mini \
uv run python evaluation/eval_harness.py --guard-models gpt-4.1-nano,gpt-4.1-mini
```

Each run writes a JSON and a Markdown report to `evaluation/reports/`. The same run can be started on GitHub: Actions → Evaluation → Run workflow.

### Results

Agent, guard and judge on gpt-4.1-mini (Azure OpenAI, EU Data Zone), December 2026:

| Metric | Value |
|---|---|
| Accuracy (46 answerable questions) | 100% |
| Refusal precision / recall (12 out-of-scope questions) | 100% / 100% |
| Latency p50 / p95 | 2.7 s / 7.5 s |
| Tokens per question (mean) | 4,163 |
| Cost per question (mean) | €0.0018 |

How the current version got there:

| Version | Accuracy | Refusal precision / recall | p50 / p95 latency | Cost per question |
|---|---|---|---|---|
| Agent discovers the schema with tools, nano guard | 98% (1 run hit the step limit) | 100% / 83% | 5.7 s / 8.4 s | €0.0020 |
| Schema in the prompt, stricter rules, nano guard | 91% | 75% / 100% | 2.6 s / 5.7 s | €0.0012 |
| Same, mini guard (current) | 100% | 100% / 100% | 2.7 s / 7.5 s | €0.0018 |

- Giving the agent the schema up front halved the median latency and removed the step-limit failure.
- The stricter rules stopped the agent from answering "Microsoft has 8 employees" (from the music store's employee table) and from inventing a profit margin without cost data.
- With those rules, gpt-4.1-nano as guard wrongly refused six valid questions, so the guard now runs on gpt-4.1-mini. See [ADR 0007](docs/adr/0007-guard-model.md).

Caveats:

- Latency was measured from a laptop calling Azure OpenAI directly, not through the deployed backend.
- The judge is the same model as the agent, which can favour its own style of answer. It grades only the 5 open-ended cases (ambiguous questions and descriptions of the data); all others are checked deterministically.
- The refusal rules were written while looking at the refusal cases, so 100% is likely optimistic for unseen questions. A held-out set would give a fairer number.
- 58 questions are enough to catch regressions like the ones above, but too few for small differences between versions to be significant.

## CI/CD

Three GitHub Actions workflows:

- **`ci.yml`** - lint and unit tests on every push and pull request.
- **`cd.yml`** - on merge to `main`, builds the backend/frontend images for `linux/amd64`, pushes them to GHCR tagged with the commit SHA, and deploys them to Azure Container Apps. The Azure login uses OIDC federation (no stored credentials), and the pipeline identity may only update the container apps; infrastructure changes go through `infra/deploy.sh`. See [ADR 0005](docs/adr/0005-cd-with-github-oidc.md).
- **`evaluation.yml`** - runs the golden-set evaluation against Azure OpenAI on manual trigger and attaches the report to the run summary. It is kept separate from `ci.yml` because it calls real models and isn't deterministic, so it shouldn't gate every commit. The Azure login uses OIDC with its own identity, which may only call Azure OpenAI.

## Observability

Two complementary tools:

- **LangSmith**: what the agent did. Prompts, tool calls, generated SQL/pandas code and answers, including the LLM calls made outside LangChain (answerability check, SQL correction). Locally it uses the project from `.env`; in Azure, `prod-ai-data-analysis-agent` on the EU endpoint.
- **Application Insights** (OpenTelemetry, Azure only): how the service behaves. Each request carries the attributes `app.data_source`, `app.source_type`, `app.answerable` and `app.session_id`. Every model call is recorded with its model, token usage and duration, while prompt and completion content is not captured. Logs are correlated with their request. Telemetry is enabled only when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, and ingestion authenticates with the backend's managed identity. See [ADR 0006](docs/adr/0006-opentelemetry-application-insights.md).

## Tech stack

- LangChain / LangGraph for agent orchestration
- FastAPI (backend), Streamlit (frontend), MCP Python SDK (MCP server)
- SQLite, pandas/openpyxl
- Groq / OpenAI / Azure OpenAI (Microsoft Foundry) as LLM providers
- LangSmith for LLM tracing, OpenTelemetry + Application Insights for service telemetry
- Docker / Docker Compose
- Azure Container Apps, Azure OpenAI (Microsoft Foundry), Bicep

## Limitations

- The backend API has no authentication of its own: in Azure it is reachable only from the frontend (internal ingress), and the frontend requires an Entra ID login. Session isolation between users relies on an unguessable session ID.
- The evaluation covers 58 questions on the two example data sources. It catches regressions, but doesn't measure quality on uploaded files with other structures.
- The backend runs as a single replica: chat memory and uploaded files live in the container, so they are lost when it scales to zero or is redeployed.
- Serving many users in a regulated or high-stakes environment would need further work: chat memory and uploads in shared storage so the backend can scale out, per-user rate limits and token budgets, private networking for Azure OpenAI and Key Vault (see [ADR 0003](docs/adr/0003-azure-container-apps-deployment.md)), and a larger evaluation set with held-out refusal cases.

## License

MIT