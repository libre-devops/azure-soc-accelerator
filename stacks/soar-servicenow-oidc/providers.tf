# Signs in from the environment: ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID and ARM_USE_OIDC
# in the deploy workflow, or your Azure CLI session on your own machine.
provider "azurerm" {
  features {}

  # azurerm 5 registers no resource providers by default, so name the ones this stack needs: Logic
  # Apps, the connection to Microsoft Sentinel, the ticket identity and the automation rules.
  resource_providers_to_register = [
    "Microsoft.Logic",
    "Microsoft.ManagedIdentity",
    "Microsoft.SecurityInsights",
    "Microsoft.Web",
  ]
}

# The Logic Apps, the connection and the ticket identity are created through azapi, and the ledger's
# address is read through it, from Azure Resource Manager and never from the storage account itself.
provider "azapi" {}

# Reads one thing: the object id of Microsoft Sentinel's own service principal in this tenant, so it
# can be allowed to run the dispatcher. Not used when sentinel_automation_principal_object_id is set.
provider "azuread" {}
