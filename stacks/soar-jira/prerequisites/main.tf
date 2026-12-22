# The app registration that stands for the Forge app on the Jira site. The ticket identity asks
# Microsoft Entra ID for a token for it, and the app answers a caller only when its token was
# issued for it. It is an audience and nothing more: nothing signs in as it, so it has no secret,
# certificate or federated credential, asks for no API permission, and is granted no role anywhere.

data "azuread_client_config" "current" {}

module "jira_inbound" {
  source  = "libre-devops/service-principal/azuread"
  version = "~> 4.2"

  service_principals = {
    jira_inbound = {
      display_name = local.display_name
      description  = "Stands for the Forge app on the Jira site the ${local.env} SOC raises its tickets in. Its ticket identity asks for tokens for this application, and the app accepts no others."
      notes        = "Managed by Terraform, from stacks/soar-jira/prerequisites. Change or delete it there, not in the portal: the SOAR stack and the Forge app both hold its application id."

      # Version 2 tokens carry the application id as their audience, which is the value the app is
      # given. The app accepts a version 1 token for the same application as well, so this makes
      # the audience the same way as any other and nothing depends on it.
      requested_access_token_version = 2

      # api://<application id>: what the ticket identity asks for a token for, and so the SOAR
      # stack's jira_audience.
      default_identifier_uri = true

      # Whoever applies this folder, and anyone else named. The module also creates the service
      # principal, without which Microsoft Entra ID has nothing in this tenant to issue a token for.
      owners = setunion([data.azuread_client_config.current.object_id], var.owners)
    }
  }
}
