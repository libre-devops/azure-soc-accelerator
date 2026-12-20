output "application_client_id" {
  description = "Application (client) id of the app registration. ServiceNow accepts a token only when its audience is this id; just servicenow-setup hands it over."
  value       = module.servicenow_inbound.client_ids["servicenow_inbound"]
}

output "display_name" {
  description = "Name of the app registration, which just servicenow-setup finds it by."
  value       = module.servicenow_inbound.applications["servicenow_inbound"].display_name
}

output "service_principal_object_id" {
  description = "Object id of the app registration's service principal in this tenant, without which Microsoft Entra ID has nothing to issue a token for."
  value       = module.servicenow_inbound.service_principal_object_ids["servicenow_inbound"]
}

output "servicenow_audience" {
  description = "The SOAR stack's servicenow_audience: api://<application id>, what the ticket identity asks Microsoft Entra ID for a token for."
  value       = one(module.servicenow_inbound.identifier_uris["servicenow_inbound"])
}
