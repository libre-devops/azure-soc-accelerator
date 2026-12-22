# The SOC's own health, watched from outside the Logic Apps: a portal dashboard that pins every
# resource in the estate and reads SocIncidents_CL, keyed on the correlation id, beside the platform's
# metrics and logs; and Azure Monitor alerts that run in Azure Monitor rather than in a Logic App, so
# a broken Logic App cannot silence them. Every query names only tables, and the dashboard finds the
# SOAR stack's resources through Azure Resource Graph, so the stack needs 01-platform and nothing from
# the SOAR stacks. It is applied after the SOAR, so its first apply pins the SOAR's resources too.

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

locals {
  # Minutes in each ISO 8601 duration the alert variables accept: for the checks between those
  # variables, and for the timespans the queries take.
  duration_minutes = {
    PT5M  = 5
    PT10M = 10
    PT15M = 15
    PT20M = 20
    PT30M = 30
    PT45M = 45
    PT1H  = 60
    PT2H  = 120
    PT3H  = 180
    PT4H  = 240
    PT5H  = 300
    PT6H  = 360
    P1D   = 1440
    P2D   = 2880
  }

  lookback_minutes = local.duration_minutes[var.open_item_lookback]
  lookback_kql     = local.lookback_minutes % 1440 == 0 ? "${local.lookback_minutes / 1440}d" : (local.lookback_minutes % 60 == 0 ? "${local.lookback_minutes / 60}h" : "${local.lookback_minutes}m")

  # Each query is plain KQL that runs as it stands in Log Analytics, so it can be linted and tried on
  # its own. Its parameters are let statements at the top holding this stack's defaults; each one is
  # swapped here for a line built from the variables. The queries output refuses a plan in which a
  # parameter line was not found.
  query_parameters = {
    grace_period      = "let GracePeriod = ${var.grace_period_minutes}m;"
    lookback          = "let Lookback = ${local.lookback_kql};"
    accounted_stages  = "let AccountedStages = dynamic(${jsonencode(var.no_ticket_accounted_stages)});"
    default_responder = "let DefaultResponder = ${jsonencode(var.default_responder)};"
  }

  query_files = [
    "custom-tables",
    "dcr-errors",
    "decisions-over-time",
    "default-responder-products",
    "failures",
    "held-closes",
    "incident-journey",
    "incidents-over-time",
    "incidents-without-ticket",
    "ingestion-by-table",
    "ledger-requests",
    "logic-app-failed-runs",
    "logic-app-runs",
    "sentinel-health",
    "skipped-by-design",
    "time-to-ticket",
    "unfinished-claims",
    "workspace-operations",
  ]

  queries = {
    for f in local.query_files : replace(f, "-", "_") => replace(replace(replace(replace(
      file("${path.module}/queries/${f}.kql"),
      "/let GracePeriod = [^;]*;/", local.query_parameters.grace_period),
      "/let Lookback = [^;]*;/", local.query_parameters.lookback),
      "/let AccountedStages = [^;]*;/", local.query_parameters.accounted_stages),
    "/let DefaultResponder = [^;]*;/", local.query_parameters.default_responder)
  }
}

locals {
  # The SOAR's intake Logic App, as the first action group's receiver, once a SOAR stack has made it.
  # The common alert schema is the shape intake reads.
  intake_receivers = [
    for intake in(local.intake == null ? [] : [local.intake]) : {
      name                    = "soc-intake"
      resource_id             = intake.id
      callback_url            = data.azapi_resource_action.intake_callback[0].sensitive_output.value
      use_common_alert_schema = true
    }
  ]
}

# Two action groups, both emailing alert_email_addresses.
#
# The first takes the SOC health alerts, and also posts each one to the SOAR's intake Logic App,
# which raises a ticket when the alert fires and notes on it when the alert resolves, leaving it open
# for a person to close. The email still goes when the ticket cannot be raised.
#
# The second takes what means tickets may not be raised at all: an Azure incident on a service the SOC
# runs on, the workspace or the ledger going down, and intake itself failing. It only emails, so
# nothing it sends can come back through intake: a ticket system outage would otherwise fail intake,
# fire an alert, and send that alert to intake again.
#
# From the azapi module, because the azurerm module cannot give an action group a managed identity:
# each group has a system-assigned one, an Azure Monitor preview, which no receiver uses yet. With no
# address in alert_email_addresses the groups have no email receiver, and the module warns at plan.
module "action_group" {
  source  = "libre-devops/monitor-action-group/azapi"
  version = "~> 5.0"

  resource_group_id = local.upstream.platform_rg_id
  tags              = module.tags.tags

  action_group_api_version = var.action_group_api_version

  # The module puts an entry's own tags in place of the call's, so the title is merged into them.
  action_groups = {
    (local.action_group_name) = {
      short_name = "soc-health"
      tags       = merge(module.tags.tags, { "hidden-title" = "Action group for SOC health alerts: email and a ticket" })

      email_receivers = [
        for i, address in var.alert_email_addresses : {
          name          = "soc-health-email-${i + 1}"
          email_address = address
        }
      ]

      logic_app_receivers = local.intake_receivers
    }

    (local.outage_action_group_name) = {
      short_name = "soc-outage"
      tags       = merge(module.tags.tags, { "hidden-title" = "Action group for outages: email only" })

      email_receivers = [
        for i, address in var.alert_email_addresses : {
          name          = "soc-outage-email-${i + 1}"
          email_address = address
        }
      ]
    }
  }
}

locals {
  # The runs that raise tickets for alerts: intake's own, and any other Logic App's run for an alert,
  # whose correlation id intake starts with "alert-". Their failures go to the email-only action
  # group, and are kept out of "A Logic App run failed", which raises a ticket through intake.
  ticket_raising_runs = "Workflow =~ '${local.intake_name}' or CorrelationId startswith 'alert-'"

  # open_items marks the two alerts about incidents still waiting: they read open_item_lookback rather
  # than the window, because an incident waits for longer than one evaluation. The others count events
  # in the window. action_group says which group an alert goes to: health emails and raises a ticket,
  # outage only emails.
  #
  # split_by names the columns Azure Monitor splits a rule's rows by: it keeps an alert of its own for
  # each value, which fires and resolves on its own and so gets a ticket of its own through intake.
  # The two rules about failed runs split by the Logic App's name, so while one Logic App's alert is
  # open, a failure in another still fires. The other three are about the automation as a whole and
  # are not split: split by incident, an outage would raise a ticket for every incident it held up,
  # where one ticket says what is wrong and the dashboard lists the incidents.
  alert_rules = {
    (local.sqr_incident_without_ticket_name) = {
      display_name = "An incident has no ticket"
      description  = "An open Microsoft Sentinel incident older than the grace period has no row in SocIncidents_CL that names a ticket for it: the automation dropped it or has not finished. The incidents-without-ticket query names each one."
      severity     = 1
      enabled      = var.alert_incident_without_ticket_enabled
      query        = local.queries.incidents_without_ticket
      open_items   = true
      action_group = "health"
      split_by     = []
    }

    (local.sqr_unfinished_claim_name) = {
      display_name = "A claim never finished"
      description  = "An incident's latest SocIncidents_CL row is claimed or dispatched and older than the grace period: a run stopped part way. The unfinished-claims query names each one."
      severity     = 2
      enabled      = var.alert_unfinished_claim_enabled
      query        = local.queries.unfinished_claims
      open_items   = true
      action_group = "health"
      split_by     = []
    }

    (local.sqr_logic_app_run_failed_name) = {
      display_name = "A Logic App run failed"
      description  = "A Logic App run ended Failed, TimedOut or Aborted, from the Logic Apps' own runtime diagnostics. Each Logic App has an alert of its own, which names it, so a failure in one is not hidden while another's alert is open. The client tracking id on each run is the incident's correlation id. The runs that raise tickets for alerts are left out: they have an alert of their own, A ticket could not be raised."
      severity     = 2
      enabled      = var.alert_logic_app_run_failed_enabled
      query        = "${local.queries.logic_app_failed_runs}\n| where not(${local.ticket_raising_runs})"
      open_items   = false
      action_group = "health"
      split_by     = ["Workflow"]
    }

    (local.sqr_sentinel_health_name) = {
      display_name = "Sentinel could not run a playbook or rule"
      description  = "SentinelHealth recorded an automation rule run or a playbook trigger that did not succeed, so the automation may never have started for an incident."
      severity     = 1
      enabled      = var.alert_sentinel_health_enabled
      query        = local.queries.sentinel_health
      open_items   = false
      action_group = "health"
      split_by     = []
    }

    (local.sqr_ticket_not_raised_name) = {
      display_name = "A ticket could not be raised"
      description  = "The intake Logic App, or a run it started for an alert, ended Failed, TimedOut or Aborted. Each Logic App has an alert of its own, which names it. A ticket an alert or another caller asked for may not exist (the ticket system may be down), or the ticket of an alert that has resolved may lack the note saying so. Intake never closes an alert's ticket: a person does. This alert only emails, so it cannot come back through intake. The logic-app-failed-runs query lists the runs."
      severity     = 1
      enabled      = var.alert_ticket_not_raised_enabled
      query        = "${local.queries.logic_app_failed_runs}\n| where ${local.ticket_raising_runs}"
      open_items   = false
      action_group = "outage"
      split_by     = ["Workflow"]
    }
  }

  action_group_ids = {
    health = module.action_group.ids[local.action_group_name]
    outage = module.action_group.ids[local.outage_action_group_name]
  }

  # Each rule's split_by as the rule's dimensions. Include with the value * takes every value the
  # column has, those that first appear later included, so a Logic App added later is split out too.
  alert_dimensions = {
    for name, rule in local.alert_rules : name => [
      for column in rule.split_by : { name = column, operator = "Include", values = ["*"] }
    ]
  }

  # Where intake raises each SOC health alert's ticket: the alert's custom property "destination",
  # which intake reads from the alert. None when alert_ticket_destination is null, and intake then
  # raises it where the SOAR raises its incidents' tickets. The outages never reach intake.
  alert_custom_properties = {
    for name, rule in local.alert_rules : name => (
      rule.action_group == "health" && var.alert_ticket_destination != null ? { destination = var.alert_ticket_destination } : null
    )
  }

  # The outages, from the Azure activity log, which costs nothing to alert on. Both go to the
  # email-only action group: an Azure incident or a resource that is down may stop tickets too.
  activity_log_alerts = {
    (local.ala_service_health_name) = {
      title       = "Azure has an incident affecting the SOC"
      description = "Azure Service Health declared an incident in this region, or a global one, on a service the SOC runs on (alert_service_health_services)."
      enabled     = var.alert_service_health_enabled
      criteria = {
        category = "ServiceHealth"
        service_health = {
          events    = ["Incident"]
          locations = [data.azurerm_location.this.display_name, "Global"]
          services  = var.alert_service_health_services
        }
      }
    }

    (local.ala_resource_health_name) = {
      title       = "The Sentinel workspace or the ledger is down"
      description = "Azure Resource Health reports the Microsoft Sentinel workspace or the ledger's storage account unavailable or degraded, through Azure's doing rather than a change of ours."
      enabled     = var.alert_resource_health_enabled
      criteria = {
        category     = "ResourceHealth"
        resource_ids = [local.upstream.workspace_id, local.upstream.ledger_account_id]
        resource_health = {
          current = ["Unavailable", "Degraded"]
          reason  = ["PlatformInitiated", "Unknown"]
        }
      }
    }
  }
}

# The alert rules run their queries as their own system-assigned identities, read access granted
# below, rather than as whoever last edited them.
module "alerts" {
  source  = "libre-devops/monitor-alerts/azurerm"
  version = "~> 5.1"

  resource_group_id = local.upstream.platform_rg_id
  location          = var.location
  tags              = module.tags.tags

  scheduled_query_alerts = {
    for name, rule in local.alert_rules : name => {
      scopes       = [local.upstream.workspace_id]
      display_name = rule.display_name
      description  = rule.description
      severity     = rule.severity
      enabled      = rule.enabled
      tags         = merge(module.tags.tags, { "hidden-title" = rule.display_name })

      evaluation_frequency = var.alert_evaluation_frequency
      window_duration      = var.alert_window_duration

      # Each query returns one row per incident, run or health event that needs a look, so any row
      # at all fires the alert: for a split rule, any row with that value fires that value's alert.
      criteria = {
        query                   = rule.query
        operator                = "GreaterThan"
        threshold               = 0
        time_aggregation_method = "Count"
        dimensions              = local.alert_dimensions[name]
      }

      action_group_ids  = [local.action_group_ids[rule.action_group]]
      custom_properties = local.alert_custom_properties[name]

      identity = { type = "SystemAssigned" }

      # Every alert resolves itself once its query returns nothing (for a split rule, nothing with its
      # value), so a condition that lasts several evaluations, or an event a wide window reads more
      # than once, raises one alert rather than one per evaluation.
      auto_mitigation_enabled   = true
      query_time_range_override = rule.open_items ? var.open_item_lookback : null
    }
  }

  # Activity log alerts are scoped to the subscription and filtered by their criteria. The module
  # makes them global, as Azure requires.
  activity_log_alerts = {
    for name, alert in local.activity_log_alerts : name => {
      scopes           = ["/subscriptions/${local.subscription_id}"]
      description      = alert.description
      enabled          = alert.enabled
      tags             = merge(module.tags.tags, { "hidden-title" = alert.title })
      action_group_ids = [local.action_group_ids.outage]
      criteria         = alert.criteria
    }
  }
}

# Log Analytics Reader on the workspace lets each rule's identity run its query. The identities are
# new, so the directory check is skipped rather than failing on replication lag. Each rule has an
# entry of its own, labelled by the number its name ends in (sqr_001_reads_workspace), because the
# module keys an entry's assignments by each principal's place in its list: in one shared list,
# adding or removing a rule would delete and remake the other rules' assignments.
module "alert_rule_reader" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = {
    for name in keys(local.alert_rules) : "sqr_${trimprefix(name, "sqr-${var.short}-${var.loc}-${local.env}-")}_reads_workspace" => {
      scope                            = local.upstream.workspace_id
      principal_ids                    = [module.alerts.scheduled_query_alert_identities[name].principal_id]
      role_names                       = ["Log Analytics Reader"]
      principal_type                   = "ServicePrincipal"
      skip_service_principal_aad_check = true
      description                      = "Lets the SOC health alert rules query the Microsoft Sentinel workspace."
    }
  }
}

# The rules once shared one entry, keyed by each rule's place in its list. These carry those
# assignments to the rules' own entries, so they are kept rather than deleted and made again. The
# rules' names differ only in the number they end in, so the list was in that order in every
# environment. Remove them once every environment has applied this version.
moved {
  from = module.alert_rule_reader.azurerm_role_assignment.this["alert_rules_read_workspace|r0|p0"]
  to   = module.alert_rule_reader.azurerm_role_assignment.this["sqr_001_reads_workspace|r0|p0"]
}

moved {
  from = module.alert_rule_reader.azurerm_role_assignment.this["alert_rules_read_workspace|r0|p1"]
  to   = module.alert_rule_reader.azurerm_role_assignment.this["sqr_002_reads_workspace|r0|p0"]
}

moved {
  from = module.alert_rule_reader.azurerm_role_assignment.this["alert_rules_read_workspace|r0|p2"]
  to   = module.alert_rule_reader.azurerm_role_assignment.this["sqr_003_reads_workspace|r0|p0"]
}

moved {
  from = module.alert_rule_reader.azurerm_role_assignment.this["alert_rules_read_workspace|r0|p3"]
  to   = module.alert_rule_reader.azurerm_role_assignment.this["sqr_004_reads_workspace|r0|p0"]
}

moved {
  from = module.alert_rule_reader.azurerm_role_assignment.this["alert_rules_read_workspace|r0|p4"]
  to   = module.alert_rule_reader.azurerm_role_assignment.this["sqr_005_reads_workspace|r0|p0"]
}

locals {
  # The dashboard's pins: a tile that opens the resource, for every resource in the platform and
  # SOAR resource groups when the stack is applied. This stack's own action groups and alert rules
  # are added by name, so they are pinned on the first apply too, before Resource Graph has them.
  # Left out: the dashboard itself, and workbooks, whose resource names are GUIDs (the inventory
  # tile lists them by title).
  own_resources = concat(
    [for name in [local.action_group_name, local.outage_action_group_name] : {
      id   = "${local.upstream.platform_rg_id}/providers/Microsoft.Insights/actionGroups/${name}"
      name = name
      type = "microsoft.insights/actiongroups"
    }],
    [for name in keys(local.alert_rules) : {
      id   = "${local.upstream.platform_rg_id}/providers/Microsoft.Insights/scheduledQueryRules/${name}"
      name = name
      type = "microsoft.insights/scheduledqueryrules"
    }],
    [for name in keys(local.activity_log_alerts) : {
      id   = "${local.upstream.platform_rg_id}/providers/Microsoft.Insights/activityLogAlerts/${name}"
      name = name
      type = "microsoft.insights/activitylogalerts"
    }],
  )

  own_resource_ids = [for r in local.own_resources : lower(r.id)]
  unpinned_types   = ["microsoft.portal/dashboards", "microsoft.insights/workbooks"]

  discovered_resources = [
    for r in local.upstream.estate : { id = r.id, name = r.name, type = lower(r.type) }
    if !contains(local.unpinned_types, lower(r.type)) && !contains(local.own_resource_ids, lower(r.id))
  ]

  # The order of the pins: the data path and this stack's alerting, then what the SOAR resource group
  # holds. A type not listed goes last.
  pin_rank = {
    "microsoft.operationalinsights/workspaces"         = 10
    "microsoft.operationsmanagement/solutions"         = 11
    "microsoft.insights/datacollectionendpoints"       = 20
    "microsoft.insights/datacollectionrules"           = 21
    "microsoft.storage/storageaccounts"                = 30
    "microsoft.insights/privatelinkscopes"             = 40
    "microsoft.network/privateendpoints"               = 41
    "microsoft.insights/actiongroups"                  = 50
    "microsoft.insights/scheduledqueryrules"           = 51
    "microsoft.insights/activitylogalerts"             = 52
    "microsoft.logic/workflows"                        = 60
    "microsoft.managedidentity/userassignedidentities" = 70
    "microsoft.web/connections"                        = 71
  }

  pins_by_key = {
    for r in concat(local.own_resources, local.discovered_resources) :
    format("%02d-%s", lookup(local.pin_rank, r.type, 90), lower(r.id)) => r
  }

  pinned = [for k in sort(keys(local.pins_by_key)) : local.pins_by_key[k]]

  # Every pin is a resource tile, two columns by one row, that opens its resource.
  pin_metadata = {
    for r in local.pinned : lower(r.id) => {
      inputs = [{ name = "id", value = r.id }]
      type   = "Extension/HubsExtension/PartType/ResourcePart"
      asset  = { idInputName = "id" }
    }
  }

  # The estate section pins everything outside the SOAR resource group, nine tiles to a row.
  estate_pinned   = [for r in local.pinned : r if lower(split("/", r.id)[4]) != lower(local.soar_rg_name)]
  pins_per_row    = 9
  estate_pin_rows = ceil(length(local.estate_pinned) / local.pins_per_row)

  # The Logic Apps section pins the SOAR resource group: a row for each role, in the order an
  # incident meets them, led by a label four columns wide, with seven tiles to a row after it. A
  # Logic App's role is the first word of its name after the shared prefix; one with no role here
  # has a row of its own, and the identity and connections the Logic Apps sign in with close it.
  soar_roles = [
    { key = "dispatcher", title = "Dispatcher", subtitle = "Sentinel's one way in: decides what each incident needs" },
    { key = "responder", title = "Responders", subtitle = "One for each product: builds an incident's ticket" },
    { key = "skipped", title = "Skipped", subtitle = "Records an incident no ticket is raised for, by design" },
    { key = "ticket", title = "Ticket systems", subtitle = "One for each system: opens, notes and closes tickets" },
    { key = "sync", title = "Sync", subtitle = "Carries an incident's changes to its ticket" },
    { key = "watch", title = "Watch", subtitle = "Sends a new ticket's incident through again as its alerts and entities arrive" },
    { key = "sweep", title = "Sweep", subtitle = "Sends incidents left behind through again" },
    { key = "intake", title = "Intake", subtitle = "Raises a ticket for whatever posts to it: alerts, or any caller" },
    { key = "workflow", title = "Other Logic Apps", subtitle = "In the SOAR resource group, in no role above" },
    { key = "supporting", title = "Connections and identities", subtitle = "What the Logic Apps sign in with" },
  ]

  soar_pinned = [for r in local.pinned : r if lower(split("/", r.id)[4]) == lower(local.soar_rg_name)]

  soar_role_of = {
    for r in local.soar_pinned : lower(r.id) => (
      r.type != "microsoft.logic/workflows" ? "supporting" :
      try(regex("^(dispatcher|responder|skipped|ticket|sync|watch|sweep|intake)(?:-|$)", trimprefix(lower(r.name), local.workflow_name_prefix))[0], "workflow")
    )
  }

  soar_groups = [
    for role in local.soar_roles : merge(role, {
      pins = [for r in local.soar_pinned : r if local.soar_role_of[lower(r.id)] == role.key]
    })
  ]

  role_pins_per_row = 7

  role_label_metadata = {
    for role in local.soar_roles : role.key => {
      inputs = []
      type   = "Extension/HubsExtension/PartType/MarkdownPart"
      settings = {
        content = {
          content        = ""
          title          = role.title
          subtitle       = role.subtitle
          markdownSource = 1
        }
      }
    }
  }

  role_bands = flatten([
    for g in local.soar_groups : [
      for row in range(ceil(length(g.pins) / local.role_pins_per_row)) : {
        height = 1
        parts = concat(
          [for key in(row == 0 ? [g.key] : []) : { x = 0, w = 4, metadata = local.role_label_metadata[key] }],
          [
            for i, r in slice(g.pins, row * local.role_pins_per_row, min(length(g.pins), (row + 1) * local.role_pins_per_row)) :
            { x = 4 + i * 2, w = 2, metadata = local.pin_metadata[lower(r.id)] }
          ],
        )
      }
    ]
  ])

  # The Logic Apps in the order their section shows them, which the metric charts follow too.
  pinned_workflows = [for r in flatten([for g in local.soar_groups : g.pins]) : r if r.type == "microsoft.logic/workflows"]

  # Every pin, in the order the dashboard shows them.
  pinned_in_order = concat(local.estate_pinned, flatten([for g in local.soar_groups : g.pins]))

  # Every resource in the two resource groups, read from Azure Resource Graph each time the tile
  # loads, so it is never out of date: its state, whether it takes traffic from public networks,
  # whether access keys or local authentication are still on, and its identity. Workbooks are listed
  # by title.
  inventory_query = <<-KQL
    resources
    | where subscriptionId =~ '${local.subscription_id}'
    | where resourceGroup in~ ('${local.platform_rg_name}', '${local.soar_rg_name}')
    | extend Title = coalesce(tostring(properties.displayName), name)
    | extend State = iff(type =~ 'microsoft.logic/workflows', tostring(properties.state), tostring(properties.provisioningState))
    | extend PublicNetworkAccess = case(
        type =~ 'microsoft.operationalinsights/workspaces', strcat('Ingestion ', tostring(properties.publicNetworkAccessForIngestion), ', query ', tostring(properties.publicNetworkAccessForQuery)),
        type =~ 'microsoft.insights/datacollectionendpoints', tostring(properties.networkAcls.publicNetworkAccess),
        type =~ 'microsoft.storage/storageaccounts', strcat(tostring(properties.publicNetworkAccess), ', firewall default ', tostring(properties.networkAcls.defaultAction)),
        tostring(properties.publicNetworkAccess))
    | extend KeysOrLocalAuth = case(
        type =~ 'microsoft.storage/storageaccounts', iff(tobool(properties.allowSharedKeyAccess) == false, 'Off', 'On'),
        type =~ 'microsoft.operationalinsights/workspaces', iff(tobool(properties.features.disableLocalAuth) == true, 'Off', 'On'),
        '')
    | extend Identity = tostring(identity.type)
    | project id, Title, type, resourceGroup, location, State, PublicNetworkAccess, KeysOrLocalAuth, Identity
    | order by resourceGroup asc, type asc, Title asc
  KQL

  # In the ArgQueryGridTile form of the dashboards Microsoft publishes in its sql-server-samples
  # repository (azure-arc/dashboard).
  inventory_metadata = {
    inputs = [
      { name = "chartType", isOptional = true },
      { name = "isShared", isOptional = true },
      { name = "queryId", isOptional = true },
      { name = "formatResults", value = true, isOptional = true },
      { name = "partTitle", value = "Every resource in the estate", isOptional = true },
      { name = "queryScope", value = { scope = 0, values = [] }, isOptional = true },
      { name = "query", value = local.inventory_query, isOptional = true },
    ]
    type     = "Extension/HubsExtension/PartType/ArgQueryGridTile"
    settings = {}
    partHeader = {
      title    = "Every resource in the estate"
      subtitle = "Read live from Azure Resource Graph: state, public network access, access keys or local authentication, and identity"
    }
  }

  # Azure Monitor metric charts, in the MonitorChartPart form of the dashboard the Azure Developer CLI
  # templates deploy. They follow the dashboard's time range, 24 hours unless it is changed in the
  # portal. aggregationType is the portal's: 1 is the total, 7 the count. The data collection
  # endpoint has no metrics of its own; what is sent through it is counted on the rule.
  metric_charts = {
    dcr_rows = {
      title    = "Rows the data collection rule took in, dropped and could not transform"
      split_by = null
      metrics = [
        { id = local.upstream.dcr_id, namespace = "microsoft.insights/datacollectionrules", name = "RowsReceived_Count", aggregation = 1, label = "Rows received" },
        { id = local.upstream.dcr_id, namespace = "microsoft.insights/datacollectionrules", name = "RowsDropped_Count", aggregation = 1, label = "Rows dropped" },
        { id = local.upstream.dcr_id, namespace = "microsoft.insights/datacollectionrules", name = "TransformationErrors_Count", aggregation = 7, label = "Transformation errors" },
      ]
    }

    dcr_requests = {
      title    = "Requests to the data collection rule, by response code"
      split_by = "ResponseCode"
      metrics = [
        { id = local.upstream.dcr_id, namespace = "microsoft.insights/datacollectionrules", name = "ApiCallReceived_Count", aggregation = 7, label = "Requests" },
      ]
    }

    ledger_transactions = {
      title    = "Ledger table requests, by response type"
      split_by = "ResponseType"
      metrics = [
        { id = local.upstream.ledger_table_service_id, namespace = "microsoft.storage/storageaccounts/tableservices", name = "Transactions", aggregation = 1, label = "Requests" },
      ]
    }

    logic_app_runs_started = {
      title    = "Runs started, by Logic App"
      split_by = null
      metrics = [
        for w in local.pinned_workflows : { id = w.id, namespace = "microsoft.logic/workflows", name = "RunsStarted", aggregation = 1, label = trimprefix(w.name, local.workflow_name_prefix) }
      ]
    }

    logic_app_runs_failed = {
      title    = "Runs failed, by Logic App"
      split_by = null
      metrics = [
        for w in local.pinned_workflows : { id = w.id, namespace = "microsoft.logic/workflows", name = "RunsFailed", aggregation = 1, label = trimprefix(w.name, local.workflow_name_prefix) }
      ]
    }

    logic_app_billable = {
      title    = "Billable executions, by Logic App"
      split_by = null
      metrics = [
        for w in local.pinned_workflows : { id = w.id, namespace = "microsoft.logic/workflows", name = "TotalBillableExecutions", aggregation = 1, label = trimprefix(w.name, local.workflow_name_prefix) }
      ]
    }
  }

  metric_metadata = {
    for key, c in local.metric_charts : key => {
      inputs = [
        {
          name = "options"
          value = {
            chart = merge(
              {
                metrics = [
                  for m in c.metrics : {
                    resourceMetadata    = { id = m.id }
                    name                = m.name
                    aggregationType     = m.aggregation
                    namespace           = m.namespace
                    metricVisualization = { displayName = m.label }
                  }
                ]
                title     = c.title
                titleKind = 2
                visualization = {
                  chartType           = 2
                  legendVisualization = { isVisible = true, position = 2, hideSubtitle = false }
                  axisVisualization   = { x = { isVisible = true, axisType = 2 }, y = { isVisible = true, axisType = 1 } }
                }
              },
              [for d in compact([c.split_by]) : { grouping = { dimension = d, sort = 2, top = 10 } }]...
            )
          }
        },
        { name = "sharedTimeRange", isOptional = true },
      ]
      type     = "Extension/HubsExtension/PartType/MonitorChartPart"
      settings = {}
    }
  }

  # Log Analytics query tiles, in the LogsDashboardPart form of the dashboards Microsoft publishes in
  # its azure-quickstart-templates repository (machine-learning-workspace-monitoring-dashboard). Each
  # keeps its own time range.
  chart_tiles = {
    incidents_over_time = {
      title      = "Incidents received and tickets opened"
      query      = local.queries.incidents_over_time
      time_range = "P1D"
      chart      = "Line"
      y_axis     = { name = "Count", type = "long" }
    }

    decisions_over_time = {
      title      = "Decisions, and tickets by responder"
      query      = local.queries.decisions_over_time
      time_range = "P1D"
      chart      = "Line"
      y_axis     = { name = "Count", type = "long" }
    }

    ingestion_by_table = {
      title      = "Billable megabytes per day, by table"
      query      = local.queries.ingestion_by_table
      time_range = "P7D"
      chart      = "StackedColumn"
      y_axis     = { name = "MB", type = "real" }
    }
  }

  # The two open item tiles read the same span as their alerts, so the tile and the alert agree.
  grid_tiles = {
    incidents_without_ticket = {
      title      = "Incidents with no ticket"
      query      = local.queries.incidents_without_ticket
      time_range = var.open_item_lookback
    }

    unfinished_claims = {
      title      = "Claims that never finished"
      query      = local.queries.unfinished_claims
      time_range = var.open_item_lookback
    }

    time_to_ticket = {
      title      = "Minutes from incident to ticket, by responder"
      query      = local.queries.time_to_ticket
      time_range = "P7D"
    }

    failures = {
      title      = "Failures by Logic App"
      query      = local.queries.failures
      time_range = "P7D"
    }

    # A close the ticket system holds fails no run, so no alert fires for it: this tile is where it
    # shows. It reads 30 days, longer than the SOAR's sweep goes on asking, so a ticket nothing asks
    # about any more is still listed for someone to close.
    held_closes = {
      title      = "Closes a ticket system is holding"
      query      = local.queries.held_closes
      time_range = "P30D"
    }

    # A product that turns up here often is one no route names: worth a route, to a responder there is
    # or to one of its own.
    default_responder_products = {
      title      = "Incidents the default responder took, by product"
      query      = local.queries.default_responder_products
      time_range = "P30D"
    }

    # What is being left out on purpose, so that it is a choice someone can see and not a gap: the
    # products no ticket is raised for, and how many incidents that has been.
    skipped_by_design = {
      title      = "Incidents left without a ticket by design, by product"
      query      = local.queries.skipped_by_design
      time_range = "P30D"
    }

    logic_app_runs = {
      title      = "Runs by Logic App"
      query      = local.queries.logic_app_runs
      time_range = "P1D"
    }

    logic_app_failed_runs = {
      title      = "Logic App runs that failed"
      query      = local.queries.logic_app_failed_runs
      time_range = "P1D"
    }

    sentinel_health = {
      title      = "Sentinel automation that did not succeed"
      query      = local.queries.sentinel_health
      time_range = "P1D"
    }

    ledger_requests = {
      title      = "Ledger requests, by outcome"
      query      = local.queries.ledger_requests
      time_range = "P1D"
    }

    custom_tables = {
      title      = "Custom tables"
      query      = local.queries.custom_tables
      time_range = "P7D"
    }

    dcr_errors = {
      title      = "Rows the data collection rule refused"
      query      = local.queries.dcr_errors
      time_range = "P7D"
    }

    workspace_operations = {
      title      = "Workspace warnings and errors"
      query      = local.queries.workspace_operations
      time_range = "P7D"
    }

    incident_journey = {
      title      = "One incident's journey (edit the query)"
      query      = local.queries.incident_journey
      time_range = "P30D"
    }
  }

  chart_metadata = {
    for key, t in local.chart_tiles : key => {
      inputs = [
        { name = "resourceTypeMode", isOptional = true },
        { name = "ComponentId", isOptional = true },
        { name = "Scope", value = { resourceIds = [local.upstream.workspace_id] }, isOptional = true },
        { name = "PartId", value = uuidv5("url", "${local.dashboard_name}/${key}"), isOptional = true },
        { name = "Version", value = "2.0", isOptional = true },
        { name = "TimeRange", value = t.time_range, isOptional = true },
        { name = "DashboardId", isOptional = true },
        { name = "DraftRequestParameters", isOptional = true },
        { name = "Query", value = t.query, isOptional = true },
        { name = "ControlType", value = "FrameControlChart", isOptional = true },
        { name = "SpecificChart", value = t.chart, isOptional = true },
        { name = "PartTitle", value = t.title, isOptional = true },
        {
          name = "Dimensions"
          value = {
            xAxis       = { name = "TimeGenerated", type = "datetime" }
            yAxis       = [t.y_axis]
            splitBy     = [{ name = "Series", type = "string" }]
            aggregation = "Sum"
          }
          isOptional = true
        },
        { name = "LegendOptions", value = { isEnabled = true, position = "Bottom" }, isOptional = true },
        { name = "IsQueryContainTimeRange", value = false, isOptional = true },
      ]
      type = "Extension/Microsoft_OperationsManagementSuite_Workspace/PartType/LogsDashboardPart"
      settings = {
        content = {
          PartTitle               = t.title
          IsQueryContainTimeRange = false
        }
      }
    }
  }

  grid_metadata = {
    for key, t in local.grid_tiles : key => {
      inputs = [
        { name = "resourceTypeMode", isOptional = true },
        { name = "ComponentId", isOptional = true },
        { name = "Scope", value = { resourceIds = [local.upstream.workspace_id] }, isOptional = true },
        { name = "PartId", value = uuidv5("url", "${local.dashboard_name}/${key}"), isOptional = true },
        { name = "Version", value = "2.0", isOptional = true },
        { name = "TimeRange", value = t.time_range, isOptional = true },
        { name = "DashboardId", isOptional = true },
        { name = "DraftRequestParameters", isOptional = true },
        { name = "Query", value = t.query, isOptional = true },
        { name = "ControlType", value = "AnalyticsGrid", isOptional = true },
        { name = "SpecificChart", isOptional = true },
        { name = "PartTitle", value = t.title, isOptional = true },
        { name = "Dimensions", isOptional = true },
        { name = "LegendOptions", isOptional = true },
        { name = "IsQueryContainTimeRange", value = false, isOptional = true },
      ]
      type = "Extension/Microsoft_OperationsManagementSuite_Workspace/PartType/LogsDashboardPart"
      settings = {
        content = {
          PartTitle               = t.title
          IsQueryContainTimeRange = false
        }
      }
    }
  }

  header_metadata = {
    inputs = []
    type   = "Extension/HubsExtension/PartType/MarkdownPart"
    settings = {
      content = {
        content        = "The estate first: a tile for every resource in the platform resource group, as it was when this dashboard was last applied, and under them an inventory of both resource groups read live. Then the incidents; the Logic Apps, a row for each role in the order an incident meets them, with their runs; Microsoft Sentinel's automation and the ledger; and the data coming in. Every step an incident takes writes a row to SocIncidents_CL, keyed on its correlation id (the Microsoft Sentinel incident's resource name). A tile named for a problem should be empty. To follow one incident, open the journey tile's query at the foot, put a correlation id from any tile in place of the placeholder and run it; Terraform puts the placeholder back on its next apply."
        title          = "SOC health"
        subtitle       = local.env
        markdownSource = 1
      }
    }
  }

  sections = {
    estate = {
      title    = "Estate"
      subtitle = "The platform resource group, each tile opening its resource, and an inventory of both resource groups read live"
    }
    incidents = {
      title    = "Incidents"
      subtitle = "Each incident's way to a ticket, from SocIncidents_CL: the third and fourth tiles should be empty"
    }
    logic_apps = {
      title    = "Logic Apps"
      subtitle = "The SOAR resource group, a row for each role in the order an incident meets it, then the Logic Apps' runs"
    }
    automation = {
      title    = "Sentinel automation and the ledger"
      subtitle = "Whether Microsoft Sentinel reached the Logic Apps, and the ledger's requests by outcome"
    }
    data_in = {
      title    = "Data in"
      subtitle = "What reaches the workspace through the data collection endpoint and rule, and what the workspace takes in"
    }
  }

  section_metadata = {
    for key, s in local.sections : key => {
      inputs = []
      type   = "Extension/HubsExtension/PartType/MarkdownPart"
      settings = {
        content = {
          content        = ""
          title          = s.title
          subtitle       = s.subtitle
          markdownSource = 1
        }
      }
    }
  }

  # The grid is 18 columns wide and built in bands from the top. Each band's y is the sum of the
  # heights above it, so a band can grow (more pins, a row for each role once a SOAR stack exists)
  # without anything below it being renumbered by hand. The Logic App metric charts need the Logic
  # Apps' resource ids, so their band is left out until a SOAR stack has been applied.
  bands = concat(
    [
      { height = 2, parts = [{ x = 0, w = 18, metadata = local.header_metadata }] },
      { height = 1, parts = [{ x = 0, w = 18, metadata = local.section_metadata.estate }] },
    ],
    [
      for row in range(local.estate_pin_rows) : {
        height = 1
        parts = [
          for i, r in slice(local.estate_pinned, row * local.pins_per_row, min(length(local.estate_pinned), (row + 1) * local.pins_per_row)) :
          { x = i * 2, w = 2, metadata = local.pin_metadata[lower(r.id)] }
        ]
      }
    ],
    [
      { height = 5, parts = [{ x = 0, w = 18, metadata = local.inventory_metadata }] },
      { height = 1, parts = [{ x = 0, w = 18, metadata = local.section_metadata.incidents }] },
      {
        height = 4
        parts = [
          { x = 0, w = 9, metadata = local.chart_metadata.incidents_over_time },
          { x = 9, w = 9, metadata = local.chart_metadata.decisions_over_time },
        ]
      },
      {
        height = 4
        parts = [
          { x = 0, w = 9, metadata = local.grid_metadata.incidents_without_ticket },
          { x = 9, w = 9, metadata = local.grid_metadata.unfinished_claims },
        ]
      },
      {
        height = 4
        parts = [
          { x = 0, w = 9, metadata = local.grid_metadata.time_to_ticket },
          { x = 9, w = 9, metadata = local.grid_metadata.failures },
        ]
      },
      { height = 4, parts = [{ x = 0, w = 18, metadata = local.grid_metadata.held_closes }] },
      {
        height = 4
        parts = [
          { x = 0, w = 9, metadata = local.grid_metadata.default_responder_products },
          { x = 9, w = 9, metadata = local.grid_metadata.skipped_by_design },
        ]
      },
      { height = 1, parts = [{ x = 0, w = 18, metadata = local.section_metadata.logic_apps }] },
    ],
    local.role_bands,
    [
      {
        height = 4
        parts = [
          { x = 0, w = 9, metadata = local.grid_metadata.logic_app_runs },
          { x = 9, w = 9, metadata = local.grid_metadata.logic_app_failed_runs },
        ]
      },
    ],
    [
      for band in [{
        height = 4
        parts = [
          { x = 0, w = 6, metadata = local.metric_metadata.logic_app_runs_started },
          { x = 6, w = 6, metadata = local.metric_metadata.logic_app_runs_failed },
          { x = 12, w = 6, metadata = local.metric_metadata.logic_app_billable },
        ]
      }] : band if length(local.pinned_workflows) > 0
    ],
    [
      { height = 1, parts = [{ x = 0, w = 18, metadata = local.section_metadata.automation }] },
      {
        height = 4
        parts = [
          { x = 0, w = 6, metadata = local.grid_metadata.sentinel_health },
          { x = 6, w = 6, metadata = local.grid_metadata.ledger_requests },
          { x = 12, w = 6, metadata = local.metric_metadata.ledger_transactions },
        ]
      },
      { height = 1, parts = [{ x = 0, w = 18, metadata = local.section_metadata.data_in }] },
      {
        height = 4
        parts = [
          { x = 0, w = 6, metadata = local.metric_metadata.dcr_rows },
          { x = 6, w = 6, metadata = local.metric_metadata.dcr_requests },
          { x = 12, w = 6, metadata = local.chart_metadata.ingestion_by_table },
        ]
      },
      {
        height = 4
        parts = [
          { x = 0, w = 6, metadata = local.grid_metadata.custom_tables },
          { x = 6, w = 6, metadata = local.grid_metadata.dcr_errors },
          { x = 12, w = 6, metadata = local.grid_metadata.workspace_operations },
        ]
      },
      { height = 6, parts = [{ x = 0, w = 18, metadata = local.grid_metadata.incident_journey }] },
    ],
  )

  band_heights = [for b in local.bands : b.height]
  band_y       = [for i in range(length(local.bands)) : sum(concat([0], slice(local.band_heights, 0, i)))]

  dashboard_parts = flatten([
    for i, b in local.bands : [
      for p in b.parts : {
        position = { x = p.x, y = local.band_y[i], colSpan = p.w, rowSpan = b.height }
        metadata = p.metadata
      }
    ]
  ])
}

module "dashboard" {
  source  = "libre-devops/portal-dashboards/azapi"
  version = "~> 4.0"

  resource_group_id = local.upstream.platform_rg_id
  location          = var.location
  tags              = module.tags.tags

  dashboard_api_version = var.dashboard_api_version

  dashboards = {
    (local.dashboard_name) = {
      display_name = "SOC health (${local.env})"
      json = jsonencode({
        lenses = [{
          order = 0
          parts = local.dashboard_parts
        }]

        # The time range the metric charts follow, 24 hours, in UTC. The query tiles keep their own.
        metadata = {
          model = {
            timeRange = {
              value = { relative = { duration = 24, timeUnit = 1 } }
              type  = "MsPortalFx.Composition.Configuration.ValueTypes.TimeRange"
            }
            filters = {
              value = {
                MsPortalFx_TimeRange = {
                  model           = { format = "utc", granularity = "auto", relative = "24h" }
                  displayCache    = { name = "UTC Time", value = "Past 24 hours" }
                  filteredPartIds = []
                }
              }
            }
          }
        }
      })
    }
  }
}
