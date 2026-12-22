output "automation_rule_ids" {
  description = "Resource ids of the automation rules that send incidents to the dispatcher, keyed by rule label."
  value       = module.automation_rules.automation_rule_ids
}

output "intake" {
  description = "Intake, for whatever calls it, such as an action group: its name, its resource id and the name of its Request trigger, whose signed URL listCallbackUrl on <id>/triggers/<trigger_name> gives."
  value = {
    id           = module.workflows.ids[local.names.intake]
    name         = local.names.intake
    trigger_name = "When_called"
  }
}

output "resource_group_id" {
  description = "Resource id of the resource group that holds the Logic Apps."
  value       = module.rg.ids[var.resource_group_name]
}

output "resource_group_name" {
  description = "Name of the resource group that holds the Logic Apps."
  value       = var.resource_group_name
}

output "ticket_identities" {
  description = "What each ticket identity is created with, keyed by ticket system: its name, where it can be assigned (isolation_scope) and the resource types it can be assigned to (assignment_restrictions, null when the API version in use has no such property)."
  value       = { for system, name in local.ticket_identity_names : system => merge({ name = name }, local.ticket_identities[name]) }
}

output "ticket_identity_assignment_restrictions" {
  description = "The resource types each ticket identity can be assigned to, as Azure returns them, keyed by ticket system. An empty list means no restriction; null means the API version in use has no such property."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.assignment_restrictions[name] }
}

output "ticket_identity_client_ids" {
  description = "Client id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.client_ids[name] }
}

output "ticket_identity_ids" {
  description = "Resource id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.ids[name] }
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

output "workflow_definitions" {
  description = "Every Logic App as it is deployed, keyed by its name: the definition, the parameters it is given, its identity and who may call it."
  value       = module.definitions.workflows
}

output "workflow_names" {
  description = "The Logic App names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = module.definitions.names
}
