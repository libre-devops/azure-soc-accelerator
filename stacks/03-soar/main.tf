# The SOAR: the Logic Apps that turn a Microsoft Sentinel incident into a ticket and keep the two in
# step, with the identities, the connection, the role assignments and the automation rules they
# need. The definitions themselves are rendered by ./workflows, which creates nothing, so the same
# render is checked offline before it is deployed here.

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

module "rg" {
  source  = "libre-devops/rg/azurerm"
  version = "~> 5.0"

  resource_groups = [{ name = local.soar_rg_name, location = var.location, tags = module.tags.tags }]
}

# The identities that are not a workflow's own, one per ticket system. A ticket system is told
# which identity may call it (ServiceNow maps it to an account, the Jira app keeps a list), and a
# workflow's own identity changes whenever the workflow is recreated, so each ticket Logic App signs
# in as one of these. One each, so a ticket system trusts the one Logic App that talks to it and
# nothing else. They hold no Azure role at all.
module "ticket_identity" {
  source  = "libre-devops/user-assigned-managed-identity/azurerm"
  version = "~> 5.0"

  resource_group_id = module.rg.ids[local.soar_rg_name]
  location          = var.location
  tags              = module.tags.tags

  user_assigned_identities = { for name in values(local.ticket_identity_names) : name => {} }
}

# The dispatcher's connection to Microsoft Sentinel: the trigger an automation rule calls. It signs in with
# the dispatcher's own identity and stores no credential.
module "sentinel_connection" {
  source  = "libre-devops/api-connection/azapi"
  version = "~> 5.1"

  resource_group_id = module.rg.ids[local.soar_rg_name]
  location          = var.location
  tags              = module.tags.tags

  api_connections = {
    (local.sentinel_connection) = {
      managed_api_name     = "azuresentinel"
      display_name         = "Microsoft Sentinel (managed identity)"
      use_managed_identity = true
    }
  }
}

locals {
  # These ids are written into the definitions, so they are built from their parts and not read from
  # the resources: the definitions are then known when the plan is made, before anything exists, and
  # the plan shows them whole. The workflows still wait for the real things (see depends_on below).
  soar_rg_id = "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${local.soar_rg_name}"
  ticket_identity_ids = {
    for system, name in local.ticket_identity_names : system => "${local.soar_rg_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/${name}"
  }
}

module "definitions" {
  source = "./workflows"

  name_prefix       = local.workflow_name_prefix
  resource_group_id = local.soar_rg_id

  claim_stale_minutes           = var.claim_stale_minutes
  default_responder             = var.default_responder
  responders                    = var.responders
  dispatcher_allowed_caller_ips = var.dispatcher_allowed_caller_ips
  ticket_system                 = local.ticket_system

  ledger_table_url     = local.upstream.ledger_table_url
  logs_ingestion_uri   = local.upstream.logs_ingestion_uri
  sentinel_api_version = var.sentinel_api_version
  storage_api_version  = var.storage_api_version

  sentinel_connection = {
    connection_id   = module.sentinel_connection.api_connection_ids[local.sentinel_connection]
    connection_name = local.sentinel_connection
    managed_api_id  = "/subscriptions/${data.azurerm_client_config.current.subscription_id}/providers/Microsoft.Web/locations/${var.location}/managedApis/azuresentinel"
  }

  servicenow = contains(local.ticket_systems, "servicenow") ? {
    instance_url     = var.servicenow_instance_url
    audience         = var.servicenow_audience
    identity_id      = local.ticket_identity_ids["servicenow"]
    table            = var.servicenow_table
    field_defaults   = var.servicenow_field_defaults
    severity_field   = var.servicenow_severity_field
    severity_map     = var.servicenow_severity_map
    note_field       = var.servicenow_note_field
    close_fields     = var.servicenow_close_fields
    close_note_field = var.servicenow_close_note_field
    reopen_fields    = var.servicenow_reopen_fields
  } : null

  jira = contains(local.ticket_systems, "jira") ? {
    web_trigger_url  = var.jira_web_trigger_url
    audience         = var.jira_audience
    identity_id      = local.ticket_identity_ids["jira"]
    project          = var.jira_project
    issue_type       = var.jira_issue_type
    priority_map     = var.jira_priority_map
    labels           = var.jira_labels
    close_status     = var.jira_close_status
    reopen_status    = var.jira_reopen_status
    close_resolution = var.jira_close_resolution
  } : null

  sweep = var.sweep

  tenant_id        = data.azurerm_client_config.current.tenant_id
  workspace_arm_id = local.upstream.workspace_id
  workspace_guid   = local.upstream.workspace_guid
}

# Not on the Terraform Registry yet, so it is taken from its repository at a released tag.
module "workflows" {
  source = "git::https://github.com/libre-devops/terraform-azapi-logic-app-workflow.git?ref=4.6.0"

  resource_group_id = module.rg.ids[local.soar_rg_name]
  location          = var.location
  tags              = module.tags.tags

  workflows = module.definitions.workflows

  # Every run of every workflow is logged to the Sentinel workspace, with the correlation id as its
  # tracking id, so a run can be found from an incident and an incident from a run.
  diagnostics = { log_analytics_workspace_id = local.upstream.workspace_id }

  # A ticket Logic App is created with its ticket identity attached, and names it by an id built
  # from its parts, so nothing else tells Terraform the identity has to exist first.
  depends_on = [module.ticket_identity]
}

locals {
  names = module.definitions.names

  # The workflows that read and write the ledger, write incident rows and comment on incidents.
  ledger_workflows = concat([local.names.dispatcher, local.names.sync], values(local.names.responders))

  # Every workflow that writes rows to the incident table. A ticket Logic App writes none.
  row_writers = concat(local.ledger_workflows, [local.names.sweep])

  principal_ids = { for name in local.row_writers : name => module.workflows.identities[name].principal_id }
}

# Each workflow's own identity gets only what that workflow does, at the narrowest scope that holds it.
module "role_assignments" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = {
    # Claim, read and update ledger rows. The scope is the one table, not the storage account.
    ledger = {
      scope          = local.upstream.ledger_table_id
      principal_ids  = [for name in local.ledger_workflows : local.principal_ids[name]]
      role_names     = ["Storage Table Data Contributor"]
      principal_type = "ServicePrincipal"
    }

    # Send rows to the incident table through the data collection rule.
    incident_rows = {
      scope          = local.upstream.dcr_id
      principal_ids  = [for name in local.row_writers : local.principal_ids[name]]
      role_names     = ["Monitoring Metrics Publisher"]
      principal_type = "ServicePrincipal"
    }

    # Comment on incidents (the dispatcher's trigger also reads them through this role), and for the sweep,
    # query the workspace and ask Sentinel to run the dispatcher on an incident.
    sentinel = {
      scope          = local.upstream.workspace_id
      principal_ids  = [for name in local.row_writers : local.principal_ids[name]]
      role_names     = ["Microsoft Sentinel Responder"]
      principal_type = "ServicePrincipal"
    }

    # The sweep names the dispatcher as the playbook to run, which Sentinel allows only to a caller that can
    # read it.
    sweep_runs_dispatcher = {
      scope          = module.workflows.ids[local.names.dispatcher]
      principal_ids  = [local.principal_ids[local.names.sweep]]
      role_names     = ["Microsoft Sentinel Playbook Operator"]
      principal_type = "ServicePrincipal"
    }

    # Microsoft Sentinel's own service principal runs the dispatcher when an automation rule fires.
    sentinel_runs_playbooks = {
      scope          = module.rg.ids[local.soar_rg_name]
      principal_ids  = [local.sentinel_principal_object_id]
      role_names     = ["Microsoft Sentinel Automation Contributor"]
      principal_type = "ServicePrincipal"
    }
  }
}

# A new role assignment takes a little while to be honoured everywhere, and Sentinel checks that it
# may run the playbook when a rule that names it is created.
resource "time_sleep" "role_assignments" {
  create_duration = var.role_assignment_wait

  triggers = {
    assignments = join(",", sort(values(module.role_assignments.role_assignment_ids)))
  }
}

module "automation_rules" {
  source  = "libre-devops/sentinel-automation-rule/azurerm"
  version = "~> 5.0"

  workspace_id = local.upstream.workspace_id

  automation_rules = {
    "${local.workflow_name_prefix}-incident-created" = {
      display_name  = "Ticket automation: incident created"
      order         = var.automation_rule_order
      triggers_on   = "Incidents"
      triggers_when = "Created"

      action_playbook = [{
        order        = 1
        logic_app_id = module.workflows.ids[local.names.dispatcher]
        tenant_id    = data.azurerm_client_config.current.tenant_id
      }]
    }

    # The dispatcher is the one way in for changes as well. It reads the ledger, sees the incident has a
    # ticket, and hands it to sync, which tells the ticket what changed.
    "${local.workflow_name_prefix}-status-changed" = {
      display_name  = "Ticket automation: incident status changed"
      order         = var.automation_rule_order + 1
      triggers_on   = "Incidents"
      triggers_when = "Updated"

      condition_json = jsonencode([{
        conditionType = "PropertyChanged"
        conditionProperties = {
          propertyName   = "IncidentStatus"
          changeType     = "ChangedTo"
          operator       = "Equals"
          propertyValues = ["New", "Active", "Closed"]
        }
      }])

      action_playbook = [{
        order        = 1
        logic_app_id = module.workflows.ids[local.names.dispatcher]
        tenant_id    = data.azurerm_client_config.current.tenant_id
      }]
    }

    "${local.workflow_name_prefix}-severity-changed" = {
      display_name  = "Ticket automation: incident severity changed"
      order         = var.automation_rule_order + 2
      triggers_on   = "Incidents"
      triggers_when = "Updated"

      condition_json = jsonencode([{
        conditionType = "PropertyChanged"
        conditionProperties = {
          propertyName   = "IncidentSeverity"
          changeType     = "ChangedTo"
          operator       = "Equals"
          propertyValues = ["High", "Medium", "Low", "Informational"]
        }
      }])

      action_playbook = [{
        order        = 1
        logic_app_id = module.workflows.ids[local.names.dispatcher]
        tenant_id    = data.azurerm_client_config.current.tenant_id
      }]
    }
  }

  depends_on = [time_sleep.role_assignments]
}
