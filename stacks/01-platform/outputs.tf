output "data_collection_endpoint_id" {
  description = "Resource id of the data collection endpoint the Logic Apps post rows to."
  value       = module.data_collection.data_collection_endpoint_ids[local.dce_name]
}

output "data_collection_rule_id" {
  description = "Resource id of the data collection rule. A caller needs Monitoring Metrics Publisher on it."
  value       = module.data_collection.data_collection_rule_ids[local.dcr_name]
}

output "incident_stream_name" {
  description = "Name of the data collection rule stream that carries rows to the incident table."
  value       = local.incident_stream
}

output "incident_table_name" {
  description = "Name of the custom log table that holds one row per step in an incident's journey."
  value       = local.incident_table
}

output "ledger_storage_account_id" {
  description = "Resource id of the storage account that holds the ledger table."
  value       = module.ledger_storage.ids[local.ledger_sa_name]
}

output "ledger_storage_account_name" {
  description = "Name of the storage account that holds the ledger table."
  value       = local.ledger_sa_name
}

output "ledger_table_id" {
  description = "Resource id of the ledger table."
  value       = module.ledger_storage.tables["${local.ledger_sa_name}/${var.ledger_table_name}"].id
}

output "ledger_table_name" {
  description = "Name of the ledger table."
  value       = var.ledger_table_name
}

output "logs_ingestion_uri" {
  description = "The Logs Ingestion API address a Logic App posts incident rows to: endpoint, rule and stream in one. It holds no secret; a caller still needs a Microsoft Entra token and the role on the rule."
  value = format(
    "%s/dataCollectionRules/%s/streams/%s?api-version=2023-01-01",
    module.data_collection.data_collection_endpoints[local.dce_name].logs_ingestion_endpoint,
    module.data_collection.data_collection_rule_immutable_ids[local.dcr_name],
    local.incident_stream,
  )
}

output "ledger_allowed_logic_apps" {
  description = "The resource instance rule on the ledger's firewall: the Logic Apps it lets in, by their own managed identities."
  value       = local.ledger_logic_apps
}

output "network_security_perimeter_id" {
  description = "Resource id of the network security perimeter around the ledger. Null unless network_security_perimeter is on."
  value       = var.network_security_perimeter ? module.nsp[0].ids[local.nsp_name] : null
}

output "perimeter_workspace_id" {
  description = "Resource id of the workspace inside the perimeter, which holds the perimeter's access logs and the ledger's resource logs. Null unless network_security_perimeter is on."
  value       = local.nsp_law_id
}

output "resource_group_id" {
  description = "Resource id of the platform resource group."
  value       = module.rg.ids[local.platform_rg_name]
}

output "resource_group_name" {
  description = "Name of the platform resource group."
  value       = local.platform_rg_name
}

output "sentinel_onboarding_id" {
  description = "Resource id of the Microsoft Sentinel onboarding on the workspace."
  value       = module.sentinel.onboarding_id
}

output "workspace_guid" {
  description = "The Microsoft Sentinel workspace's workspace id (a GUID), which the Log Analytics query API takes."
  value       = module.log_analytics.workspace_guids[local.workspace_name]
}

output "workspace_id" {
  description = "Resource id of the Microsoft Sentinel workspace."
  value       = module.log_analytics.workspace_ids[local.workspace_name]
}

output "workspace_name" {
  description = "Name of the Microsoft Sentinel workspace."
  value       = local.workspace_name
}
