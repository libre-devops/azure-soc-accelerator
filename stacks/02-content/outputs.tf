output "activity_log_diagnostic_setting_ids" {
  description = "Map of subscription id to the id of the diagnostic setting that exports its activity log to the workspace. Empty when enable_activity_log is false."
  value       = module.activity_log.diagnostic_setting_ids
}

output "alert_rule_ids" {
  description = "Map of analytics rule, keyed <kind>/<label> (for example scheduled/unapproved-role-assignment), to its resource id."
  value       = module.sentinel_alert_rule.alert_rule_ids
}

output "content_hub_installed_versions" {
  description = "Map of Content Hub solution content id to the version the catalog served when it was installed."
  value       = module.content_hub.installed_versions
}

output "content_hub_solution_ids" {
  description = "Map of Content Hub solution content id to the resource id of its installed package record. Deleting that record uninstalls the solution."
  value       = module.content_hub.solution_ids
}

output "content_hub_solutions_with_connector_pages" {
  description = "Content ids of installed solutions that ship a data connector. A solution installs only the connector's page in Sentinel; nothing is ingested until the connector itself is created."
  value       = module.content_hub.solutions_with_ui_only_connectors
}

output "data_connector_ids" {
  description = "Map of data connector name (entra-id, microsoft-365, defender-for-cloud, defender-xdr, insider-risk, microsoft-threat-intelligence) to its resource id, for the connectors that are switched on."
  value       = module.sentinel_data_connector.data_connector_ids
}

output "watchlist_ids" {
  description = "Map of watchlist alias to its resource id."
  value       = module.sentinel_watchlist.watchlist_ids
}

output "workbook_ids" {
  description = "Map of workbook label (the four baseline workbooks and any added through var.workbooks) to its resource id."
  value       = module.sentinel_workbook.workbook_ids
}
