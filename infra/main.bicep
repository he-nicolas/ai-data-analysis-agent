// Entry point: creates the resource group and everything in it.
// Deploy with:
//   az deployment sub create -l germanywestcentral -f infra/main.bicep -p infra/main.bicepparam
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

@description('Object ID of a user or group that gets access to Azure OpenAI for local development (optional).')
param developerPrincipalId string = ''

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
  }
}

output resourceGroupName string = rg.name
output frontendUrl string = resources.outputs.frontendUrl
output azureOpenAIEndpoint string = resources.outputs.azureOpenAIEndpoint
