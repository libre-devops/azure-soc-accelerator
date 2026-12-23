output "app_call_authentication" {
  description = "How an app another app calls knows its caller: signed_url or entra_id."
  value       = var.app_call_authentication
}

output "app_callers" {
  description = "Which apps call each app another app calls: for each callee, its callers by name. With entra_id these are the identities the callee's App Service authentication lets in."
  value       = local.callers

  precondition {
    condition     = !local.entra || alltrue([for callers in values(local.callers) : length(callers) <= 13])
    error_message = "With app_call_authentication = entra_id an app can name at most 13 callers, because Microsoft limits the list of identities App Service authentication accepts to 500 characters. These apps have more: ${join(", ", [for callee, callers in local.callers : "${callee} (${length(callers)})" if length(callers) > 13])}. Use fewer responders, or signed_url."
  }
}

output "app_telemetry_identities" {
  description = "What each app sends its telemetry to Application Insights as, keyed by app: SystemAssigned for its own identity, UserAssigned for the identity it signs in as."
  value       = { for name, app in var.apps : name => app.identity == null ? "SystemAssigned" : "UserAssigned" }
}

output "application_insights_id" {
  description = "The resource id of the Application Insights component every app sends its telemetry to."
  value       = module.application_insights.ids[var.application_insights_name]
}

output "callback_role_definition_id" {
  description = "Resource id of the role that lets one app read another's callback URL. Null with entra_id, where there is no such role."
  value       = try(module.callback_role.role_definition_ids[local.callback_role_name], null)
}

output "callback_readers" {
  description = "Which app calls which: for each caller, the apps it calls. It is read from the definitions. With signed_url each pair is one role assignment, to read the callee's callback URL."
  value       = { for name, app in var.apps : name => app.callees if length(app.callees) > 0 }
}

output "callee_private_ip_addresses" {
  description = "The private address each called app answers on inside the network, keyed by the app's name."
  value       = { for name in local.callees : name => module.callee_private_endpoints.private_ip_addresses["${name}-sites"] }
}

output "default_hostnames" {
  description = "Each app's host name, keyed by the app's name."
  value       = module.apps.default_hostnames
}

output "deployment_ids" {
  description = "The id of each app's workflow deployment, keyed by the app's name. modules/soar takes these in standard, so its automation rules wait for the workflows."
  value       = { for name, deployment in module.workflows : name => deployment.deployment_id }
}

output "host_storage_account_ids" {
  description = "Resource id of each app's host storage account, keyed by the app's name."
  value       = module.apps.storage_account_ids
}

output "identity_principal_ids" {
  description = "Object id of each app's own (system-assigned) identity, keyed by the app's name. Null for an app that has none. modules/soar takes these in standard."
  value       = { for name, identities in module.apps.identity_principal_ids : name => identities.system_assigned }
}

output "logic_app_ids" {
  description = "Resource id of each app, keyed by its name. modules/soar takes these in standard."
  value       = module.apps.logic_app_ids
}

output "package_storage_account_id" {
  description = "Resource id of the storage account the workflows are uploaded to."
  value       = module.package_storage.ids[local.package_storage_name]
}

output "sentinel_connection_id" {
  description = "Resource id of the dispatcher's connection to Microsoft Sentinel."
  value       = module.sentinel_connection.api_connection_ids[var.sentinel_connection_name]
}

output "service_plan_id" {
  description = "Resource id of the App Service plan the apps share."
  value       = module.apps.service_plan_ids[var.plan_name]
}
