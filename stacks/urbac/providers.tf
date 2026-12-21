# Both sign in from the environment. In urbac.yml the terraform-azure action sets it up, with OIDC,
# for the managed identity prerequisites/ makes. Microsoft Entra ID does not give a person's Azure
# CLI sign-in the Defender role management permissions, so a plan from your own machine needs the
# Azure CLI signed in as an identity that holds them (a service principal or a managed identity).

# Creates the groups (only with create_groups) and reads the ones given in group_object_ids.
provider "azuread" {}

# Creates the unified RBAC roles and their assignments, through Microsoft Graph.
provider "msgraph" {}
