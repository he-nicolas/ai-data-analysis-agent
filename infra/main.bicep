// Entry point: creates the resource group and everything in it.
// Deploy with infra/deploy.sh (handles the one-time login secret bootstrap).
targetScope = 'subscription'

@description('Azure region for all resources.')
param location string = 'germanywestcentral'

@description('Resource group name.')
param resourceGroupName string = 'rg-ai-data-analysis-agent'

@description('Short prefix used in resource names.')
@maxLength(8)
param namePrefix string = 'aida'

@description('Container image for the backend (FastAPI).')
param backendImage string

@description('Container image for the frontend (Streamlit).')
param frontendImage string

@description('Object ID of the developer/admin user: gets Azure OpenAI and Key Vault access and is allowed to sign in to the frontend (optional).')
param developerPrincipalId string = ''

@description('GitHub repository (owner/name) whose CD workflow may deploy new images.')
param githubRepository string = 'he-nicolas/ai-data-analysis-agent'

@description('Require Entra ID login on the frontend (false only while bootstrapping; see infra/deploy.sh).')
param enableEntraLogin bool = true

@description('Send backend traces to LangSmith; set by infra/deploy.sh when the API key is in Key Vault.')
param enableLangSmith bool = false

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: {
    project: 'ai-data-analysis-agent'
  }
}

module resources 'resources.bicep' = {
  name: 'resources'
  scope: rg
  params: {
    location: location
    namePrefix: namePrefix
    backendImage: backendImage
    frontendImage: frontendImage
    developerPrincipalId: developerPrincipalId
    enableEntraLogin: enableEntraLogin
    enableLangSmith: enableLangSmith
    githubRepository: githubRepository
  }
}

output resourceGroupName string = rg.name
output frontendUrl string = resources.outputs.frontendUrl
output azureOpenAIEndpoint string = resources.outputs.azureOpenAIEndpoint
output keyVaultName string = resources.outputs.keyVaultName
output loginSecretName string = resources.outputs.loginSecretName
output loginAppId string = resources.outputs.loginAppId
output githubDeployerClientId string = resources.outputs.githubDeployerClientId
output githubEvaluatorClientId string = resources.outputs.githubEvaluatorClientId
