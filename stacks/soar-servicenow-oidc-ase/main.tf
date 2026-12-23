# A whole SOAR on the enterprise tier: the same Logic Apps as soar-servicenow-oidc, each the one
# workflow of a Logic App Standard app, in an External App Service Environment v3 inside a virtual
# network this stack builds (network.tf). Tickets are raised in ServiceNow, signed in to with a
# managed identity, and no secret is stored anywhere.
#
# modules/soar renders the workflows and creates what does not depend on where they run (the
# ticket identity, the role assignments, the automation rules). modules/soar-standard-hosting
# builds the apps from what modules/soar says each one is, and gives their ids and identities back.
# The two modules read each other's outputs. That is not a circle: nothing either one creates needs
# a thing that waits for it.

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

  hosting = "standard"
  app_calls = {
    authentication = var.app_call_authentication
    audience       = local.app_call_audience
    host_suffix    = local.app_host_suffix
  }
  standard = {
    logic_app_ids          = module.hosting.logic_app_ids
    identity_principal_ids = module.hosting.identity_principal_ids
    deployment_ids         = module.hosting.deployment_ids
  }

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

  intake_allowed_caller_ips = var.intake_allowed_caller_ips

  responders            = var.responders
  default_responder     = var.default_responder
  skipped               = var.skipped
  ticket_destinations   = var.ticket_destinations
  claim_stale_minutes   = var.claim_stale_minutes
  sweep                 = var.sweep
  watch                 = var.watch
  automation_rule_order = var.automation_rule_order
  role_assignment_wait  = var.role_assignment_wait

  ticket_identity_isolation_scope         = var.ticket_identity_isolation_scope
  ticket_identity_assignment_restrictions = var.ticket_identity_assignment_restrictions
  ticket_identity_api_version             = var.ticket_identity_api_version

  sentinel_automation_principal_object_id = var.sentinel_automation_principal_object_id
  sentinel_api_version                    = var.sentinel_api_version
  storage_api_version                     = var.storage_api_version

  defender_unified_actions           = var.defender_unified_actions
  defender_unified_actions_object_id = var.defender_unified_actions_object_id
}

module "hosting" {
  source = "../../modules/soar-standard-hosting"

  resource_group_id = module.soar.resource_group_id
  location          = var.location
  tags              = module.tags.tags

  resource_group_name = local.soar_rg_name
  apps                = module.soar.standard_apps

  # How a callee knows its caller: the same choice modules/soar wrote the calls with.
  app_call_authentication = var.app_call_authentication
  app_call_audience       = local.app_call_audience

  app_service_environment_id = module.app_service_environment.ids[local.ase_name]
  app_host_suffix            = local.app_host_suffix
  plan_name                  = local.plan_name
  plan_sku_name              = var.plan_sku_name

  virtual_network_id         = module.network.vnet_id
  virtual_network_name       = local.vnet_name
  private_endpoint_subnet_id = module.network.subnet_ids[local.snet_pep]
  private_dns_zone_ids       = module.private_dns_zones.private_dns_zone_ids

  storage_account_name_prefix  = local.storage_account_name_prefix
  package_allowed_ip_addresses = var.allow_runner_ip ? [module.runner_ip[0].public_ip_address] : []
  package_sas_type             = var.package_sas_type

  log_analytics_workspace_id = local.upstream.workspace_id
  diagnostic_log_categories  = var.diagnostic_log_categories

  # Every app's telemetry, in one Application Insights component on the same workspace.
  application_insights_name              = local.appi_name
  application_insights_daily_data_cap_gb = var.application_insights_daily_data_cap_gb

  # With the private link scope the component takes telemetry only through the scope.
  application_insights_internet_ingestion_enabled = !var.monitor_private_link

  # An app's first start reads its host storage, and a workflow's first run reads the ledger, so the
  # apps wait for the zones to be linked, the subnets to have their rules and the ledger's endpoint.
  dependency_ids = concat(
    values(module.private_dns_zones.vnet_link_ids),
    values(module.ledger_private_endpoint.ids),
    flatten([for endpoint in module.monitor_private_endpoint : values(endpoint.ids)]),
    [module.nsg_ase.id, module.nsg_pep.id],
  )
}
