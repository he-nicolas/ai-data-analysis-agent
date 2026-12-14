# AI Data Analysis Agent

An LLM agent that answers natural-language questions about a SQL database or an Excel spreadsheet. Ask a question, and it generates and safely executes the SQL query or pandas code needed to answer it, or declines if the connected data can't answer the question.

## Overview

The project has two agents that share a common structure:

1. Inspect the schema of the connected data source (tables/columns for SQL, sheets/columns for Excel).
2. Check whether the question can actually be answered from that schema (`answerability_checker.py`) before doing anything else.
3. Generate a SQL query or pandas snippet with an LLM.
4. Validate the generated code/query before executing it.
5. Execute it under constraints (read-only DB connection, sandboxed subprocess, timeouts, result size limits) and return a formatted answer.

A FastAPI backend exposes this over HTTP, and a Streamlit app provides a chat UI on top of it.

## Architecture

```mermaid
flowchart TB
    User["Streamlit chat UI"] -->|HTTP| API["FastAPI backend"]

    API --> Guard{"answerability_checker\n(schema-aware guardrail)"}
    Guard -->|no| Refuse["Scope-refusal message"]
    Guard -->|yes| Agent["LangGraph agent\n(SQL or Excel)"]

    Agent --> SQLTools["SQL tools"]
    Agent --> ExcelTools["Excel tools"]

    SQLTools --> Validate1["Query validation\n(sql_validation.py)"]
    Validate1 --> ReadOnlyDB[("SQLite, opened\nread-only")]

    ExcelTools --> Validate2["Code validation\n(excel_validation.py)"]
    Validate2 --> Sandbox["Subprocess sandbox\n(CPU/memory/time limits)"]

    Agent -.trace.-> LangSmith[("LangSmith tracing")]
```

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
infra/                       # Bicep + deploy script: Container Apps, Azure OpenAI, Key Vault, Entra ID login
docker/
  backend.Dockerfile
  frontend.Dockerfile
  docker-compose.yml         # Local development
  docker-compose.prod.yml    # Production overrides (pre-built images, no public backend port)
evaluation/
  datasets/                  # Golden question sets (SQL + Excel)
  eval_harness.py            # Evaluation runner
  report_*.json              # Output from past evaluation runs
notebooks/
  01_example_db_setup.ipynb  # How the example SQLite DB was built
src/ai_data_analysis_agent/
  agents/agent.py            # Agent construction and orchestration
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
docs/adr/                    # Architecture decision records
```

## Getting started

### Local development (no Docker)

```bash
git clone <repo-url>
cd ai-data-analysis-agent
uv sync                # installs backend, frontend and dev dependencies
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

The Azure environment is defined in Bicep (`infra/`): Azure Container Apps (internal backend, public frontend behind Entra ID login, both scaling to zero), Azure OpenAI with keyless managed-identity access, Key Vault, and Log Analytics. See [ADR 0003](docs/adr/0003-azure-container-apps-deployment.md) and [ADR 0004](docs/adr/0004-frontend-entra-id-login.md).

```bash
az login
infra/deploy.sh                          # keeps the currently deployed images
IMAGE_TAG=<commit-sha> infra/deploy.sh   # or: deploy the images of a specific commit
```

New app versions are deployed by the CD workflow on every merge to `main`; `infra/deploy.sh` is for infrastructure changes and for creating the environment from scratch (the CD workflow then needs the GitHub environment `production` with the variables `AZURE_CLIENT_ID` (output `githubDeployerClientId`), `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`).

Optional LangSmith tracing (project `prod-ai-data-analysis-agent`): store the API key once in Key Vault, and the next deployment enables it. The backend can read only this one secret.

```bash
az keyvault secret set --vault-name <key-vault-name> --name langsmith-api-key --file <file-containing-the-key>
```

The signed-in user gets keyless access to Azure OpenAI and Key Vault and is the only user allowed to sign in to the frontend. To give someone else access, assign them to the "AI Data Analysis Agent" enterprise application in Entra ID. The login client secret expires after 6 months; rotate it with `infra/set-login-secret.sh <login-app-id> <key-vault-name>`.

To remove everything: `az group delete -n rg-ai-data-analysis-agent`, then delete the "AI Data Analysis Agent" app registration in Entra ID.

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
| `GUARD_LLM_MODEL` | Smaller/cheaper model used for the answerability check (deployment name for `azure_openai`) |
| `LANGSMITH_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_PROJECT` | Tracing config |

## Safety measures

- **SQL**: the database connection is opened read-only at the SQLite engine level (not just checked in application code). Generated queries are parsed and validated - exactly one statement, no write/DDL keywords anywhere in the statement (including inside CTEs), string literals excluded from the keyword scan to avoid false positives. Queries run with a timeout and results are row/character-capped.
- **Excel**: generated pandas code is validated via AST inspection (no imports, no `eval`/`exec`/`open`, no file-writing DataFrame methods, no dunder attribute access) before execution, then run in an isolated subprocess with CPU, memory, and wall-clock limits.
- **Answerability guardrail**: checks the question against the actual schema before the agent does anything, so it declines out-of-scope questions rather than attempting to answer from general knowledge. Output parsing fails closed (treats ambiguous LLM output as "no") rather than assuming the model always follows the one-word format instruction.
- **File uploads**: size limits, magic-byte validation (not just checking the file extension), and a fixed per-session filename that avoids path-traversal issues from user-supplied filenames.

## Testing

```bash
pytest tests/ -v
```

Covers the SQL and Excel validation logic - the parts of the codebase that decide whether generated code/queries are safe to execute. These are pure functions with no LLM calls, so the tests are fast and deterministic.

## Evaluation

LLM output quality (does the agent answer correctly, does the guardrail refuse the right questions) is checked separately from the unit tests, since it requires real LLM calls and isn't deterministic:

```bash
python evaluation/eval_harness.py
```

This runs the question sets in `evaluation/datasets/` against the live agents and writes a timestamped JSON report. Past runs are kept in `evaluation/report_*.json`.

## CI/CD

Three GitHub Actions workflows:

- **`ci.yml`** - lint and unit tests on every push and pull request.
- **`cd.yml`** - on merge to `main`, builds the backend/frontend images for `linux/amd64`, pushes them to GHCR tagged with the commit SHA, and deploys them to Azure Container Apps. The Azure login uses OIDC federation (no stored credentials), and the pipeline identity may only update the container apps; infrastructure changes go through `infra/deploy.sh`. See [ADR 0005](docs/adr/0005-cd-with-github-oidc.md).
- **`evaluation.yml`** - runs `evaluation/eval_harness.py` via manual trigger, kept separate from `ci.yml` since it calls a real LLM and isn't deterministic, so it shouldn't gate every commit.

## Observability

Two complementary tools:

- **LangSmith**: what the agent did. Prompts, tool calls, generated SQL/pandas code and answers, including the LLM calls made outside LangChain (answerability check, SQL correction). Locally it uses the project from `.env`; in Azure, `prod-ai-data-analysis-agent` on the EU endpoint.
- **Application Insights** (OpenTelemetry, Azure only): how the service behaves. Each request carries the attributes `app.data_source`, `app.source_type`, `app.answerable` and `app.session_id`. Every model call is recorded with its model, token usage and duration, while prompt and completion content is not captured. Logs are correlated with their request. Telemetry is enabled only when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, and ingestion authenticates with the backend's managed identity. See [ADR 0006](docs/adr/0006-opentelemetry-application-insights.md).

## Tech stack

- LangChain / LangGraph for agent orchestration
- FastAPI (backend), Streamlit (frontend)
- SQLite, pandas/openpyxl
- Groq / OpenAI / Azure OpenAI (Microsoft Foundry) as LLM providers
- LangSmith for LLM tracing, OpenTelemetry + Application Insights for service telemetry
- Docker / Docker Compose
- Azure Container Apps, Azure OpenAI (Microsoft Foundry), Bicep

## Limitations

- The backend API has no authentication of its own: in Azure it is reachable only from the frontend (internal ingress), and the frontend requires an Entra ID login. Session isolation between users relies on an unguessable session ID.
- The evaluation datasets are small and meant to demonstrate the approach (separating deterministic tests from LLM evaluation, checking guardrail behavior on both answerable and out-of-scope questions) rather than provide exhaustive coverage.
- The backend runs as a single replica: chat memory and uploaded files live in the container, so they are lost when it scales to zero or is redeployed.
- This project is built to demonstrate the engineering practices that real-world agentic systems require in production rather than to be a finished, large-scale product. Scaling this to serve many users in a regulated or high-stakes environment would mean additional work (authentication, secrets management, redundancy), but the core engineering approach here reflects how those systems are actually built.

## License

MIT