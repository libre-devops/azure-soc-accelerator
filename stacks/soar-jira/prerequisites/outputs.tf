output "application_client_id" {
  description = "Application (client) id of the app registration. The Forge app accepts a token only when its audience is this id: it is the app's ENTRA_AUDIENCE."
  value       = module.jira_inbound.client_ids["jira_inbound"]
}

output "display_name" {
  description = "Name of the app registration."
  value       = module.jira_inbound.applications["jira_inbound"].display_name
}

output "jira_audience" {
  description = "The SOAR stack's jira_audience: api://<application id>, what the ticket identity asks Microsoft Entra ID for a token for."
  value       = one(module.jira_inbound.identifier_uris["jira_inbound"])
}

output "service_principal_object_id" {
  description = "Object id of the app registration's service principal in this tenant, without which Microsoft Entra ID has nothing to issue a token for."
  value       = module.jira_inbound.service_principal_object_ids["jira_inbound"]
}
