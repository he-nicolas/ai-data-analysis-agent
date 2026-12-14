# ADR 0004: Entra ID login on the frontend via Container Apps built-in authentication

- Status: accepted
- Date: 2026-12-14

## Context

The frontend was publicly reachable without login. The backend is internal-only, but anyone
with the frontend URL could use the agent and spend model tokens. Requirements: only
explicitly allowed users, no login code in the Streamlit app, everything reproducible from
Bicep, and no secrets in the repository or templates.

## Decision

- **Container Apps built-in authentication ("Easy Auth")** with Microsoft Entra ID in front of the
  frontend. It runs before traffic reaches the container, so Streamlit stays unchanged.
  Browsers are redirected to the Microsoft login page; non-browser clients get 401.
- **App registration via the Microsoft Graph Bicep extension** (single tenant). Its service
  principal has **"assignment required"**: Entra ID itself refuses to sign in users who aren't
  assigned to the app. Access is granted by assigning a user (or inviting a guest and assigning
  them); nobody else gets a token.
- **Authorization code flow with a client secret** (`response_type=code id_token`), which
  Microsoft recommends. Alternatives considered:
  - No secret (implicit flow): no secret to manage, but Microsoft advises against it.
  - Managed identity as a federated credential instead of a secret: the keyless option, but
    documented only for App Service, not for Container Apps.
- **The secret lives only in Key Vault.** The frontend reads it through a Key Vault reference with
  its own user-assigned managed identity (*Key Vault Secrets User*). Bicep knows only the
  secret's name, so deployments never handle its value.
- **Two-phase bootstrap** (`infra/deploy.sh`): the secret can only be created after the app
  registration and vault exist. The first deployment enables authentication with no provider,
  so every request gets 401. The script then creates the secret directly into Key Vault and
  deploys again with login enabled. The frontend is never reachable without login.

## Consequences

- The client secret expires after 6 months. `infra/set-login-secret.sh <app-id> <vault>` creates a
  new one; Container Apps picks up the new Key Vault version within about 30 minutes.
- On first sign-in, users consent to `User.Read` (basic profile).
- The backend API still has no authentication of its own; it relies on internal-only ingress.
- If Container Apps adds managed-identity federated credentials for Easy Auth, the secret and its
  rotation can be dropped without changing the app.
