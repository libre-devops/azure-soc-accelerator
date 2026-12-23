# Signs in with your Azure CLI session. This folder is applied by a person whom Microsoft Entra ID
# lets create app registrations, once per environment, and never by the deploy workflow: creating
# app registrations is a right the deploy identity has no need of.
provider "azuread" {}
