# The app registration that stands for a call from one of the SOAR's Logic App Standard apps to
# another. A calling app asks Microsoft Entra ID for a token for it, and the app it calls accepts a
# token only when it was issued for it and comes from an identity that app names. It is an audience
# and nothing more: nothing signs in as it, so it has no secret, certificate or federated
# credential, asks for no API permission, and is granted no role anywhere.
#
# It is needed when the stack's app_call_authentication is entra_id, its default. The ServiceNow
# instance has an app registration of its own, from stacks/soar-servicenow-oidc/prerequisites.

data "azuread_client_config" "current" {}

module "app_calls" {
  source  = "libre-devops/service-principal/azuread"
  version = "~> 4.2"

  service_principals = {
    app_calls = {
      display_name = local.display_name
      description  = "Stands for a call from one of the ${local.env} SOC's Logic Apps to another. A calling app asks for a token for this application, and the app it calls accepts no other."
      notes        = "Managed by Terraform, from stacks/soar-servicenow-oidc-ase/prerequisites. Change or delete it there, not in the portal: the SOAR stack holds its application id, and every call between its Logic Apps fails without it."

      # Version 2 tokens carry the issuer and the audience each app's App Service authentication is
      # given. A version 1 token carries others, and would be refused.
      requested_access_token_version = 2

      # api://<application id>: what a calling app asks for a token for, and so the SOAR stack's
      # app_call_audience.
      default_identifier_uri = true

      # Whoever applies this folder, and anyone else named. The module also creates the service
      # principal, without which Microsoft Entra ID has nothing in this tenant to issue a token for.
      owners = setunion([data.azuread_client_config.current.object_id], var.owners)
    }
  }
}
