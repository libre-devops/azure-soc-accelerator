# Signs in from the environment: ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID and ARM_USE_OIDC
# in the deploy workflow, or your Azure CLI session on your own machine.
provider "azurerm" {
  features {
    # Azure adds an alert rule (Failure Anomalies) and an action group (Application Insights Smart
    # Detection) beside every Application Insights component. Neither is in this state, so without
    # this the resource group delete fails the contains-resources check and the stack is not
    # destroyable in one run.
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }

  # The workflows are uploaded to a storage account that has shared keys off, so every storage
  # call signs in with Microsoft Entra ID.
  storage_use_azuread = true

  # azurerm 5 registers no resource providers by default, so name the ones this stack needs: the
  # network, the App Service Environment and the apps, their storage and telemetry, the connection
  # to Microsoft Sentinel, the ticket identity and the automation rules.
  resource_providers_to_register = [
    "Microsoft.Insights",
    "Microsoft.ManagedIdentity",
    "Microsoft.Network",
    "Microsoft.SecurityInsights",
    "Microsoft.Storage",
    "Microsoft.Web",
  ]
}

# Writes to the Azure Monitor private link scope, and to nothing else. With
# monitor_private_link_scope_id the scope is one the estate already has, which may be in another
# subscription: this configuration signs in as the one above does and names that subscription.
# Without it the subscription is this stack's own, from the environment.
provider "azurerm" {
  alias = "monitor_private_link_scope"

  features {}

  subscription_id = local.monitor_scope_subscription_id
}

# The App Service Environment, the apps, their workflows, the connection, the ticket identity and
# the automation rules are created through azapi, and the ledger's address is read through it,
# from Azure Resource Manager and never from the storage account itself.
provider "azapi" {}

# Reads one thing: the object id of Microsoft Sentinel's own service principal in this tenant, so it
# can be allowed to run the dispatcher. Not used when sentinel_automation_principal_object_id is set.
provider "azuread" {}
