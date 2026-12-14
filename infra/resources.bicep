// All resources of one environment, deployed into a single resource group.
targetScope = 'resourceGroup'

extension microsoftGraphV1

param location string
param namePrefix string
param backendImage string
param frontendImage string
param developerPrincipalId string

@description('''Require Entra ID login on the frontend. Needs the client secret in Key Vault;
when false, the frontend rejects every request (401) - used once while bootstrapping.''')
param enableEntraLogin bool

@description('Send backend traces to LangSmith. Needs the API key in Key Vault (secret langsmith-api-key).')
param enableLangSmith bool

param langSmithEndpoint string = 'https://eu.api.smith.langchain.com'

@description('GitHub repository (owner/name) whose CD workflow may deploy new images.')
param githubRepository string
param langSmithProject string = 'prod-ai-data-analysis-agent'

@description('Azure OpenAI deployments: the agent model (also used as guard) and a cheaper model kept for guard comparisons in the evaluation.')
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
var keyVaultName = '${namePrefix}-kv-${suffix}'
var frontendName = '${namePrefix}-frontend'
var loginSecretName = 'frontend-entra-client-secret'
var langSmithSecretName = 'langsmith-api-key'

// Built-in role: Cognitive Services OpenAI User (call models, no management rights).
var openAIUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
)
// Built-in role: Monitoring Metrics Publisher (send telemetry with Entra ID auth).
var monitoringMetricsPublisherRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '3913510d-42f4-4e42-8a64-420c390055eb'
)
// Built-in roles: Key Vault Secrets User (read) / Secrets Officer (manage).
var keyVaultSecretsUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '4633458b-17de-408a-b874-0445c86b69e6'
)
var keyVaultSecretsOfficerRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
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

// Application Insights on top of the same workspace (no separate data store or fixed cost).
// Local auth disabled: telemetry is accepted only from identities with the publisher role.
resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${namePrefix}-appinsights'
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logs.id
    DisableLocalAuth: true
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

resource backendTelemetryAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appInsights.id, backendIdentity.id, monitoringMetricsPublisherRoleId)
  scope: appInsights
  properties: {
    roleDefinitionId: monitoringMetricsPublisherRoleId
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
// Key Vault (RBAC mode). Secret values are written outside Bicep, never in templates.
// ---------------------------------------------------------------------------
resource keyVault 'Microsoft.KeyVault/vaults@2025-05-01' = {
  name: keyVaultName
  location: location
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    softDeleteRetentionInDays: 7
  }
}

resource developerKeyVaultAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(developerPrincipalId)) {
  name: guid(keyVault.id, developerPrincipalId, keyVaultSecretsOfficerRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: keyVaultSecretsOfficerRoleId
    principalId: developerPrincipalId
    principalType: 'User'
  }
}

// Identity of the frontend, allowed to read Key Vault secrets (the login client secret).
resource frontendIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-frontend-id'
  location: location
}

resource frontendKeyVaultAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, frontendIdentity.id, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    roleDefinitionId: keyVaultSecretsUserRoleId
    principalId: frontendIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// The backend may read only the LangSmith secret, not the rest of the vault.
// The secret itself is created by hand (see README), so it is referenced, not declared.
resource langSmithSecret 'Microsoft.KeyVault/vaults/secrets@2025-05-01' existing = if (enableLangSmith) {
  parent: keyVault
  name: langSmithSecretName
}

resource backendLangSmithSecretAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (enableLangSmith) {
  name: guid(keyVault.id, langSmithSecretName, backendIdentity.id, keyVaultSecretsUserRoleId)
  scope: langSmithSecret
  properties: {
    roleDefinitionId: keyVaultSecretsUserRoleId
    principalId: backendIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------------------
// Entra ID app registration for the frontend login (Microsoft Graph extension)
// ---------------------------------------------------------------------------
resource loginApp 'Microsoft.Graph/applications@v1.0' = {
  uniqueName: '${namePrefix}-frontend-login'
  displayName: 'AI Data Analysis Agent'
  signInAudience: 'AzureADMyOrg' // accounts in this tenant only (incl. invited guests)
  web: {
    redirectUris: ['https://${frontendName}.${env.properties.defaultDomain}/.auth/login/aad/callback']
    implicitGrantSettings: { enableIdTokenIssuance: true }
  }
  requiredResourceAccess: [
    {
      resourceAppId: '00000003-0000-0000-c000-000000000000' // Microsoft Graph
      resourceAccess: [{ id: 'e1fe6dd8-ba31-4d61-89e7-88639da4683d', type: 'Scope' }] // User.Read
    }
  ]
}

// "Assignment required": Entra ID only issues tokens to explicitly assigned users.
resource loginServicePrincipal 'Microsoft.Graph/servicePrincipals@v1.0' = {
  appId: loginApp.appId
  appRoleAssignmentRequired: true
}

resource developerLoginAssignment 'Microsoft.Graph/appRoleAssignedTo@v1.0' = if (!empty(developerPrincipalId)) {
  appRoleId: '00000000-0000-0000-0000-000000000000' // default access (the app defines no roles)
  principalId: developerPrincipalId
  resourceId: loginServicePrincipal.id
}

// ---------------------------------------------------------------------------
// GitHub Actions deployer: OIDC federation, no stored credentials
// ---------------------------------------------------------------------------
// Trusts only workflow runs of this repository in the GitHub environment "production".
resource githubDeployer 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-github-deployer-id'
  location: location
}

resource githubDeployerFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: githubDeployer
  name: 'github-production'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: 'repo:${githubRepository}:environment:production'
    audiences: ['api://AzureADTokenExchange']
  }
}

// Least privilege: may update container apps (new images), nothing else - no role
// assignments, no Key Vault, no Azure OpenAI. Infrastructure changes stay with infra/deploy.sh.
var containerAppsContributorRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '358470bc-b998-42bd-ab17-a7e34c199c0f'
)

resource githubDeployerAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, githubDeployer.id, containerAppsContributorRoleId)
  properties: {
    roleDefinitionId: containerAppsContributorRoleId
    principalId: githubDeployer.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------------------
// GitHub Actions evaluator: runs the evaluation workflow against Azure OpenAI
// ---------------------------------------------------------------------------
// Separate from the deployer, so that neither identity holds both rights. Trusts only
// workflow runs of this repository in the GitHub environment "evaluation".
resource githubEvaluator 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-github-evaluator-id'
  location: location
}

resource githubEvaluatorFederation 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2023-01-31' = {
  parent: githubEvaluator
  name: 'github-evaluation'
  properties: {
    issuer: 'https://token.actions.githubusercontent.com'
    subject: 'repo:${githubRepository}:environment:evaluation'
    audiences: ['api://AzureADTokenExchange']
  }
}

// Least privilege: may call the models of this Azure OpenAI account, nothing else.
resource githubEvaluatorOpenAIAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(openAI.id, githubEvaluator.id, openAIUserRoleId)
  scope: openAI
  properties: {
    roleDefinitionId: openAIUserRoleId
    principalId: githubEvaluator.properties.principalId
    principalType: 'ServicePrincipal'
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
      secrets: enableLangSmith
        ? [
            {
              name: 'langsmith-api-key'
              keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${langSmithSecretName}'
              identity: backendIdentity.id
            }
          ]
        : []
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
            // gpt-4.1-mini as guard: nano over-refused valid questions in the evaluation (see ADR 0007).
            { name: 'GUARD_LLM_MODEL', value: chatDeployment.name }
            { name: 'AZURE_CLIENT_ID', value: backendIdentity.properties.clientId } // selects the identity for DefaultAzureCredential
            // OpenTelemetry -> Application Insights (see core/telemetry.py)
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
            { name: 'OTEL_SERVICE_NAME', value: 'aida-backend' } // "cloud role name" in App Insights
            { name: 'LANGSMITH_TRACING', value: enableLangSmith ? 'true' : 'false' } // must be lowercase
            ...(enableLangSmith
              ? [
                  { name: 'LANGSMITH_API_KEY', secretRef: 'langsmith-api-key' }
                  { name: 'LANGSMITH_ENDPOINT', value: langSmithEndpoint }
                  { name: 'LANGSMITH_PROJECT', value: langSmithProject }
                ]
              : [])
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
  dependsOn: [backendOpenAIAccess, backendLangSmithSecretAccess, backendTelemetryAccess]
}

resource frontend 'Microsoft.App/containerApps@2025-01-01' = {
  name: frontendName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${frontendIdentity.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      // Key Vault reference: Container Apps fetches the value with the frontend identity.
      secrets: enableEntraLogin
        ? [
            {
              name: 'microsoft-provider-authentication-secret'
              keyVaultUrl: '${keyVault.properties.vaultUri}secrets/${loginSecretName}'
              identity: frontendIdentity.id
            }
          ]
        : []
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
  dependsOn: [frontendKeyVaultAccess]
}

// Built-in authentication ("Easy Auth"): runs in front of the container, so the Streamlit
// app itself needs no login code. Health probes bypass it.
resource frontendAuth 'Microsoft.App/containerApps/authConfigs@2025-01-01' = {
  parent: frontend
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: enableEntraLogin
      ? {
          unauthenticatedClientAction: 'RedirectToLoginPage'
          redirectToProvider: 'azureactivedirectory'
        }
      : { unauthenticatedClientAction: 'Return401' }
    identityProviders: enableEntraLogin
      ? {
          azureActiveDirectory: {
            enabled: true
            registration: {
              clientId: loginApp.appId
              clientSecretSettingName: 'microsoft-provider-authentication-secret'
              openIdIssuer: '${environment().authentication.loginEndpoint}${tenant().tenantId}/v2.0'
            }
          }
        }
      : {}
    httpSettings: { requireHttps: true }
  }
}

output frontendUrl string = 'https://${frontend.properties.configuration.ingress.fqdn}'
output azureOpenAIEndpoint string = 'https://${openAIName}.openai.azure.com'
output keyVaultName string = keyVault.name
output loginSecretName string = loginSecretName
output langSmithSecretName string = langSmithSecretName
output githubDeployerClientId string = githubDeployer.properties.clientId
output githubEvaluatorClientId string = githubEvaluator.properties.clientId
output loginAppId string = loginApp.appId
