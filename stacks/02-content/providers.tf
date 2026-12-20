# Signs in from the environment: ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID and ARM_USE_OIDC
# in the deploy workflow, or your Azure CLI session on your own machine.
provider "azurerm" {
  features {}

  # azurerm 5 registers no resource providers by default, so name the ones this stack needs:
  # workbooks and diagnostic settings, the workspace, and Microsoft Sentinel's own content.
  resource_providers_to_register = [
    "Microsoft.Insights",
    "Microsoft.OperationalInsights",
    "Microsoft.SecurityInsights",
  ]
}

# azapi installs the Content Hub solutions, which have no azurerm resource. It signs in the same
# way as azurerm.
provider "azapi" {}
