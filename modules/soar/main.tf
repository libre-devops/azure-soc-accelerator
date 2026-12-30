# The SOAR: the Logic Apps that turn a Microsoft Sentinel incident into a ticket and keep the two in
# step, with the identities, the connection, the role assignments and the automation rules they
# need. A stack under stacks/ calls this once, with the settings of the ticket system it is for.
# The definitions themselves are rendered by ./workflows, which creates nothing, so the same render
# is checked offline before it is deployed here.

data "azurerm_client_config" "current" {}

# Microsoft Sentinel runs playbooks as its own service principal, "Azure Security Insights", which
# has the same application id in every tenant and a different object id in each.
data "azuread_service_principal" "sentinel" {
  count = var.sentinel_automation_principal_object_id == null ? 1 : 0

  client_id = "98785600-1bb7-4fb9-b9fa-19afe2c8a360"
}

# The Defender portal's newer permission model for playbooks works through Microsoft's UnifiedActions
# service principal, which has the same application id in every tenant. It is looked up here, never
# created: creating it needs a Microsoft Entra admin role the deploying identity should not hold, so
# an admin runs `just defender-unified-actions` once where it is missing. ignore_missing keeps a
# missing one from failing the lookup itself, so the check below can say what to do about it.
data "azuread_service_principals" "unified_actions" {
  count = var.defender_unified_actions && var.defender_unified_actions_object_id == null ? 1 : 0

  client_ids     = ["58131f34-bef7-4935-999e-0c16b96a1de9"]
  ignore_missing = true

  lifecycle {
    postcondition {
      condition     = length(self.object_ids) == 1
      error_message = "Microsoft's UnifiedActions service principal (application id 58131f34-bef7-4935-999e-0c16b96a1de9) is not in this tenant. Have an admin run `just defender-unified-actions` once (see docs/defender.md), or set defender_unified_actions = false."
    }
  }
}

locals {
  # Where the Logic Apps run. On standard this module creates everything but the apps themselves:
  # modules/soar-standard-hosting builds those from this module's standard_apps output, and gives
  # this module their ids and identities back (var.standard).
  standard = var.hosting == "standard"

  # A ticket system is part of the SOAR when it is given settings.
  ticket_systems = concat(
    var.servicenow != null ? ["servicenow"] : [],
    var.jira != null ? ["jira"] : [],
  )

  # Where new tickets are raised: the system named, or the only one there is.
  ticket_system = var.ticket_system != null ? var.ticket_system : one(local.ticket_systems)

  ticket_identity_names = {
    for system, settings in { servicenow = var.servicenow, jira = var.jira } : system => settings.identity_name if settings != null
  }

  # These ids are written into the definitions, so they are built from their parts and not read from
  # the resources: the definitions are then known when the plan is made, before anything exists, and
  # the plan shows them whole. The workflows still wait for the real things (see depends_on below).
  resource_group_id = "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${var.resource_group_name}"
  ticket_identity_ids = {
    for system, name in local.ticket_identity_names : system => "${local.resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/${name}"
  }
  sentinel_connection_id = "${local.resource_group_id}/providers/Microsoft.Web/connections/${var.sentinel_connection_name}"

  # An assignment restriction is sent only with an API version that has the property. With one that
  # has, an empty list is sent too, which is how a restriction is taken off an identity again.
  ticket_identity_restrictions_supported = try(tonumber(replace(substr(var.ticket_identity_api_version, 0, 10), "-", "")), 0) >= 20250531

  ticket_identities = {
    for system, name in local.ticket_identity_names : name => {
      isolation_scope         = var.ticket_identity_isolation_scope
      assignment_restrictions = local.ticket_identity_restrictions_supported ? { providers = var.ticket_identity_assignment_restrictions } : null
      tags                    = { "hidden-title" = "${local.ticket_system_titles[system]} ticket Logic App's sign-in identity" }
    }
  }

  ticket_system_titles = { servicenow = "ServiceNow", jira = "Jira" }

  sentinel_principal_object_id = coalesce(
    var.sentinel_automation_principal_object_id,
    try(data.azuread_service_principal.sentinel[0].object_id, null),
  )

  # The Defender portal's newer permission model: Microsoft's UnifiedActions service principal on the
  # resource group that holds the playbooks. Logic App Contributor is the role for Consumption Logic
  # Apps. Which role Logic App Standard apps need is not established (docs/enterprise-tier.md, open
  # question 4), so the same assignment is made for them.
  defender_role_assignments = var.defender_unified_actions ? {
    defender_runs_playbooks = {
      scope = module.rg.ids[var.resource_group_name]
      principal_ids = (
        var.defender_unified_actions_object_id != null
        ? [var.defender_unified_actions_object_id]
        : data.azuread_service_principals.unified_actions[0].object_ids
      )
      role_names     = ["Logic App Contributor"]
      principal_type = "ServicePrincipal"
    }
  } : {}
}

module "rg" {
  source  = "libre-devops/rg/azurerm"
  version = "~> 5.0"

  resource_groups = [{ name = var.resource_group_name, location = var.location, tags = merge(var.tags, { "hidden-title" = "SOAR Logic Apps" }) }]
}

# The identities that are not a workflow's own, one per ticket system. A ticket system is told
# which identity may call it (ServiceNow maps it to an account, the Jira app keeps a list), and a
# workflow's own identity changes whenever the workflow is recreated, so each ticket Logic App signs
# in as one of these. One each, so a ticket system trusts the one Logic App that talks to it and
# nothing else. They hold no Azure role at all.
#
# A ticket system trusts whatever holds one of these, so each is fenced in two ways: it can be
# assigned only in its own region, and only to the resource types listed, by default Logic Apps.
# Someone who may assign identities in the subscription then cannot put it on a resource of another
# kind to borrow its access to the ticket system. The azapi module is used because the assignment
# restriction is a property the azurerm provider does not have.
module "ticket_identity" {
  source  = "libre-devops/user-assigned-managed-identity/azapi"
  version = "~> 5.0"

  resource_group_id = module.rg.ids[var.resource_group_name]
  location          = var.location
  tags              = var.tags

  user_assigned_identity_api_version = var.ticket_identity_api_version

  user_assigned_identities = local.ticket_identities
}

# The dispatcher's connection to Microsoft Sentinel: the trigger an automation rule calls. It signs in with
# the dispatcher's own identity and stores no credential. On Standard the connection is of another
# kind and names the dispatcher app's identity, so the hosting module creates it with the app.
module "sentinel_connection" {
  source  = "libre-devops/api-connection/azapi"
  version = "~> 5.1"

  resource_group_id = module.rg.ids[var.resource_group_name]
  location          = var.location
  tags              = var.tags

  api_connections = {
    for name in [var.sentinel_connection_name] : name => {
      managed_api_name     = "azuresentinel"
      display_name         = "Microsoft Sentinel (managed identity)"
      use_managed_identity = true
      tags                 = { "hidden-title" = "Microsoft Sentinel trigger for the dispatcher" }
    } if !local.standard
  }
}

# When the sweep's timer first fires. A timer with no start time fires the moment the workflow is
# created, before Terraform can give the workflow's own identity a role, so on a fresh deployment
# the first sweep was refused. It starts one interval after the plan that first deploys it instead,
# and never sooner than half an hour after: the apply itself takes minutes, and Azure can take ten
# more to honour a new role, so a short interval alone left the first run refused. The time is taken
# at that plan, so the plan shows the sweep's whole definition, and kept in state (ignore_changes),
# so a later plan leaves the sweep alone. A start time in the past only sets the beat the timer
# keeps, so a plan applied more than half an hour after it was made, or a workflow made again under
# the same name, can still fire before its roles are honoured: that one run fails and the next works.
resource "time_static" "sweep_start" {
  rfc3339 = timeadd(plantimestamp(), "${max(var.sweep.interval_minutes, 30)}m")

  # A sweep under another name, resource group or region is a new workflow, with a new identity
  # that holds no role yet, so it takes a new time.
  triggers = {
    location       = var.location
    resource_group = var.resource_group_name
    workflow       = "${var.name_prefix}-sweep"
  }

  lifecycle {
    ignore_changes = [rfc3339]
  }
}

# When watch's timer first fires, for the same reason and in the same way as the sweep's. Watch's
# query keeps time with it: each run reads the window of time that ends half an interval before it.
resource "time_static" "watch_start" {
  rfc3339 = timeadd(plantimestamp(), "${max(var.watch.interval_minutes, 30)}m")

  triggers = {
    location       = var.location
    resource_group = var.resource_group_name
    workflow       = "${var.name_prefix}-watch"
  }

  lifecycle {
    ignore_changes = [rfc3339]
  }
}

module "definitions" {
  source = "./workflows"

  name_prefix       = var.name_prefix
  resource_group_id = local.resource_group_id
  hosting           = var.hosting
  app_calls         = var.app_calls
  web_api_version   = var.web_api_version

  claim_stale_minutes           = var.claim_stale_minutes
  default_responder             = var.default_responder
  responders                    = var.responders
  skipped                       = var.skipped
  dispatcher_allowed_caller_ips = var.dispatcher_allowed_caller_ips
  intake_allowed_caller_ips     = var.intake_allowed_caller_ips
  ticket_destinations           = var.ticket_destinations
  ticket_system                 = local.ticket_system

  ledger_table_url     = var.platform.ledger_table_url
  logs_ingestion_uri   = var.platform.logs_ingestion_uri
  sentinel_api_version = var.sentinel_api_version
  storage_api_version  = var.storage_api_version

  sentinel_connection = {
    connection_id   = try(module.sentinel_connection.api_connection_ids[var.sentinel_connection_name], local.sentinel_connection_id)
    connection_name = var.sentinel_connection_name
    managed_api_id  = "/subscriptions/${data.azurerm_client_config.current.subscription_id}/providers/Microsoft.Web/locations/${var.location}/managedApis/azuresentinel"
  }

  # A ticket system's settings travel as they were given, with the id of its identity in place of
  # the identity's name.
  servicenow = var.servicenow == null ? null : {
    instance_url     = var.servicenow.instance_url
    audience         = var.servicenow.audience
    identity_id      = local.ticket_identity_ids["servicenow"]
    table            = var.servicenow.table
    field_defaults   = var.servicenow.field_defaults
    severity_field   = var.servicenow.severity_field
    severity_map     = var.servicenow.severity_map
    note_field       = var.servicenow.note_field
    close_fields     = var.servicenow.close_fields
    close_note_field = var.servicenow.close_note_field
    reopen_fields    = var.servicenow.reopen_fields
  }

  jira = var.jira == null ? null : {
    web_trigger_url  = var.jira.web_trigger_url
    audience         = var.jira.audience
    identity_id      = local.ticket_identity_ids["jira"]
    project          = var.jira.project
    issue_type       = var.jira.issue_type
    priority_map     = var.jira.priority_map
    labels           = var.jira.labels
    close_status     = var.jira.close_status
    reopen_status    = var.jira.reopen_status
    close_resolution = var.jira.close_resolution
  }

  sweep = merge(var.sweep, { start_time = time_static.sweep_start.rfc3339 })
  watch = merge(var.watch, { start_time = time_static.watch_start.rfc3339 })

  tenant_id        = data.azurerm_client_config.current.tenant_id
  workspace_arm_id = var.platform.workspace_id
  workspace_guid   = var.platform.workspace_guid
}

# The Consumption Logic Apps. On Standard there are none, and the module is not called at all: it
# warns on every plan when it is given nothing to create.
# Taken from its repository at a released tag: the module is not on the Terraform Registry yet.
module "workflows" {
  source = "git::https://github.com/libre-devops/terraform-azapi-logic-app-workflow.git?ref=4.6.0"
  count  = local.standard ? 0 : 1

  resource_group_id = module.rg.ids[var.resource_group_name]
  location          = var.location
  tags              = var.tags

  workflows = module.definitions.workflows

  # Every run of every workflow is logged to the Sentinel workspace, with the correlation id as its
  # tracking id, so a run can be found from an incident and an incident from a run.
  diagnostics = { log_analytics_workspace_id = var.platform.workspace_id }

  # A ticket Logic App is created with its ticket identity attached, and names it by an id built
  # from its parts, so nothing else tells Terraform the identity has to exist first.
  depends_on = [module.ticket_identity]
}

locals {
  names = module.definitions.names

  # The workflows that read and write the ledger, write incident rows and comment on incidents.
  # Intake is not one of them: it has no identity, so it holds no role and is let through no firewall.
  ledger_workflows = concat([local.names.dispatcher, local.names.skipped, local.names.sync], values(local.names.responders))

  # Every workflow that writes rows to the incident table. A ticket Logic App writes none.
  row_writers = concat(local.ledger_workflows, [local.names.sweep])

  # Each Logic App's id and its own identity: the workflow's on Consumption, the app's on Standard.
  logic_app_ids          = local.standard ? var.standard.logic_app_ids : one(module.workflows[*].ids)
  identity_principal_ids = local.standard ? var.standard.identity_principal_ids : { for name, identity in one(module.workflows[*].identities) : name => try(identity.principal_id, null) }

  principal_ids = { for name in local.row_writers : name => local.identity_principal_ids[name] }

  # The same Logic Apps, keyed by the label their role assignments are known by: their part in the
  # SOAR, which stays the same whichever other Logic Apps there are.
  ledger_holders = merge(
    { dispatcher = local.names.dispatcher, skipped = local.names.skipped, sync = local.names.sync },
    { for key, name in local.names.responders : "responder_${key}" => name },
  )
  row_writer_holders = merge(local.ledger_holders, { sweep = local.names.sweep })

  # One entry for each Logic App and role, never one entry listing several Logic Apps. The role
  # assignment module keys an entry's assignments by each principal's place in its list, so in a
  # shared list, adding a Logic App moves every assignment after it. Azure carries that out as a
  # delete and a create, and each of those Logic Apps goes without its role in between.
  workflow_role_assignments = merge(
    # Claim, read and update ledger rows. The scope is the one table, not the storage account.
    {
      for holder, name in local.ledger_holders : "${holder}_ledger" => {
        scope          = var.platform.ledger_table_id
        principal_ids  = [local.principal_ids[name]]
        role_names     = ["Storage Table Data Contributor"]
        principal_type = "ServicePrincipal"
      }
    },

    # Send rows to the incident table through the data collection rule.
    {
      for holder, name in local.row_writer_holders : "${holder}_incident_rows" => {
        scope          = var.platform.dcr_id
        principal_ids  = [local.principal_ids[name]]
        role_names     = ["Monitoring Metrics Publisher"]
        principal_type = "ServicePrincipal"
      }
    },

    # Comment on incidents (the dispatcher's trigger also reads them through this role), and for the
    # sweep, query the workspace and ask Sentinel to run the dispatcher on an incident.
    {
      for holder, name in local.row_writer_holders : "${holder}_sentinel" => {
        scope          = var.platform.workspace_id
        principal_ids  = [local.principal_ids[name]]
        role_names     = ["Microsoft Sentinel Responder"]
        principal_type = "ServicePrincipal"
      }
    },
  )

  # Each ledger Logic App's resource id, built from its parts so it is known before the resource
  # group exists, and the ones the ledger's firewall does not name.
  ledger_workflow_ids = {
    for name in local.ledger_workflows :
    name => "/subscriptions/${data.azurerm_client_config.current.subscription_id}/resourceGroups/${var.resource_group_name}/providers/Microsoft.Logic/workflows/${name}"
  }
  ledger_firewall_ids = [for id in coalesce(var.platform.ledger_firewall_resource_ids, []) : lower(id)]
  ledger_workflows_refused = sort([
    for name, id in local.ledger_workflow_ids : name if !contains(local.ledger_firewall_ids, lower(id))
  ])

  # True only when the caller says the ledger's account has no public endpoint: Disabled, in
  # whatever capitals, as Azure compares it. A caller that does not say is not checked.
  ledger_public_endpoint_off = lower(coalesce(var.platform.ledger_public_network_access, "Enabled")) == "disabled"

  # Watch queries the workspace and asks Sentinel to run the dispatcher on an incident, as the sweep
  # does. It writes no row, comments on nothing and never touches the ledger, so it holds these two
  # roles and no other, and is in none of the lists above.
  watch_role_assignments = {
    watch_sentinel = {
      scope          = var.platform.workspace_id
      principal_ids  = [local.identity_principal_ids[local.names.watch]]
      role_names     = ["Microsoft Sentinel Responder"]
      principal_type = "ServicePrincipal"
    }

    watch_runs_dispatcher = {
      scope          = local.logic_app_ids[local.names.dispatcher]
      principal_ids  = [local.identity_principal_ids[local.names.watch]]
      role_names     = ["Microsoft Sentinel Playbook Operator"]
      principal_type = "ServicePrincipal"
    }
  }
}

# The ledger's firewall lets in only the Logic Apps it names, one resource instance rule each
# (stacks/01-platform, ledger_logic_apps). A Logic App that reads or writes the ledger and is not
# named would be turned away on every call, so the plan stops here and says what to add, rather than
# the first incident failing. It holds nothing and costs nothing, and a destroy does not check it.
# A caller that does not pass the firewall's rules is not checked. On Standard the apps reach the
# ledger through a private endpoint, which no firewall rule applies to, so nothing is checked.
#
# Those rules are rules on the account's public endpoint, which is the only way in for a Consumption
# Logic App. An account with that endpoint turned off (stacks/01-platform,
# ledger_public_network_access_enabled) turns every one of them away whatever its rules say, so the
# plan stops for that as well, and says so before it says anything about the rules.
resource "terraform_data" "ledger_firewall" {
  count = local.standard || (var.platform.ledger_firewall_resource_ids == null && !local.ledger_public_endpoint_off) ? 0 : 1

  input = sort(values(local.ledger_workflow_ids))

  lifecycle {
    precondition {
      condition     = !local.ledger_public_endpoint_off
      error_message = "The ledger's storage account has its public endpoint turned off, and Consumption Logic Apps reach the ledger only through that endpoint, by its firewall's rules. Set ledger_public_network_access_enabled = true in stacks/01-platform, apply that stack, then plan this one again. An estate that keeps the endpoint off runs its SOAR on Logic App Standard, with a private endpoint to the ledger (stacks/soar-servicenow-oidc-ase)."
    }

    precondition {
      condition     = local.ledger_public_endpoint_off || var.platform.ledger_firewall_resource_ids == null || length(local.ledger_workflows_refused) == 0
      error_message = "The ledger's firewall does not let in ${join(", ", local.ledger_workflows_refused)}. Add ${join(", ", [for name in local.ledger_workflows_refused : trimprefix(name, "${var.name_prefix}-")])} to ledger_logic_apps in stacks/01-platform, apply that stack, then plan this one again."
    }
  }
}

# Each workflow's own identity gets only what that workflow does, at the narrowest scope that holds it.
module "role_assignments" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = merge(local.workflow_role_assignments, {
    # The sweep names the dispatcher as the playbook to run, which Sentinel allows only to a caller that can
    # read it.
    sweep_runs_dispatcher = {
      scope          = local.logic_app_ids[local.names.dispatcher]
      principal_ids  = [local.principal_ids[local.names.sweep]]
      role_names     = ["Microsoft Sentinel Playbook Operator"]
      principal_type = "ServicePrincipal"
    }

    # Microsoft Sentinel's own service principal runs the dispatcher when an automation rule fires.
    sentinel_runs_playbooks = {
      scope          = module.rg.ids[var.resource_group_name]
      principal_ids  = [local.sentinel_principal_object_id]
      role_names     = ["Microsoft Sentinel Automation Contributor"]
      principal_type = "ServicePrincipal"
    }
  }, local.watch_role_assignments, local.defender_role_assignments)
}

# A new role assignment takes a little while to be honoured everywhere, and Sentinel checks that it
# may run the playbook when a rule that names it is created.
resource "time_sleep" "role_assignments" {
  create_duration = var.role_assignment_wait

  triggers = {
    assignments = join(",", sort(values(module.role_assignments.role_assignment_ids)))
  }
}

locals {
  # The id Microsoft Sentinel runs the dispatcher by. On Standard it is the app's id and then the
  # workflow's name.
  dispatcher_playbook_id = local.standard ? "${local.logic_app_ids[local.names.dispatcher]}/workflows/${local.names.dispatcher}" : local.logic_app_ids[local.names.dispatcher]

  # The rules are the same in both hostings. Only the module that creates them differs.
  automation_rules = {
    "${var.name_prefix}-incident-created" = {
      display_name  = "Ticket automation: incident created"
      order         = var.automation_rule_order
      triggers_on   = "Incidents"
      triggers_when = "Created"

      action_playbook = [{
        order        = 1
        logic_app_id = local.dispatcher_playbook_id
        tenant_id    = data.azurerm_client_config.current.tenant_id
      }]
    }

    # The dispatcher is the one way in for changes as well. It reads the ledger, sees the incident has a
    # ticket, and hands it to sync, which tells the ticket what changed. One rule covers every change
    # the ticket is told of, as a Boolean Or, so a change that is two of them at once (a close that
    # also sets the severity, say) starts one run and not two.
    #
    # A change of status or severity is written as changed to any of its values, which is every
    # change there can be. A change of owner cannot be written that way, since its values are people,
    # so it names the property alone: any change of owner. An alert added changes none of those
    # three, so without its condition the ticket would hear of it only when something else changed;
    # sync names the new alert on the ticket, and any entities that came with it. Entities that
    # arrive on their own start no rule at all, which is what watch is for.
    "${var.name_prefix}-incident-updated" = {
      display_name  = "Ticket automation: incident status, severity or owner changed, or alerts added"
      order         = var.automation_rule_order + 1
      triggers_on   = "Incidents"
      triggers_when = "Updated"

      condition_json = jsonencode([{
        conditionType = "Boolean"
        conditionProperties = {
          operator = "Or"
          innerConditions = [
            {
              conditionType = "PropertyChanged"
              conditionProperties = {
                propertyName   = "IncidentStatus"
                changeType     = "ChangedTo"
                operator       = "Equals"
                propertyValues = ["New", "Active", "Closed"]
              }
            },
            {
              conditionType = "PropertyChanged"
              conditionProperties = {
                propertyName   = "IncidentSeverity"
                changeType     = "ChangedTo"
                operator       = "Equals"
                propertyValues = ["High", "Medium", "Low", "Informational"]
              }
            },
            {
              conditionType = "PropertyChanged"
              conditionProperties = {
                propertyName = "IncidentOwner"
              }
            },
            {
              conditionType = "PropertyArrayChanged"
              conditionProperties = {
                arrayType  = "Alerts"
                changeType = "Added"
              }
            },
          ]
        }
      }])

      action_playbook = [{
        order        = 1
        logic_app_id = local.dispatcher_playbook_id
        tenant_id    = data.azurerm_client_config.current.tenant_id
      }]
    }
  }
}

module "automation_rules" {
  source  = "libre-devops/sentinel-automation-rule/azurerm"
  version = "~> 5.0"

  workspace_id = var.platform.workspace_id

  automation_rules = { for label, rule in local.automation_rules : label => rule if !local.standard }

  depends_on = [time_sleep.role_assignments]
}

# What the hosting module deployed, held so the rules below wait for it: Microsoft Sentinel refuses
# a rule whose playbook is not in the app yet.
resource "terraform_data" "standard_deployed" {
  count = local.standard ? 1 : 0

  input = var.standard.deployment_ids
}

# The same rules for Standard. The azurerm provider refuses a Standard workflow's id as a rule's
# playbook, so these are created through azapi, by a module that takes the same input. It is taken
# from its repository at a released tag: it is not on the Terraform Registry yet.
module "automation_rules_standard" {
  source = "git::https://github.com/libre-devops/terraform-azapi-sentinel-automation-rules.git?ref=5.0.0"

  workspace_id = var.platform.workspace_id

  automation_rules = { for label, rule in local.automation_rules : label => rule if local.standard }

  depends_on = [time_sleep.role_assignments, terraform_data.standard_deployed]
}
