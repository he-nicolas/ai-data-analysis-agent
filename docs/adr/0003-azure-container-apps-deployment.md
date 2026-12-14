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
- **Identity-based protection only, no private networking.** Azure OpenAI and Key Vault keep
  public network access enabled: Container Apps without a custom VNet reach them over their
  public endpoints. Every request needs an Entra ID identity with the right role (API keys are
  disabled), but there is no second, network-level layer. The production alternative is a
  custom VNet for the Container Apps environment plus private endpoints for Azure OpenAI and
  Key Vault with public access disabled. That adds defense in depth, a smaller attack surface,
  control over outbound traffic, and is often a compliance requirement. It was left out because
  it costs about €16/month (two private endpoints and their private DNS zones), requires
  recreating the environment, and the demo processes no sensitive data.
- Everything is defined in **Bicep** (`infra/`): a subscription-scope entry point creates the
  resource group, so `az deployment sub create` recreates the environment and deleting the
  resource group removes it.

## Consequences

- Cold starts: the first request after an idle period waits for both containers to start.
- Session state is lost when the backend scales to zero or is redeployed.
- No Azure credentials are stored anywhere for model access. The only third-party secret, the
  LangSmith API key, is stored by hand in Key Vault and read by the backend identity, which is
  granted access to that single secret, not the whole vault. Without that secret, the
  deployment runs with tracing off.
- Azure OpenAI and Key Vault endpoints are reachable from the internet, but reject every request
  without an authorized identity. Moving to private endpoints later requires recreating the
  Container Apps environment with a custom VNet.
- Switching to ACR later only changes the image references and adds an `AcrPull` role
  assignment for the managed identity.
