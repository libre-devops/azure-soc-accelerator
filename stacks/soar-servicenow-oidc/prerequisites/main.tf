# The app registration that stands for the ServiceNow instance. The ticket identity asks Microsoft
# Entra ID for a token for it, and ServiceNow accepts a token only when it was issued for it. It is
# an audience and nothing more: nothing signs in as it, so it has no secret, certificate or
# federated credential, asks for no API permission, and is granted no role anywhere.

data "azuread_client_config" "current" {}

module "servicenow_inbound" {
  source  = "libre-devops/service-principal/azuread"
  version = "~> 4.2"

  service_principals = {
    servicenow_inbound = {
      display_name = local.display_name
      description  = "Stands for the ServiceNow instance the ${local.env} SOC raises its tickets in. Its ticket identity asks for tokens for this application, and ServiceNow accepts no others."
      notes        = "Managed by Terraform, from stacks/soar-servicenow-oidc/prerequisites. Change or delete it there, not in the portal: the SOAR stack and the ServiceNow instance both hold its application id."

      # Version 2 tokens carry the issuer and the audience ServiceNow is given. A version 1 token
      # carries others, and ServiceNow refuses it.
      requested_access_token_version = 2

      # api://<application id>: what the ticket identity asks for a token for, and so the SOAR
      # stack's servicenow_audience.
      default_identifier_uri = true

      # Whoever applies this folder, and anyone else named. The module also creates the service
      # principal, without which Microsoft Entra ID has nothing in this tenant to issue a token for.
      owners = setunion([data.azuread_client_config.current.object_id], var.owners)
    }
  }
}
