using 'main.bicep'

// Image tag to deploy: the commit SHA pushed by the CD workflow (defaults to `latest`).
var imageTag = readEnvironmentVariable('IMAGE_TAG', 'latest')

param backendImage = 'ghcr.io/he-nicolas/agent-backend:${imageTag}'
param frontendImage = 'ghcr.io/he-nicolas/agent-frontend:${imageTag}'

// Your Entra object ID, for keyless local access to Azure OpenAI (optional):
//   export DEVELOPER_PRINCIPAL_ID=$(az ad signed-in-user show --query id -o tsv)
param developerPrincipalId = readEnvironmentVariable('DEVELOPER_PRINCIPAL_ID', '')

// Set by infra/deploy.sh: false only for the first deployment, before the login secret exists.
param enableEntraLogin = bool(readEnvironmentVariable('ENABLE_ENTRA_LOGIN', 'true'))

// Set by infra/deploy.sh: true when the LangSmith API key exists in Key Vault.
param enableLangSmith = bool(readEnvironmentVariable('ENABLE_LANGSMITH', 'false'))
