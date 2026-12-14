#!/usr/bin/env bash
# Creates a new client secret for the frontend's Entra ID app registration and stores it
# in Key Vault. The value is never printed. Run it again to rotate the secret; Container
# Apps picks up the new Key Vault version within about 30 minutes.
#
#   infra/set-login-secret.sh <login-app-id> <key-vault-name>
set -euo pipefail

APP_ID="$1"
KEY_VAULT="$2"
SECRET_NAME="frontend-entra-client-secret"
END_DATE=$(date -u -v+6m +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '+6 months' +%Y-%m-%dT%H:%M:%SZ)

SECRET=$(az ad app credential reset --id "$APP_ID" --append \
  --display-name "container-apps-$(date +%Y%m%d)" --end-date "$END_DATE" \
  --query password --output tsv 2>/dev/null)

# A fresh role assignment on the vault can take a minute to take effect.
for _ in $(seq 1 18); do
  if printf '%s' "$SECRET" | az keyvault secret set --vault-name "$KEY_VAULT" --name "$SECRET_NAME" \
    --file /dev/stdin --expires "$END_DATE" --output none 2>/dev/null; then
    echo "Stored new login secret in $KEY_VAULT/$SECRET_NAME (expires $END_DATE)."
    exit 0
  fi
  sleep 10
done
echo "Could not write the secret to Key Vault $KEY_VAULT." >&2
exit 1
