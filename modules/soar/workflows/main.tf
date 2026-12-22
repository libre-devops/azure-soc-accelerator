# The SOAR's Logic App definitions, rendered. This module creates nothing: it takes names, ids and
# settings and gives back each workflow whole, ready for the workflow module to deploy. Keeping it
# apart from the stack means the same render runs offline with made-up values (see render/), so the
# definitions that are checked are the definitions that deploy.

locals {
  # The ticket systems this deployment has settings for. Each one gets its own ticket Logic App, and
  # nothing is worked out for a system that has none.
  ticket_settings = merge(
    { for s in var.servicenow[*] : "servicenow" => s },
    { for s in var.jira[*] : "jira" => s },
  )

  names = {
    dispatcher = "${var.name_prefix}-dispatcher"
    intake     = "${var.name_prefix}-intake"
    skipped    = "${var.name_prefix}-skipped"
    sync       = "${var.name_prefix}-sync"
    sweep      = "${var.name_prefix}-sweep"
    watch      = "${var.name_prefix}-watch"
    responders = { for k in keys(var.responders) : k => "${var.name_prefix}-responder-${k}" }
    tickets    = { for k in keys(local.ticket_settings) : k => "${var.name_prefix}-ticket-${k}" }
  }

  # A call from one Logic App to another names its target by resource id, and the platform checks
  # the target exists when the caller is deployed. The ids are built here and never read from the
  # deployed workflows, which would make the workflows depend on one another in a circle.
  workflow_id_prefix = "${var.resource_group_id}/providers/Microsoft.Logic/workflows"
  ids = {
    dispatcher = "${local.workflow_id_prefix}/${local.names.dispatcher}"
    intake     = "${local.workflow_id_prefix}/${local.names.intake}"
    skipped    = "${local.workflow_id_prefix}/${local.names.skipped}"
    sync       = "${local.workflow_id_prefix}/${local.names.sync}"
    responders = { for k, n in local.names.responders : k => "${local.workflow_id_prefix}/${n}" }
    tickets    = { for k, n in local.names.tickets : k => "${local.workflow_id_prefix}/${n}" }
  }

  # Routes in the order the dispatcher tries them: lowest priority number first, the key breaking a tie.
  # Product names are lower-cased here and in the dispatcher, so matching ignores case.
  route_order = sort([for k, h in var.responders : format("%04d/%s", h.priority, k) if length(h.products) > 0])
  routes = [
    for entry in local.route_order : {
      responder = split("/", entry)[1]
      products  = [for p in var.responders[split("/", entry)[1]].products : lower(p)]
    }
  ]

  # The products no ticket is raised for, lower-cased as the routes' are. An incident is left without
  # a ticket only when every one of its products is here (see the dispatcher), so a product can be
  # named here and in a route: the route still takes an incident that holds it beside another
  # product's alert.
  skipped_products = sort(distinct([for p in var.skipped.products : lower(trimspace(p))]))

  # Each responder's enrichment fragment: the one it names, else the one named after it, else default.
  enrich = {
    for k, h in var.responders : k => coalesce(
      h.enrich,
      fileexists("${path.module}/templates/enrich/${k}.json") ? k : "default"
    )
  }

  # Every action that calls another service is named HTTP_-_... or Workflow_-_.... The failure exit
  # lists how each of them ended, and that list is found here from the rendered definition, so a
  # call added to a template is covered without touching the failure exit.
  call_pattern = "\"((?:HTTP|Workflow)_-_[^\"]+)\":\\s*\\{"
  no_failure   = { failure_actions = "    \"Placeholder\": {}" }

  common_parameters = {
    ledger_table_url     = { type = "String", value = var.ledger_table_url }
    logs_ingestion_uri   = { type = "String", value = var.logs_ingestion_uri }
    sentinel_api_version = { type = "String", value = var.sentinel_api_version }
    storage_api_version  = { type = "String", value = var.storage_api_version }
  }

  # Only another Logic App in this subscription's region may call these triggers: an empty list of
  # caller addresses is how the platform spells that.
  called_by_logic_apps_only = { trigger = { allowed_ips = [] } }

  # The alerts and entities a ticket has been told of. A responder records their keys on the ledger
  # when it raises a ticket, and sync when it tells one, so both take the steps that key them from
  # this one file and can never key an alert or an entity differently. Each list keeps at most
  # told_limit keys: a key is at most 100 characters, so a full list is about 20,000 characters,
  # well inside the 64 KiB (32,768 characters) a table property holds.
  told_fragment = "${path.module}/templates/fragments/alerts-and-entities.json.tftpl"
  told_limit    = 200

  # The comment a responder leaves on an incident to name its ticket takes its id from the
  # incident's own, with these eight characters in place of the first eight, as each workflow's
  # failure comment does with a prefix of its own (000000f1 to f4). Recording the ticket a second
  # time then rewrites that comment instead of adding another. The comment skipped leaves, that no
  # ticket is raised, has the same id, so an incident carries one or the other and never both.
  ticket_comment_prefix = "000000c1"
}

# Dispatcher --------------------------------------------------------------------------------------

locals {
  dispatcher_template = "${path.module}/templates/dispatcher.json.tftpl"
  dispatcher_tokens = {
    responders                    = [for k in sort(keys(var.responders)) : { key = k, workflow_id = local.ids.responders[k] }]
    default_responder_workflow_id = local.ids.responders[var.default_responder]
    skipped_workflow_id           = local.ids.skipped
    sync_workflow_id              = local.ids.sync
  }
  dispatcher_calls = distinct(flatten(regexall(local.call_pattern, templatefile(local.dispatcher_template, merge(local.dispatcher_tokens, local.no_failure)))))
  dispatcher_definition = templatefile(local.dispatcher_template, merge(local.dispatcher_tokens, {
    failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
      scope          = "Scope_-_Dispatcher"
      calls          = local.dispatcher_calls
      incident       = "triggerBody()?['object']"
      decision       = "first(split(coalesce(actions('Compose_-_Decision_code')?['outputs'], ''), ':'))"
      responder      = "''"
      confidential   = null
      comment_prefix = "000000f1"
      terminate_code = "DispatcherFailed"
    })
  }))
}

# Responders --------------------------------------------------------------------------------------

locals {
  # The ticket system each responder raises its tickets in: its destination's when it names one,
  # since a destination is a place in one system, and otherwise the one new tickets go to.
  responder_systems = {
    for k, h in var.responders : k => h.destination == null ? var.ticket_system : var.ticket_destinations[h.destination].system
  }

  responder_template = "${path.module}/templates/responder.json.tftpl"
  responder_tokens = {
    for k in keys(var.responders) : k => {
      enrich_actions     = trimspace(file("${path.module}/templates/enrich/${local.enrich[k]}.json"))
      ticket_workflow_id = local.ids.tickets[local.responder_systems[k]]
      told_actions       = templatefile(local.told_fragment, { run_after = "Filter_-_Sections_with_lines" })
      told_limit         = local.told_limit

      ticket_comment_prefix = local.ticket_comment_prefix
    }
  }
  responder_calls = {
    for k, tokens in local.responder_tokens : k => distinct(flatten(regexall(local.call_pattern, templatefile(local.responder_template, merge(tokens, local.no_failure)))))
  }
  responder_definitions = {
    for k, tokens in local.responder_tokens : k => templatefile(local.responder_template, merge(tokens, {
      failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
        scope          = "Scope_-_Responder"
        calls          = local.responder_calls[k]
        incident       = "triggerBody()?['incident']"
        decision       = "triggerBody()?['decision']"
        responder      = "parameters('responder')"
        confidential   = "parameters('confidential')"
        comment_prefix = "000000f2"
        terminate_code = "ResponderFailed"
      })
    }))
  }
}

# Skipped -----------------------------------------------------------------------------------------

locals {
  # The Logic App the dispatcher hands an incident to when no ticket is raised for it, by design. It
  # is called as a responder is and takes the claim the same way, and it writes its comment under the
  # id a responder's ticket comment has, so a ticket raised for the incident later replaces it.
  skipped_template = "${path.module}/templates/skipped.json.tftpl"
  skipped_tokens = {
    ticket_comment_prefix = local.ticket_comment_prefix
  }
  skipped_calls = distinct(flatten(regexall(local.call_pattern, templatefile(local.skipped_template, merge(local.skipped_tokens, local.no_failure)))))
  skipped_definition = templatefile(local.skipped_template, merge(local.skipped_tokens, {
    failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
      scope          = "Scope_-_Skipped"
      calls          = local.skipped_calls
      incident       = "triggerBody()?['incident']"
      decision       = "triggerBody()?['decision']"
      responder      = "'skipped'"
      confidential   = "coalesce(actions('Compose_-_Confidential')?['outputs'], false)"
      comment_prefix = "000000f4"
      terminate_code = "SkippedFailed"
    })
  }))
}

# Sync --------------------------------------------------------------------------------------------

locals {
  # Sync takes an incident's ledger row for itself before it compares or tells anything. These are
  # how long it holds the row, how often a run that finds it held looks again, and how many times it
  # looks: a little longer than the lease lasts, so a waiting run always outlasts a lease whose
  # holder ended without finishing. Ten minutes is far longer than a run takes (seconds), so a
  # lease is never taken from a run that is still working.
  sync_lease_minutes      = 10
  sync_lease_wait_seconds = 10
  sync_lease_turns        = floor((local.sync_lease_minutes * 60) / local.sync_lease_wait_seconds) + 15

  # The responders marked confidential, and the products they take in small letters. Sync keeps the
  # detail of an alert from one of these products off a ticket that none of these responders raised,
  # and the dispatcher, the responders, skipped and sync say in a row's Confidential column when the
  # incident is one of theirs.
  confidential_responders = sort([for k, h in var.responders : k if h.confidential])
  confidential_products   = sort(distinct(flatten([for k, h in var.responders : [for p in h.products : lower(p)] if h.confidential])))

  # The last words of the note a ticket is given when its ticket system will not close it. The
  # sweep is what asks again, for as long as it reads the incident, so the note only says so when
  # the sweep runs.
  sync_held_closing_words = join("", [
    "The ticket stays open until someone closes it here.",
    var.sweep.enabled ? " The close is also asked for again from time to time over the next ${var.sweep.lookback_days == 1 ? "day" : "${var.sweep.lookback_days} days"}, and goes through once nothing holds the ticket open." : "",
  ])

  sync_template = "${path.module}/templates/sync.json.tftpl"
  sync_tokens = {
    ticket_systems     = [for k in sort(keys(local.ids.tickets)) : { key = k, workflow_id = local.ids.tickets[k] }]
    told_actions       = templatefile(local.told_fragment, { run_after = "Select_-_Change_lines" })
    told_limit         = local.told_limit
    lease_minutes      = local.sync_lease_minutes
    lease_wait_seconds = local.sync_lease_wait_seconds
    lease_turns        = local.sync_lease_turns
    held_closing_words = local.sync_held_closing_words
  }
  # The calls inside the loop that takes the lease are left out of the calls the failure exit reads,
  # as the sweep and watch leave theirs out: read from outside a loop a step gives one turn of it,
  # not all of them. The loop hands a refusal on in words instead, which the exit reports.
  sync_calls = [
    for call in distinct(flatten(regexall(local.call_pattern, templatefile(local.sync_template, merge(local.sync_tokens, local.no_failure))))) :
    call if !contains(["HTTP_-_Read_ledger_row", "HTTP_-_Take_sync_lease", "HTTP_-_Confirm_sync_lease"], call)
  ]
  sync_definition = templatefile(local.sync_template, merge(local.sync_tokens, {
    failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
      scope          = "Scope_-_Sync"
      calls          = local.sync_calls
      incident       = "triggerBody()?['incident']"
      decision       = "triggerBody()?['decision']"
      responder      = "'sync'"
      confidential   = "coalesce(actions('Compose_-_Confidential')?['outputs'], false)"
      comment_prefix = "000000f3"
      terminate_code = "SyncFailed"
    })
  }))
}

# The ticket Logic Apps ---------------------------------------------------------------------------

locals {
  # One template per ticket system, templates/ticket-<system>.json.tftpl. The identity and the
  # audience are written into the definition, not passed as parameters: an action's authentication
  # cannot read a workflow parameter.
  ticket_templates = { for k in keys(local.ticket_settings) : k => "${path.module}/templates/ticket-${k}.json.tftpl" }

  # Each named destination, resolved for the ticket Logic App of its system to everything it needs:
  # that system's own settings, with the place the destination names and any setting it gives
  # instead. A ticket that names no destination takes the system's own settings, as before.
  servicenow_destinations = {
    for name, d in var.ticket_destinations : name => {
      table          = d.table
      field_defaults = d.field_defaults != null ? d.field_defaults : var.servicenow.field_defaults
      severity_field = d.severity_field != null ? d.severity_field : var.servicenow.severity_field
      severity_map   = d.severity_map != null ? d.severity_map : var.servicenow.severity_map
      close_fields   = d.close_fields != null ? d.close_fields : var.servicenow.close_fields
      reopen_fields  = d.reopen_fields != null ? d.reopen_fields : var.servicenow.reopen_fields
    } if d.system == "servicenow" && var.servicenow != null
  }
  jira_destinations = {
    for name, d in var.ticket_destinations : name => {
      project         = d.project
      issueType       = d.issue_type != null ? d.issue_type : var.jira.issue_type
      priorityMap     = d.priority_map != null ? d.priority_map : var.jira.priority_map
      labels          = d.labels != null ? d.labels : var.jira.labels
      closeStatus     = d.close_status != null ? d.close_status : var.jira.close_status
      reopenStatus    = d.reopen_status != null ? d.reopen_status : var.jira.reopen_status
      closeResolution = d.close_resolution != null ? d.close_resolution : var.jira.close_resolution
    } if d.system == "jira" && var.jira != null
  }
  # What the Forge app answers when it will not carry out a request, passed to the caller as it is:
  # the same steps after the call that is asked once (whatever may create an issue) and after the
  # call that may be asked again, so they are written once. Jira's template alone uses them:
  # ServiceNow has no app in between, and its template makes its own checks.
  app_refusal_fragment = "${path.module}/templates/fragments/app-refusal.json.tftpl"
  ticket_tokens = { for k, s in local.ticket_settings : k => {
    identity_id          = s.identity_id
    audience             = s.audience
    once_refusal_actions = templatefile(local.app_refusal_fragment, { call = "HTTP_-_Ask_once", step = "Asked_once" })
    tell_refusal_actions = indent(2, templatefile(local.app_refusal_fragment, { call = "HTTP_-_Tell_ticket", step = "Tell" }))
  } }
  ticket_calls = {
    for k, tokens in local.ticket_tokens : k => distinct(flatten(regexall(local.call_pattern, templatefile(local.ticket_templates[k], merge(tokens, local.no_failure)))))
  }
  ticket_definitions = {
    for k, tokens in local.ticket_tokens : k => templatefile(local.ticket_templates[k], merge(tokens, {
      failure_actions = templatefile("${path.module}/templates/fragments/failure-response.json.tftpl", {
        scope          = "Scope_-_Ticket"
        calls          = local.ticket_calls[k]
        terminate_code = "TicketFailed"
      })
    }))
  }
}

# Intake ------------------------------------------------------------------------------------------

locals {
  # The severity a ticket takes for each of an Azure Monitor alert's own: Sev0 is critical, Sev4
  # verbose.
  alert_severity_map = { Sev0 = "High", Sev1 = "High", Sev2 = "Medium", Sev3 = "Low", Sev4 = "Informational" }

  # How intake asks a ticket Logic App again when an alert's open fails. A responder never
  # asks again, because it holds a claim that must not outlast its time, and the sweep takes its
  # incident up later. Intake holds no claim and nothing drives an alert through again, so it asks
  # again itself: twice more, ten minutes apart. The wait is what makes a second open safe. A ticket
  # Logic App gives up on an open within about 8 minutes, so the try before has ended whatever became
  # of it, and Jira's search, which trails a new issue by a moment, has caught up: the lookup finds a
  # ticket the earlier try made. It is the same ten minutes claim_stale_minutes can be no shorter
  # than, for the same reason.
  intake_alert_tries = {
    count   = 2
    minutes = 10
  }

  intake_template = "${path.module}/templates/intake.json.tftpl"
  intake_tokens = {
    ticket_systems = [for k in sort(keys(local.ids.tickets)) : {
      key         = k
      workflow_id = local.ids.tickets[k]
    }]
    alert_tries = local.intake_alert_tries
  }
  intake_calls = distinct(flatten(regexall(local.call_pattern, templatefile(local.intake_template, merge(local.intake_tokens, local.no_failure)))))

  # Intake has no incident: its failure exit writes no row and comments on nothing, and a failed run
  # is its record.
  intake_definition = templatefile(local.intake_template, merge(local.intake_tokens, {
    failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
      scope          = "Scope_-_Intake"
      calls          = local.intake_calls
      incident       = null
      decision       = null
      responder      = null
      confidential   = null
      comment_prefix = null
      terminate_code = "IntakeFailed"
    })
  }))
}

# Sweep -------------------------------------------------------------------------------------------

locals {
  # The query file runs as it stands, with its own defaults in four let lines. Those lines are
  # swapped here for the deployment's values.
  sweep_query_file = file("${path.module}/queries/sweep.kql")
  sweep_query = replace(replace(replace(replace(local.sweep_query_file,
    "/let Lookback = [^;]+;/", "let Lookback = ${var.sweep.lookback_days}d;"),
    "/let Grace = [^;]+;/", "let Grace = ${var.sweep.grace_minutes}m;"),
    "/let Batch = [^;]+;/", "let Batch = ${var.sweep.batch_size};"),
  "/let RetryCap = [^;]+;/", "let RetryCap = ${var.sweep.retry_cap_minutes}m;")

  sweep_definition = templatefile("${path.module}/templates/sweep.json.tftpl", {
    interval_minutes = var.sweep.interval_minutes
    start_time       = var.sweep.start_time
    sync_workflow_id = local.ids.sync
  })
}

# Watch -------------------------------------------------------------------------------------------

locals {
  # The query file runs as it stands, with its own defaults in four let lines, which are swapped here
  # for the deployment's values. Anchor is half an interval before the timer's start, so each run
  # falls in the middle of the window of time the query reads it as (see the query). Lookback is the
  # longest offset and one interval, with an hour more for a row slow to reach the workspace.
  watch_query_file = file("${path.module}/queries/watch.kql")
  watch_anchor     = timeadd(var.watch.start_time, "-${var.watch.interval_minutes * 30}s")
  watch_lookback   = max(var.watch.offsets_minutes...) + var.watch.interval_minutes + 60
  watch_query = replace(replace(replace(replace(local.watch_query_file,
    "/let Offsets = [^;]+;/", "let Offsets = dynamic([${join(", ", var.watch.offsets_minutes)}]);"),
    "/let Interval = [^;]+;/", "let Interval = ${var.watch.interval_minutes}m;"),
    "/let Anchor = [^;]+;/", "let Anchor = datetime(${local.watch_anchor});"),
  "/let Lookback = [^;]+;/", "let Lookback = ${local.watch_lookback}m;")

  watch_template = "${path.module}/templates/watch.json.tftpl"
  watch_tokens = {
    interval_minutes = var.watch.interval_minutes
    start_time       = var.watch.start_time
  }
  # The call inside the loop is left out of the calls the failure exit reads, as the sweep leaves it
  # out: read from outside its loop it would give one run of the loop, not all of them. A run that
  # fails there fails the loop, which the exit names from the scope's own result instead.
  watch_calls = [
    for call in distinct(flatten(regexall(local.call_pattern, templatefile(local.watch_template, merge(local.watch_tokens, local.no_failure))))) :
    call if call != "HTTP_-_Run_dispatcher"
  ]

  # Watch has no one incident: like intake's, its failure exit writes no row and comments on nothing,
  # and a failed run is its record, which 03-observability alerts on.
  watch_definition = templatefile(local.watch_template, merge(local.watch_tokens, {
    failure_actions = templatefile("${path.module}/templates/fragments/failure.json.tftpl", {
      scope          = "Scope_-_Watch"
      calls          = local.watch_calls
      incident       = null
      decision       = null
      responder      = null
      confidential   = null
      comment_prefix = null
      terminate_code = "WatchFailed"
    })
  }))
}

# Everything, in the form the workflow module takes -------------------------------------------------

locals {
  workflows = merge(
    {
      (local.names.dispatcher) = {
        title      = "Microsoft Sentinel incident - the one way in: decides from the ledger what an incident needs and hands it on"
        definition = local.dispatcher_definition
        # The dispatcher calls the responders, skipped and sync, and the first and last of those call the
        # ticket Logic App, so it deploys last.
        deploy_tier = 2
        parameters = merge(local.common_parameters, {
          claim_stale_minutes     = { type = "Int", value = tostring(var.claim_stale_minutes) }
          confidential_responders = { type = "Array", value = jsonencode(local.confidential_responders) }
          default_responder       = { type = "String", value = var.default_responder }
          routes                  = { type = "Array", value = jsonencode(local.routes) }
          skipped_products        = { type = "Array", value = jsonencode(local.skipped_products) }
        })
        connections = {
          azuresentinel = {
            connection_id         = var.sentinel_connection.connection_id
            connection_name       = var.sentinel_connection.connection_name
            managed_api_id        = var.sentinel_connection.managed_api_id
            managed_identity_auth = true
          }
        }
        access_control = length(var.dispatcher_allowed_caller_ips) > 0 ? { trigger = { allowed_ips = var.dispatcher_allowed_caller_ips } } : null
      }

      (local.names.intake) = {
        title      = "Request - intake: raises tickets for Azure Monitor alerts and for callers outside the SOAR, where a named destination says"
        definition = local.intake_definition
        # Intake calls the ticket Logic Apps, so it deploys after them.
        deploy_tier = 1
        # It calls nothing but the ticket Logic Apps, which needs no identity, so it has none: it can
        # hold no Azure role, read no ledger and write no row.
        identity = { type = "None" }
        parameters = {
          destinations  = { type = "Object", value = jsonencode({ for name, d in var.ticket_destinations : name => d.system }) }
          severity_map  = { type = "Object", value = jsonencode(local.alert_severity_map) }
          ticket_system = { type = "String", value = var.ticket_system }
        }
        access_control = length(var.intake_allowed_caller_ips) > 0 ? { trigger = { allowed_ips = var.intake_allowed_caller_ips } } : null
      }

      (local.names.skipped) = {
        title       = "Request - skipped: records that no ticket is raised for an incident, by design, and why"
        definition  = local.skipped_definition
        deploy_tier = 1
        parameters = merge(local.common_parameters, {
          confidential_products = { type = "Array", value = jsonencode(local.confidential_products) }
        })
        access_control = local.called_by_logic_apps_only
      }

      (local.names.sync) = {
        title       = "Request - sync: tells an incident's ticket what changed, and closes or reopens it"
        definition  = local.sync_definition
        deploy_tier = 1
        parameters = merge(local.common_parameters, {
          confidential_products   = { type = "Array", value = jsonencode(local.confidential_products) }
          confidential_responders = { type = "Array", value = jsonencode(local.confidential_responders) }
          tenant_id               = { type = "String", value = var.tenant_id }
        })
        access_control = local.called_by_logic_apps_only
      }

      (local.names.sweep) = {
        title      = "Recurrence - sweep: drives incidents whose ticket is missing or out of step through the dispatcher again, and hands a deleted incident to sync"
        definition = local.sweep_definition
        enabled    = var.sweep.enabled
        # The sweep calls sync, for an incident someone deleted, so it deploys after it.
        deploy_tier = 2
        parameters = {
          dispatcher_workflow_id = { type = "String", value = local.ids.dispatcher }
          logs_ingestion_uri     = { type = "String", value = var.logs_ingestion_uri }
          query                  = { type = "String", value = local.sweep_query }
          query_uri              = { type = "String", value = "https://api.loganalytics.io/v1/workspaces/${var.workspace_guid}/query" }
          sentinel_api_version   = { type = "String", value = var.sentinel_api_version }
          tenant_id              = { type = "String", value = var.tenant_id }
          workspace_arm_id       = { type = "String", value = var.workspace_arm_id }
          workspace_id           = { type = "String", value = var.workspace_guid }
        }
      }

      (local.names.watch) = {
        title       = "Recurrence - watch: runs a new ticket's incident through the dispatcher again, so sync can name the alerts and entities that arrive after it opened"
        definition  = local.watch_definition
        enabled     = var.watch.enabled
        deploy_tier = 0
        parameters = {
          dispatcher_workflow_id = { type = "String", value = local.ids.dispatcher }
          query                  = { type = "String", value = local.watch_query }
          query_uri              = { type = "String", value = "https://api.loganalytics.io/v1/workspaces/${var.workspace_guid}/query" }
          sentinel_api_version   = { type = "String", value = var.sentinel_api_version }
          tenant_id              = { type = "String", value = var.tenant_id }
          workspace_arm_id       = { type = "String", value = var.workspace_arm_id }
        }
      }
    },
    # A ticket Logic App signs in as a user assigned identity, the only workflows that do: the ticket
    # system is told which identity may call it, and a workflow's own identity would change every
    # time the workflow is recreated.
    {
      for s in var.servicenow[*] : local.names.tickets["servicenow"] => {
        title       = "Request - ticket (ServiceNow): opens, notes, closes and reopens tickets through the Table API"
        definition  = local.ticket_definitions["servicenow"]
        deploy_tier = 0
        identity    = { type = "UserAssigned", identity_ids = [s.identity_id] }
        # Destinations are given only when there are some: the definition's own default is none.
        parameters = merge({
          close_fields     = { type = "Object", value = jsonencode(s.close_fields) }
          close_note_field = { type = "String", value = s.close_note_field }
          field_defaults   = { type = "Object", value = jsonencode(s.field_defaults) }
          instance_url     = { type = "String", value = s.instance_url }
          note_field       = { type = "String", value = s.note_field }
          reopen_fields    = { type = "Object", value = jsonencode(s.reopen_fields) }
          severity_field   = { type = "String", value = s.severity_field }
          severity_map     = { type = "Object", value = jsonencode(s.severity_map) }
          table            = { type = "String", value = s.table }
          }, length(local.servicenow_destinations) > 0 ? {
          destinations = { type = "Object", value = jsonencode(local.servicenow_destinations) }
        } : {})
        access_control = local.called_by_logic_apps_only
      }
    },
    {
      for s in var.jira[*] : local.names.tickets["jira"] => {
        title       = "Request - ticket (Jira): opens, notes, closes and reopens issues through the Forge app in apps/jira"
        definition  = local.ticket_definitions["jira"]
        deploy_tier = 0
        identity    = { type = "UserAssigned", identity_ids = [s.identity_id] }
        # Destinations are given only when there are some: the definition's own default is none.
        parameters = merge({
          # Sent to the app with every request, under the names the app reads them by.
          settings = { type = "Object", value = jsonencode({
            project         = s.project
            issueType       = s.issue_type
            priorityMap     = s.priority_map
            labels          = s.labels
            closeStatus     = s.close_status
            reopenStatus    = s.reopen_status
            closeResolution = s.close_resolution
          }) }
          web_trigger_url = { type = "String", value = s.web_trigger_url }
          }, length(local.jira_destinations) > 0 ? {
          destinations = { type = "Object", value = jsonencode(local.jira_destinations) }
        } : {})
        access_control = local.called_by_logic_apps_only
      }
    },
    {
      for k, name in local.names.responders : name => {
        title       = "Request - responder (${k}): builds the ticket for an incident the dispatcher has claimed and has it raised"
        definition  = local.responder_definitions[k]
        deploy_tier = 1
        # Every responder is given all four, empty or false where its entry leaves one unset, so the
        # one template serves them all. An empty destination is where new tickets go.
        parameters = merge(local.common_parameters, {
          responder    = { type = "String", value = k }
          title_prefix = { type = "String", value = var.responders[k].title_prefix == null ? "" : var.responders[k].title_prefix }
          destination  = { type = "String", value = var.responders[k].destination == null ? "" : var.responders[k].destination }
          confidential = { type = "Bool", value = tostring(var.responders[k].confidential) }
          tenant_id    = { type = "String", value = var.tenant_id }
        })
        access_control = local.called_by_logic_apps_only
      }
    }
  )
}
