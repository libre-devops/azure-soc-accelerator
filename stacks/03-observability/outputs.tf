output "action_group_id" {
  description = "Resource id of the action group the SOC health alerts notify: it emails, and raises a ticket through the SOAR's intake Logic App. For any other alert that should do the same."
  value       = module.action_group.ids[local.action_group_name]
}

output "action_group_principal_ids" {
  description = "Map of action group name to the principal id of its system-assigned managed identity (an Azure Monitor preview), for a role a receiver will one day sign in with."
  value       = module.action_group.identity_principal_ids
}

output "activity_log_alert_ids" {
  description = "Map of activity log alert name to its resource id: the Service Health and Resource Health alerts."
  value       = module.alerts.activity_log_alert_ids
}

output "intake_logic_app_id" {
  description = "Resource id of the SOAR's intake Logic App the first action group posts each alert to, or null when no SOAR stack has made one, and the alerts only email."
  value       = try(local.intake.id, null)
}

output "dashboard_id" {
  description = "Resource id of the SOC health dashboard, for a role assignment that shares it (Reader to view it)."
  value       = module.dashboard.ids[local.dashboard_name]
}

output "dashboard_name" {
  description = "Resource name of the SOC health dashboard."
  value       = module.dashboard.names[local.dashboard_name]
}

output "outage_action_group_id" {
  description = "Resource id of the email-only action group the outages notify: Azure incidents, the workspace or the ledger going down, and a ticket that could not be raised."
  value       = module.action_group.ids[local.outage_action_group_name]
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
      strcontains(local.queries.default_responder_products, local.query_parameters.default_responder),
    ])
    error_message = "A query in queries/ no longer declares the let statement the stack fills in (GracePeriod, Lookback, AccountedStages or DefaultResponder)."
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
