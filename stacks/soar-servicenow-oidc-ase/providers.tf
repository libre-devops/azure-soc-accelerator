# Signs in from the environment: ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID and ARM_USE_OIDC
# in the deploy workflow, or your Azure CLI session on your own machine.
provider "azurerm" {
  features {}

  # The workflows are uploaded to a storage account that has shared keys off, so every storage
  # call signs in with Microsoft Entra ID.
  storage_use_azuread = true

  # azurerm 5 registers no resource providers by default, so name the ones this stack needs: the
  # network, the App Service Environment and the apps, their storage, the connection to Microsoft
  # Sentinel, the ticket identity and the automation rules.
  resource_providers_to_register = [
    "Microsoft.ManagedIdentity",
    "Microsoft.Network",
    "Microsoft.SecurityInsights",
    "Microsoft.Storage",
    "Microsoft.Web",
  ]
}

# The App Service Environment, the apps, their workflows, the connection, the ticket identity and
# the automation rules are created through azapi, and the ledger's address is read through it,
# from Azure Resource Manager and never from the storage account itself.
provider "azapi" {}

# Reads one thing: the object id of Microsoft Sentinel's own service principal in this tenant, so it
# can be allowed to run the dispatcher. Not used when sentinel_automation_principal_object_id is set.
provider "azuread" {}
