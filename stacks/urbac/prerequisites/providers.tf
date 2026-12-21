# Signs in with your Azure CLI session. This folder is applied by a person, once per tenant, who may
# grant Microsoft Graph application permissions (a Privileged Role Administrator or a Global
# Administrator) and create resources in the subscription. Never by a workflow: granting Graph
# permissions is a right no workflow identity here should hold.
provider "azurerm" {
  features {}

  # azurerm 5 registers no resource providers by default, so name the one this folder needs.
  resource_providers_to_register = ["Microsoft.ManagedIdentity"]
}

# The managed identity module writes its assignment restrictions through azapi; this folder sets
# none, so no azapi call is made.
provider "azapi" {}

# Grants the identity its Microsoft Graph application permissions.
provider "azuread" {}
