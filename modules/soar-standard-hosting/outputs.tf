output "callback_role_definition_id" {
  description = "Resource id of the role that lets one app read another's callback URL."
  value       = module.callback_role.role_definition_ids[local.callback_role_name]
}

output "callback_readers" {
  description = "Which app may read which app's callback URL, and so call it: for each caller, the apps it calls. It is read from the definitions, and each pair is one role assignment."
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
