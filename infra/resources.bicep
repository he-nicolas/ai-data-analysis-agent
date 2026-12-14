// All resources of one environment, deployed into a single resource group.
targetScope = 'resourceGroup'

param location string
param namePrefix string
param backendImage string
param frontendImage string
param developerPrincipalId string

@description('Azure OpenAI deployments: the agent model and the cheaper guard model.')
param chatModel object = {
  name: 'gpt-4.1-mini'
  version: '2025-04-14'
  capacity: 50 // thousand tokens per minute
}
param guardModel object = {
  name: 'gpt-4.1-nano'
  version: '2025-04-14'
  capacity: 50
}

var suffix = uniqueString(resourceGroup().id)
var openAIName = '${namePrefix}-openai-${suffix}'

// Built-in role: Cognitive Services OpenAI User (call models, no management rights).
var openAIUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
)

// ---------------------------------------------------------------------------
// Logging
// ---------------------------------------------------------------------------
resource logs 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: '${namePrefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.5') } // cost guard
  }
}

// ---------------------------------------------------------------------------
// Azure OpenAI (Microsoft Foundry resource), keyless: Entra ID auth only
// ---------------------------------------------------------------------------
resource openAI 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: openAIName
  location: location
  kind: 'AIServices'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: openAIName
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: true // no API keys; managed identity / az login only
  }
}

// EU Data Zone deployments: prompts are processed within the EU only.
resource chatDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: openAI
  name: chatModel.name
  sku: { name: 'DataZoneStandard', capacity: chatModel.capacity }
  properties: {
    model: { format: 'OpenAI', name: chatModel.name, version: chatModel.version }
    versionUpgradeOption: 'OnceNewDefaultVersionAvailable'
  }
}

resource guardDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: openAI
  name: guardModel.name
  sku: { name: 'DataZoneStandard', capacity: guardModel.capacity }
  properties: {
    model: { format: 'OpenAI', name: guardModel.name, version: guardModel.version }
    versionUpgradeOption: 'OnceNewDefaultVersionAvailable'
  }
  dependsOn: [chatDeployment] // deployments on one account must not run in parallel
}

// ---------------------------------------------------------------------------
// Identity of the backend, allowed to call Azure OpenAI
// ---------------------------------------------------------------------------
resource backendIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-backend-id'
  location: location
}

resource backendOpenAIAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(openAI.id, backendIdentity.id, openAIUserRoleId)
  scope: openAI
  properties: {
    roleDefinitionId: openAIUserRoleId
    principalId: backendIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource developerOpenAIAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(developerPrincipalId)) {
  name: guid(openAI.id, developerPrincipalId, openAIUserRoleId)
  scope: openAI
  properties: {
    roleDefinitionId: openAIUserRoleId
    principalId: developerPrincipalId
    principalType: 'User'
  }
}

// ---------------------------------------------------------------------------
// Container Apps
// ---------------------------------------------------------------------------
resource env 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: '${namePrefix}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}

resource backend 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${namePrefix}-backend'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${backendIdentity.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false // reachable only from inside the environment
        targetPort: 8000
        transport: 'http'
      }
    }
    template: {
      containers: [
        {
          name: 'backend'
          image: backendImage
          resources: { cpu: json('1.0'), memory: '2Gi' } // Excel sandbox may use up to 1 GB
          env: [
            { name: 'LLM_PROVIDER', value: 'azure_openai' }
            { name: 'AZURE_OPENAI_ENDPOINT', value: 'https://${openAIName}.openai.azure.com' }
            { name: 'LLM_MODEL', value: chatDeployment.name }
            { name: 'GUARD_LLM_MODEL', value: guardDeployment.name }
            { name: 'AZURE_CLIENT_ID', value: backendIdentity.properties.clientId } // selects the identity for DefaultAzureCredential
            { name: 'LANGSMITH_TRACING', value: 'false' }
            { name: 'LANGCHAIN_TRACING_V2', value: 'false' }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/health', port: 8000 }
              periodSeconds: 3
              failureThreshold: 20
            }
            {
              type: 'Liveness'
              httpGet: { path: '/health', port: 8000 }
              periodSeconds: 30
            }
          ]
        }
      ]
      // State (chat memory, uploads) lives in the replica: one replica, scale to zero when idle.
      scale: {
        minReplicas: 0
        maxReplicas: 1
      }
    }
  }
  dependsOn: [backendOpenAIAccess]
}

resource frontend 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${namePrefix}-frontend'
  location: location
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8501
        transport: 'auto'
      }
    }
    template: {
      containers: [
        {
          name: 'frontend'
          image: frontendImage
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: [
            { name: 'API_BASE_URL', value: 'https://${backend.properties.configuration.ingress.fqdn}' }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/_stcore/health', port: 8501 }
              periodSeconds: 3
              failureThreshold: 20
            }
            {
              type: 'Liveness'
              httpGet: { path: '/_stcore/health', port: 8501 }
              periodSeconds: 30
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 1
      }
    }
  }
}

output frontendUrl string = 'https://${frontend.properties.configuration.ingress.fqdn}'
output azureOpenAIEndpoint string = 'https://${openAIName}.openai.azure.com'
