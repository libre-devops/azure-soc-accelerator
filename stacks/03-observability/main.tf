# The SOC's own health, watched from outside the Logic Apps: a portal dashboard over SocIncidents_CL,
# keyed on the correlation id, and Azure Monitor alerts that run in Azure Monitor rather than in a
# Logic App, so a broken Logic App cannot silence them. Every query names only tables, so the stack
# needs 01-platform's workspace and nothing from the SOAR stacks.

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
    grace_period     = "let GracePeriod = ${var.grace_period_minutes}m;"
    lookback         = "let Lookback = ${local.lookback_kql};"
    accounted_stages = "let AccountedStages = dynamic(${jsonencode(var.no_ticket_accounted_stages)});"
  }

  query_files = [
    "decisions-over-time",
    "failures",
    "incident-journey",
    "incidents-over-time",
    "incidents-without-ticket",
    "logic-app-failed-runs",
    "sentinel-health",
    "time-to-ticket",
    "unfinished-claims",
  ]

  queries = {
    for f in local.query_files : replace(f, "-", "_") => replace(replace(replace(
      file("${path.module}/queries/${f}.kql"),
      "/let GracePeriod = [^;]*;/", local.query_parameters.grace_period),
      "/let Lookback = [^;]*;/", local.query_parameters.lookback),
    "/let AccountedStages = [^;]*;/", local.query_parameters.accounted_stages)
  }
}

# One action group for every alert. With no address in alert_email_addresses it has no receiver: the
# alerts still fire and show in the portal, and the module's check warns at plan.
module "action_group" {
  source  = "libre-devops/monitor-action-group/azurerm"
  version = "~> 5.0"

  resource_group_id = local.upstream.platform_rg_id
  tags              = module.tags.tags

  action_groups = {
    (local.action_group_name) = {
      short_name = "soc-health"

      email_receivers = [
        for i, address in var.alert_email_addresses : {
          name          = "soc-health-email-${i + 1}"
          email_address = address
        }
      ]
    }
  }
}

locals {
  # open_items marks the two alerts about incidents still waiting: they read open_item_lookback rather
  # than the window, because an incident waits for longer than one evaluation. The other two count
  # events in the window.
  alert_rules = {
    (local.sqr_incident_without_ticket_name) = {
      display_name = "An incident has no ticket"
      description  = "An open Microsoft Sentinel incident older than the grace period has no opened row in SocIncidents_CL: the automation dropped it or has not finished. The incidents-without-ticket query names each one."
      severity     = 1
      enabled      = var.alert_incident_without_ticket_enabled
      query        = local.queries.incidents_without_ticket
      open_items   = true
    }

    (local.sqr_unfinished_claim_name) = {
      display_name = "A claim never finished"
      description  = "An incident's latest SocIncidents_CL row is claimed or dispatched and older than the grace period: a run stopped part way. The unfinished-claims query names each one."
      severity     = 2
      enabled      = var.alert_unfinished_claim_enabled
      query        = local.queries.unfinished_claims
      open_items   = true
    }

    (local.sqr_logic_app_run_failed_name) = {
      display_name = "A Logic App run failed"
      description  = "A Logic App run ended Failed, TimedOut or Aborted, from the Logic Apps' own runtime diagnostics. The client tracking id on each run is the incident's correlation id."
      severity     = 2
      enabled      = var.alert_logic_app_run_failed_enabled
      query        = local.queries.logic_app_failed_runs
      open_items   = false
    }

    (local.sqr_sentinel_health_name) = {
      display_name = "Sentinel could not run a playbook or rule"
      description  = "SentinelHealth recorded an automation rule run or a playbook trigger that did not succeed, so the automation may never have started for an incident."
      severity     = 1
      enabled      = var.alert_sentinel_health_enabled
      query        = local.queries.sentinel_health
      open_items   = false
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

      evaluation_frequency = var.alert_evaluation_frequency
      window_duration      = var.alert_window_duration

      # Each query returns one row per incident, run or health event that needs a look, so any row
      # at all fires the alert.
      criteria = {
        query                   = rule.query
        operator                = "GreaterThan"
        threshold               = 0
        time_aggregation_method = "Count"
      }

      action_group_ids = [module.action_group.ids[local.action_group_name]]

      identity = { type = "SystemAssigned" }

      # Every alert resolves itself once its query returns nothing, so a condition that lasts several
      # evaluations, or an event a wide window reads more than once, raises one alert rather than one
      # per evaluation.
      auto_mitigation_enabled   = true
      query_time_range_override = rule.open_items ? var.open_item_lookback : null
    }
  }
}

# Log Analytics Reader on the workspace lets each rule's identity run its query. The identities are
# new, so the directory check is skipped rather than failing on replication lag.
module "alert_rule_reader" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = {
    alert_rules_read_workspace = {
      scope                            = local.upstream.workspace_id
      principal_ids                    = [for name in keys(local.alert_rules) : module.alerts.scheduled_query_alert_identities[name].principal_id]
      role_names                       = ["Log Analytics Reader"]
      principal_type                   = "ServicePrincipal"
      skip_service_principal_aad_check = true
      description                      = "Lets the SOC health alert rules query the Microsoft Sentinel workspace."
    }
  }
}

locals {
  # Log Analytics query tiles, in the LogsDashboardPart form of the dashboards Microsoft publishes in
  # its azure-quickstart-templates repository (machine-learning-workspace-monitoring-dashboard). The
  # grid is 18 columns wide: a Markdown header, then two tiles of 9 to a row, then the journey tile
  # across the whole width.
  chart_tiles = {
    incidents_over_time = {
      title      = "Incidents received and tickets opened"
      query      = local.queries.incidents_over_time
      time_range = "P1D"
      position   = { x = 0, y = 2, colSpan = 9, rowSpan = 4 }
    }

    decisions_over_time = {
      title      = "Decisions, and tickets by responder"
      query      = local.queries.decisions_over_time
      time_range = "P1D"
      position   = { x = 9, y = 2, colSpan = 9, rowSpan = 4 }
    }
  }

  # The two open item tiles read the same span as their alerts, so the tile and the alert agree.
  grid_tiles = {
    incidents_without_ticket = {
      title      = "Incidents with no ticket"
      query      = local.queries.incidents_without_ticket
      time_range = var.open_item_lookback
      position   = { x = 0, y = 6, colSpan = 9, rowSpan = 4 }
    }

    unfinished_claims = {
      title      = "Claims that never finished"
      query      = local.queries.unfinished_claims
      time_range = var.open_item_lookback
      position   = { x = 9, y = 6, colSpan = 9, rowSpan = 4 }
    }

    time_to_ticket = {
      title      = "Minutes from incident to ticket, by responder"
      query      = local.queries.time_to_ticket
      time_range = "P7D"
      position   = { x = 0, y = 10, colSpan = 9, rowSpan = 4 }
    }

    failures = {
      title      = "Failures by Logic App"
      query      = local.queries.failures
      time_range = "P7D"
      position   = { x = 9, y = 10, colSpan = 9, rowSpan = 4 }
    }

    logic_app_failed_runs = {
      title      = "Logic App runs that failed"
      query      = local.queries.logic_app_failed_runs
      time_range = "P1D"
      position   = { x = 0, y = 14, colSpan = 9, rowSpan = 4 }
    }

    sentinel_health = {
      title      = "Sentinel automation that did not succeed"
      query      = local.queries.sentinel_health
      time_range = "P1D"
      position   = { x = 9, y = 14, colSpan = 9, rowSpan = 4 }
    }

    incident_journey = {
      title      = "One incident's journey (edit the query)"
      query      = local.queries.incident_journey
      time_range = "P30D"
      position   = { x = 0, y = 18, colSpan = 18, rowSpan = 6 }
    }
  }

  header_part = {
    position = { x = 0, y = 0, colSpan = 18, rowSpan = 2 }
    metadata = {
      inputs = []
      type   = "Extension/HubsExtension/PartType/MarkdownPart"
      settings = {
        content = {
          content        = "Every step an incident takes writes a row to SocIncidents_CL, keyed on its correlation id (the Microsoft Sentinel incident's resource name). The top row is volume. The middle rows are work that is stuck or failing, and each should be empty. To follow one incident, open the journey tile's query, put a correlation id from any tile in place of the placeholder and run it. Terraform puts the placeholder back on its next apply."
          title          = "SOC health"
          subtitle       = local.env
          markdownSource = 1
        }
      }
    }
  }

  chart_parts = [
    for key, t in local.chart_tiles : {
      position = t.position
      metadata = {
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
          { name = "SpecificChart", value = "Line", isOptional = true },
          { name = "PartTitle", value = t.title, isOptional = true },
          {
            name = "Dimensions"
            value = {
              xAxis       = { name = "TimeGenerated", type = "datetime" }
              yAxis       = [{ name = "Count", type = "long" }]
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
  ]

  grid_parts = [
    for key, t in local.grid_tiles : {
      position = t.position
      metadata = {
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
  ]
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
          parts = concat([local.header_part], local.chart_parts, local.grid_parts)
        }]
        metadata = { model = {} }
      })
    }
  }
}
