output "app_call_authentication" {
  description = "How one app calls another: signed_url or entra_id."
  value       = module.hosting.app_call_authentication
}

output "app_callers" {
  description = "Which apps call each app another app calls: for each callee, its callers by name. With entra_id these are the only identities the callee lets in."
  value       = module.hosting.app_callers
}

output "app_service_environment_id" {
  description = "Resource id of the App Service Environment the apps run in."
  value       = module.app_service_environment.ids[local.ase_name]
}

output "app_telemetry_identities" {
  description = "What each app sends its telemetry to Application Insights as, keyed by app: SystemAssigned for its own identity, UserAssigned for the identity it signs in as."
  value       = module.hosting.app_telemetry_identities
}

output "application_insights_id" {
  description = "The resource id of the Application Insights component every app sends its telemetry to."
  value       = module.hosting.application_insights_id
}

output "automation_rule_ids" {
  description = "Resource ids of the automation rules that send incidents to the dispatcher, keyed by rule label."
  value       = module.soar.automation_rule_ids
}

output "callback_readers" {
  description = "Which app calls which: for each caller, the apps it calls, read from the definitions."
  value       = module.hosting.callback_readers
}

output "callee_private_ip_addresses" {
  description = "The private address each called app answers on inside the network, keyed by the app's name."
  value       = module.hosting.callee_private_ip_addresses
}

output "default_hostnames" {
  description = "Each app's host name, keyed by the app's name."
  value       = module.hosting.default_hostnames
}

output "dispatcher_playbook_id" {
  description = "The id Microsoft Sentinel runs the dispatcher by: the app's id, then /workflows/ and the workflow's name."
  value       = module.soar.dispatcher_playbook_id
}

output "monitor_private_link_scope_id" {
  description = "The resource id of the Azure Monitor private link scope the apps reach Azure Monitor through: the one this stack built, or the estate's, named in monitor_private_link_scope_id. Null unless monitor_private_link is true."
  value       = local.monitor_private_link_scope_id
}

output "network_resource_group_name" {
  description = "Name of the resource group that holds the network and the App Service Environment."
  value       = local.network_rg_name
}

output "resource_group_id" {
  description = "Resource id of the resource group that holds the apps."
  value       = module.soar.resource_group_id
}

output "resource_group_name" {
  description = "Name of the resource group that holds the apps."
  value       = module.soar.resource_group_name
}

output "ticket_identity_assignment_restrictions" {
  description = "The resource types the ticket identity can be assigned to, as Azure returns them. An empty list means no restriction; null means the API version in use has no such property."
  value       = module.soar.ticket_identity_assignment_restrictions["servicenow"]
}

output "ticket_identity_client_id" {
  description = "Client id of the identity the ticket Logic App signs in to ServiceNow with."
  value       = module.soar.ticket_identity_client_ids["servicenow"]
}

output "ticket_identity_id" {
  description = "Resource id of the identity the ticket Logic App signs in to ServiceNow with."
  value       = module.soar.ticket_identity_ids["servicenow"]
}

output "ticket_identity_principal_id" {
  description = "Object id of the identity the ticket Logic App signs in to ServiceNow with. This is the value ServiceNow is given: ServiceNow maps it to an account."
  value       = module.soar.ticket_identity_principal_ids["servicenow"]
}

output "ticket_system" {
  description = "The ticket system new tickets are raised in."
  value       = module.soar.ticket_system
}

output "virtual_network_id" {
  description = "Resource id of the virtual network the apps run in."
  value       = module.network.vnet_id
}

output "workflow_ids" {
  description = "Resource id of every Logic App Standard app, keyed by its name. Each app holds one workflow of the same name."
  value       = module.soar.workflow_ids
}

output "workflow_names" {
  description = "The Logic App names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = module.soar.workflow_names
}
