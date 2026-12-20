output "action_group_id" {
  description = "Resource id of the action group every alert notifies, for any other alert that should reach the same people."
  value       = module.action_group.ids[local.action_group_name]
}

output "dashboard_id" {
  description = "Resource id of the SOC health dashboard, for a role assignment that shares it (Reader to view it)."
  value       = module.dashboard.ids[local.dashboard_name]
}

output "dashboard_name" {
  description = "Resource name of the SOC health dashboard."
  value       = module.dashboard.names[local.dashboard_name]
}

output "pinned_resource_ids" {
  description = "Resource ids the dashboard pins a tile for, in the order it shows them: the platform resource group's, then the SOAR resource group's by role, as they were when the stack was applied, but the dashboard and the workbooks."
  value       = [for r in local.pinned_in_order : r.id]
}

output "queries" {
  description = "Map of query name (the file name under queries/, with underscores) to the KQL the dashboard and the alerts run, parameters filled in."
  value       = local.queries

  # Each parameter line is swapped by pattern; a query whose line was renamed or removed would keep
  # its own default silently, so the plan stops instead.
  precondition {
    condition = alltrue([
      strcontains(local.queries.incidents_without_ticket, local.query_parameters.grace_period),
      strcontains(local.queries.incidents_without_ticket, local.query_parameters.lookback),
      strcontains(local.queries.incidents_without_ticket, local.query_parameters.accounted_stages),
      strcontains(local.queries.unfinished_claims, local.query_parameters.grace_period),
    ])
    error_message = "A query in queries/ no longer declares the let statement the stack fills in (GracePeriod, Lookback or AccountedStages)."
  }
}

output "scheduled_query_rule_ids" {
  description = "Map of scheduled query rule name to its resource id."
  value       = module.alerts.scheduled_query_alert_ids
}

output "scheduled_query_rule_principal_ids" {
  description = "Map of scheduled query rule name to the principal id of its system-assigned identity, which holds Log Analytics Reader on the workspace."
  value       = { for name, identity in module.alerts.scheduled_query_alert_identities : name => identity.principal_id }
}
