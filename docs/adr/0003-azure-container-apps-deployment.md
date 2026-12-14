# ADR 0003: Deploy to Azure Container Apps, defined in Bicep

- Status: accepted
- Date: 2026-12-14

## Context

The service (FastAPI backend and Streamlit frontend) previously ran via Docker Compose on a
single VM, deployed over SSH. Goals for the new deployment: managed hosting with no servers to
patch, near-zero cost while idle, no secrets for Azure-internal access, an environment that can
be recreated with one command, and data processing within the EU.

## Decision

- **Azure Container Apps** (Consumption workload profile) in **Germany West Central**.
  - **Frontend**: external HTTPS ingress.
  - **Backend**: internal ingress only, reachable from the frontend inside the environment
    but not from the internet (the API has no authentication of its own).
  - Both scale to zero (`minReplicas: 0`), so idle time costs nothing.
- **`maxReplicas: 1` for now.** Chat memory (LangGraph `InMemorySaver`) and uploaded files live
  in the replica. More than one replica would route a session's requests to different
  replicas; scale-to-zero already discards this state after the idle timeout, which is
  acceptable for a demo. Moving state to external storage (e.g. Azure Files, a database-backed
  checkpointer) is the prerequisite for scaling out.
- **Azure OpenAI** as a Foundry (`AIServices`) resource with **local auth disabled**: no API keys
  exist. The backend authenticates with a user-assigned managed identity holding
  *Cognitive Services OpenAI User*; developers get the same role for keyless local use.
  The identity is user-assigned so its role assignment exists before the app's first start.
- Model deployments use **Data Zone Standard (EU)**: prompts are processed within the EU.
- Images come from **GitHub Container Registry** (public; the images contain no secrets) to avoid
  a fixed registry cost. Deployments reference the immutable commit-SHA tag, not `latest`.
- Everything is defined in **Bicep** (`infra/`): a subscription-scope entry point creates the
  resource group, so `az deployment sub create` recreates the environment and deleting the
  resource group removes it.

## Consequences

- Cold starts: the first request after an idle period waits for both containers to start.
- Session state is lost when the backend scales to zero or is redeployed.
- No Azure credentials are stored anywhere for model access. Third-party secrets (Groq,
  LangSmith) are not used in Azure yet; LangSmith tracing is off there.
- Switching to ACR later only changes the image references and adds an `AcrPull` role
  assignment for the managed identity.
