#!/usr/bin/env bash
# Creates or updates the whole Azure environment.
#
#   infra/deploy.sh                      # keeps the images that are currently deployed
#   IMAGE_TAG=<commit-sha> infra/deploy.sh   # deploys the images of that commit
#
# New app versions are normally deployed by the CD workflow; this script is for
# infrastructure changes and for creating the environment from scratch.
#
# The frontend login needs a client secret in Key Vault, which can only be created after
# the app registration and the vault exist. So the first run deploys with the frontend
# locked (every request gets 401), stores the secret, and deploys again with login enabled.
# Later runs are a single deployment.
set -euo pipefail
cd "$(dirname "$0")/.."

LOCATION="germanywestcentral"
RESOURCE_GROUP="rg-ai-data-analysis-agent"
LOGIN_SECRET="frontend-entra-client-secret"
LANGSMITH_SECRET="langsmith-api-key"   # optional, stored by hand; enables tracing when present

# Default to the image tag that is running now, so an infrastructure deployment never rolls
# back an app version deployed by CD. A brand-new environment starts with `latest`.
if [[ -z "${IMAGE_TAG:-}" ]]; then
  current_image=$(az containerapp show --name aida-backend --resource-group "$RESOURCE_GROUP" \
    --query "properties.template.containers[0].image" --output tsv 2>/dev/null || true)
  IMAGE_TAG="${current_image##*:}"
  IMAGE_TAG="${IMAGE_TAG:-latest}"
fi
echo "Image tag: $IMAGE_TAG" >&2
export IMAGE_TAG
export DEVELOPER_PRINCIPAL_ID="${DEVELOPER_PRINCIPAL_ID:-$(az ad signed-in-user show --query id --output tsv)}"

deploy() {
  echo "Deploying (Entra ID login enabled: $1) ..." >&2
  ENABLE_ENTRA_LOGIN="$1" az deployment sub create \
    --name "aida-$(date +%Y%m%d-%H%M%S)" --location "$LOCATION" \
    --template-file infra/main.bicep --parameters infra/main.bicepparam \
    --query properties.outputs --output json
}

secret_exists() {
  local vault
  vault=$(az keyvault list --resource-group "$RESOURCE_GROUP" --query "[0].name" --output tsv 2>/dev/null || true)
  [[ -n "$vault" ]] && az keyvault secret show --vault-name "$vault" --name "$1" \
    --query id --output tsv >/dev/null 2>&1
}

# A vault from a deleted environment stays soft-deleted for 7 days and blocks its name.
if ! az group exists --name "$RESOURCE_GROUP" | grep -q true; then
  for vault in $(az keyvault list-deleted --resource-type vault \
      --query "[?contains(properties.vaultId, '/resourceGroups/$RESOURCE_GROUP/')].name" --output tsv); do
    echo "Purging soft-deleted Key Vault $vault ..." >&2
    az keyvault purge --name "$vault" --location "$LOCATION"
  done
fi

if secret_exists "$LANGSMITH_SECRET"; then export ENABLE_LANGSMITH=true; else export ENABLE_LANGSMITH=false; fi
echo "LangSmith tracing: $ENABLE_LANGSMITH" >&2

if secret_exists "$LOGIN_SECRET"; then
  outputs=$(deploy true)
else
  outputs=$(deploy false)
  infra/set-login-secret.sh "$(jq -r .loginAppId.value <<<"$outputs")" "$(jq -r .keyVaultName.value <<<"$outputs")"
  outputs=$(deploy true)
fi

echo "Frontend: $(jq -r .frontendUrl.value <<<"$outputs")"
