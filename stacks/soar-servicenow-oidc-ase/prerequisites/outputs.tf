output "app_call_audience" {
  description = "The SOAR stack's app_call_audience: api://<application id>, what a calling app asks Microsoft Entra ID for a token for."
  value       = one(module.app_calls.identifier_uris["app_calls"])
}

output "application_client_id" {
  description = "Application (client) id of the app registration. Each app another app calls accepts a token only when it was issued for this id."
  value       = module.app_calls.client_ids["app_calls"]
}

output "display_name" {
  description = "Name of the app registration."
  value       = module.app_calls.applications["app_calls"].display_name
}

output "service_principal_object_id" {
  description = "Object id of the app registration's service principal in this tenant, without which Microsoft Entra ID has nothing to issue a token for."
  value       = module.app_calls.service_principal_object_ids["app_calls"]
}
