output "automation_rule_ids" {
  description = "Resource ids of the automation rules that send incidents to the dispatcher, keyed by rule label."
  value       = module.automation_rules.automation_rule_ids
}

output "resource_group_id" {
  description = "Resource id of the resource group that holds the Logic Apps."
  value       = module.rg.ids[local.soar_rg_name]
}

output "resource_group_name" {
  description = "Name of the resource group that holds the Logic Apps."
  value       = local.soar_rg_name
}

output "ticket_identity_client_ids" {
  description = "Client id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.client_ids[name] }
}

output "ticket_identity_principal_ids" {
  description = "Object id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system. This is the value the ticket system is given: ServiceNow maps it to an account, and the Jira app answers only the object ids it holds."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.principal_ids[name] }
}

output "ticket_system" {
  description = "The ticket system new tickets are raised in."
  value       = local.ticket_system
}

output "workflow_ids" {
  description = "Resource id of every Logic App, keyed by its name."
  value       = module.workflows.ids
}

output "workflow_names" {
  description = "The Logic App names: the dispatcher, sync, sweep, a map of responder key to name and a map of ticket system to name."
  value       = module.definitions.names
}
