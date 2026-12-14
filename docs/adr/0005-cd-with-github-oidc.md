# ADR 0005: Continuous deployment from GitHub Actions with OIDC federation

- Status: accepted
- Date: 2026-12-14

## Context

The CD workflow built images, but deploying them to Azure was a manual `infra/deploy.sh` run.
Automating it requires GitHub Actions to authenticate to Azure. The classic approach, a service
principal secret stored as a GitHub secret, is a long-lived credential that can leak through
logs or a compromised workflow and has to be rotated.

## Decision

- **OIDC workload identity federation.** A user-assigned managed identity
  (`aida-github-deployer-id`) has a federated credential that trusts GitHub's OIDC issuer for
  exactly one subject: `repo:he-nicolas/ai-data-analysis-agent:environment:production`. Each
  workflow run gets a short-lived GitHub token, which `azure/login` exchanges for an Azure
  token. GitHub stores only non-secret IDs (client, tenant, subscription) as environment
  variables.
- **Scoped to the GitHub environment `production`**, not to a branch. Only jobs that declare
  `environment: production` can obtain the token, and protection rules (e.g. required
  reviewers) can be added to that environment later without touching Azure.
- **Least privilege: the pipeline deploys app versions, not infrastructure.** The identity has
  only *Container Apps Contributor* on the resource group: it can update the container apps
  (new image tags), but cannot assign roles, read Key Vault, call Azure OpenAI or change the
  Entra ID app registration. Infrastructure changes stay a manual, reviewed `infra/deploy.sh`
  run by an administrator. Running the full Bicep deployment from CI would require
  Owner-level rights plus Microsoft Graph permissions in the pipeline.
- Deployments reference the immutable commit-SHA image tag. After updating both apps, the job
  verifies that the newest active revision is provisioned, not unhealthy, and runs that tag.
- `infra/deploy.sh` defaults to the currently running image tag, so an infrastructure
  deployment never rolls back an app version deployed by CD.
- No manual approval step: every merge to `main` deploys automatically.

## Consequences

- Nothing in GitHub can be used to access Azure outside a workflow run of this repository in
  the `production` environment; there is no secret to leak or rotate.
- A merge to `main` restarts both apps (new revisions), discarding in-memory session state.
- Infrastructure and app deployments are separate paths: a change that needs both (e.g. a new
  environment variable read by new code) must be applied with `infra/deploy.sh` first.
