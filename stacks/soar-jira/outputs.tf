output "automation_rule_ids" {
  description = "Resource ids of the automation rules that send incidents to the dispatcher, keyed by rule label."
  value       = module.soar.automation_rule_ids
}

output "resource_group_id" {
  description = "Resource id of the resource group that holds the Logic Apps."
  value       = module.soar.resource_group_id
}

output "resource_group_name" {
  description = "Name of the resource group that holds the Logic Apps."
  value       = module.soar.resource_group_name
}

output "ticket_identity_assignment_restrictions" {
  description = "The resource types the ticket identity can be assigned to, as Azure returns them. An empty list means no restriction; null means the API version in use has no such property."
  value       = module.soar.ticket_identity_assignment_restrictions["jira"]
}

output "ticket_identity_client_id" {
  description = "Client id of the identity the ticket Logic App signs in to Jira with."
  value       = module.soar.ticket_identity_client_ids["jira"]
}

output "ticket_identity_id" {
  description = "Resource id of the identity the ticket Logic App signs in to Jira with."
  value       = module.soar.ticket_identity_ids["jira"]
}

output "ticket_identity_principal_id" {
  description = "Object id of the identity the ticket Logic App signs in to Jira with. This is the value Jira is given: the Jira app answers only the object ids it holds."
  value       = module.soar.ticket_identity_principal_ids["jira"]
}

output "ticket_system" {
  description = "The ticket system new tickets are raised in."
  value       = module.soar.ticket_system
}

output "workflow_ids" {
  description = "Resource id of every Logic App, keyed by its name."
  value       = module.soar.workflow_ids
}

output "workflow_names" {
  description = "The Logic App names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = module.soar.workflow_names
}
