# A whole SOAR that raises its tickets in ServiceNow and signs in to it with a managed identity:
# ServiceNow checks a token Microsoft Entra ID issued to the ticket Logic App's identity, and no
# secret is stored anywhere. Everything is built by modules/soar; this stack finds the platform,
# names things, and says which ticket system.

module "tags" {
  source  = "libre-devops/tags/azurerm"
  version = "~> 4.0"

  cost_centre     = var.cost_centre
  owner           = var.owner
  deployed_branch = var.deployed_branch
  deployed_repo   = var.deployed_repo
  additional_tags = { Application = "azure-soc-accelerator" }

  # LastUpdated changes on every plan; left on, every apply would update every resource's tags.
  include_timestamp_tags = false
}

module "soar" {
  source = "../../modules/soar"

  resource_group_name = local.soar_rg_name
  location            = var.location
  tags                = module.tags.tags

  name_prefix = local.workflow_name_prefix
  platform    = local.upstream

  # A value left unset here takes the module's own default.
  servicenow = {
    instance_url     = var.servicenow_instance_url
    audience         = var.servicenow_audience
    identity_name    = local.ticket_identity_name
    table            = var.servicenow_table
    field_defaults   = var.servicenow_field_defaults
    severity_field   = var.servicenow_severity_field
    severity_map     = var.servicenow_severity_map
    note_field       = var.servicenow_note_field
    close_fields     = var.servicenow_close_fields
    close_note_field = var.servicenow_close_note_field
    reopen_fields    = var.servicenow_reopen_fields
  }

  responders                    = var.responders
  default_responder             = var.default_responder
  skipped                       = var.skipped
  ticket_destinations           = var.ticket_destinations
  claim_stale_minutes           = var.claim_stale_minutes
  sweep                         = var.sweep
  watch                         = var.watch
  dispatcher_allowed_caller_ips = var.dispatcher_allowed_caller_ips
  intake_allowed_caller_ips     = var.intake_allowed_caller_ips
  automation_rule_order         = var.automation_rule_order
  role_assignment_wait          = var.role_assignment_wait

  ticket_identity_isolation_scope         = var.ticket_identity_isolation_scope
  ticket_identity_assignment_restrictions = var.ticket_identity_assignment_restrictions
  ticket_identity_api_version             = var.ticket_identity_api_version

  sentinel_automation_principal_object_id = var.sentinel_automation_principal_object_id
  sentinel_api_version                    = var.sentinel_api_version
  storage_api_version                     = var.storage_api_version

  defender_unified_actions           = var.defender_unified_actions
  defender_unified_actions_object_id = var.defender_unified_actions_object_id
}
