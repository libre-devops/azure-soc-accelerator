# Signs in from the environment: ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID and ARM_USE_OIDC
# in the deploy workflow, or your Azure CLI session on your own machine.
provider "azurerm" {
  features {}

  # azurerm 5 registers no resource providers by default, so name the ones this stack needs: Azure
  # Monitor for the action group and the scheduled query rules, and the portal for the dashboard.
  resource_providers_to_register = [
    "Microsoft.Insights",
    "Microsoft.Portal",
  ]
}

# The dashboard module creates the dashboard through azapi.
provider "azapi" {}
