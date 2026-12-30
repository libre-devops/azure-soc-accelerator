variable "app_calls" {
  description = <<-EOT
    How one Logic App Standard app calls another. Used only when hosting is standard.
      authentication       signed_url (the default): the caller asks Azure Resource Manager for the
                           callee's callback URL, which carries a signature, and posts to it. Azure
                           throttles that request for a whole subscription, so it is tried again
                           for about twenty-five minutes.
                           entra_id: the caller posts to the callee's own address with a Microsoft
                           Entra ID token for its own identity, and the callee's App Service
                           authentication lets in only the identities it names. Nothing is asked of
                           Azure Resource Manager. modules/soar-standard-hosting must be given the
                           same choice, since it is what sets each callee's authentication.
      audience             What a caller asks for a token for: api://<application id> of the app
                           registration that stands for calls between the apps. Required for
                           entra_id.
      host_suffix          The apps' domain. A callee's host name is <app name>.<host_suffix>.
                           Required for entra_id.
      trigger_api_version  The api-version on the address of a callee's trigger.
  EOT
  type = object({
    authentication      = optional(string, "signed_url")
    audience            = optional(string)
    host_suffix         = optional(string)
    trigger_api_version = optional(string, "2022-05-01")
  })
  default  = {}
  nullable = false

  validation {
    condition     = contains(["signed_url", "entra_id"], var.app_calls.authentication)
    error_message = "app_calls.authentication must be signed_url or entra_id."
  }

  validation {
    condition     = var.app_calls.authentication != "entra_id" || (var.app_calls.audience != null && var.app_calls.host_suffix != null)
    error_message = "app_calls.audience and app_calls.host_suffix must both be given when app_calls.authentication is entra_id."
  }

  validation {
    condition     = var.app_calls.audience == null || can(regex("^api://[0-9a-fA-F-]{36}$", var.app_calls.audience))
    error_message = "app_calls.audience must be api://<application id>, as the prerequisites folder gives it."
  }
}

variable "automation_rule_order" {
  description = "Where the two ticket automation rules run among the workspace's automation rules: the rule for a new incident takes this number, and the rule for a changed one the next. Lower runs first."
  type        = number
  default     = 100
  nullable    = false

  validation {
    condition     = var.automation_rule_order >= 1 && var.automation_rule_order <= 999 && floor(var.automation_rule_order) == var.automation_rule_order
    error_message = "automation_rule_order must be a whole number from 1 to 999: the two rules take it and the next, and an automation rule's order is at most 1000."
  }
}

variable "claim_stale_minutes" {
  description = "How long a claim may sit on the ledger with no ticket before the dispatcher lets another run take it over. Longer than a responder ever takes, shorter than you would wait for a ticket. A responder asks its ticket Logic App once, and against a ticket system that has stopped answering that one ask can take about 8 minutes before it gives up (Azure waits 2 minutes for each of its few tries), so the least this can be is 10: a claim that ran out sooner would let a second responder start beside the first, and both could raise a ticket."
  type        = number
  default     = 15
  nullable    = false

  validation {
    condition     = var.claim_stale_minutes >= 10 && var.claim_stale_minutes <= 1440
    error_message = "claim_stale_minutes must be between 10 and 1440: a responder's one ask of a ticket system that has stopped answering can take about 8 minutes, and the claim has to outlast it."
  }
}

variable "default_responder" {
  description = "The responder an incident goes to when no route names one of its products. It must be a key of responders."
  type        = string
  default     = "default"
  nullable    = false

  validation {
    condition     = contains(keys(var.responders), var.default_responder)
    error_message = "default_responder must be one of the keys of responders."
  }
}

variable "defender_unified_actions" {
  description = "Give Microsoft's UnifiedActions service principal Logic App Contributor on the SOAR resource group: the Defender portal's newer permission model for running playbooks. The service principal must already be in the tenant. Some tenants have it; where it is missing, `just defender-unified-actions` creates it (docs/defender.md). Set false to leave the role out."
  type        = bool
  default     = true
  nullable    = false
}

variable "defender_unified_actions_object_id" {
  description = "Object id, in this tenant, of Microsoft's UnifiedActions service principal. Left unset, it is looked up in Microsoft Entra ID, which the deploying identity must be allowed to read; set it when it is not."
  type        = string
  default     = null

  validation {
    condition     = var.defender_unified_actions_object_id == null || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.defender_unified_actions_object_id))
    error_message = "defender_unified_actions_object_id must be an object id (a GUID)."
  }
}

variable "dispatcher_allowed_caller_ips" {
  description = "Address ranges allowed to call the dispatcher's trigger. Empty (the default) leaves it open to any address, with the signed callback URL as the gate: Microsoft Sentinel calls from the AzureSentinel service tag, which is global and several hundred ranges long."
  type        = list(string)
  default     = []
  nullable    = false
}

variable "hosting" {
  description = "Where the Logic Apps run. consumption (the default): each is a Consumption Logic App, created here. standard: each is the one workflow of a Logic App Standard app of the same name. This module then creates everything but the apps, which modules/soar-standard-hosting builds from the output standard_apps, and takes their ids and identities back in standard."
  type        = string
  default     = "consumption"
  nullable    = false

  validation {
    condition     = contains(["consumption", "standard"], var.hosting)
    error_message = "hosting must be consumption or standard."
  }
}

variable "intake_allowed_caller_ips" {
  description = "Address ranges allowed to call intake's trigger. On Consumption, empty (the default) leaves it open to any address, with the signed callback URL as the gate: Azure Monitor's action groups call from the ActionGroup service tag, which is global and long. On Standard the app lets that service tag in whatever is set here, these ranges are let in as well, and empty lets in nobody else."
  type        = list(string)
  default     = []
  nullable    = false
}

variable "jira" {
  description = <<-EOT
    Settings for Jira as a ticket system. Left unset, the SOAR has no Jira ticket Logic App.
      web_trigger_url   Address of the web trigger of the Forge app in apps/jira, as forge webtrigger
                        create prints it. It is not a credential, since the app answers only a caller
                        that proves who it is, but there is no reason to publish it.
      audience          The audience the ticket identity asks Microsoft Entra ID for a token for,
                        which the Forge app is told to expect: the application ID URI of an app
                        registration that stands for the Jira site, such as api://<application id>.
      identity_name     Name of the user assigned managed identity the ticket Logic App signs in as,
                        which this module creates. The Forge app answers only the identities it holds.
      project           The key of the project issues are raised in, such as SOC.
      issue_type        The type of issue raised, as the project names it.
      priority_map      The priority an issue takes for each Microsoft Sentinel severity, by the
                        priority's name in Jira. A severity that is not listed sets none, and Jira
                        gives the issue its default.
      labels            Labels put on every issue raised. A Jira label holds no spaces.
      close_status      The status an issue is moved to when its incident is closed. Empty takes the
                        first transition the issue's Jira workflow offers into a status in the
                        Done category.
      reopen_status     The status an issue is moved to when its incident is opened again. Empty
                        takes the first transition into a status in the In Progress category, or
                        failing that a To Do one.
      close_resolution  The resolution set on close, for a Jira workflow whose closing transition
                        asks for one. Empty sets none.
  EOT
  type = object({
    web_trigger_url  = string
    audience         = string
    identity_name    = string
    project          = string
    issue_type       = optional(string, "Task")
    priority_map     = optional(map(string), { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" })
    labels           = optional(list(string), ["sentinel-incident"])
    close_status     = optional(string, "")
    reopen_status    = optional(string, "")
    close_resolution = optional(string, "")
  })
  default = null

  validation {
    condition     = var.jira == null || can(regex("^https://[^/\\s]+(/\\S*)?$", var.jira.web_trigger_url))
    error_message = "jira.web_trigger_url must be an https address."
  }

  validation {
    condition     = var.jira == null || try(length(trimspace(var.jira.audience)) > 0, false)
    error_message = "jira.audience must be set: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }

  validation {
    condition     = var.jira == null || can(regex("^[A-Z][A-Z0-9_]{1,19}$", var.jira.project))
    error_message = "jira.project must be a project key: 2 to 20 capital letters, digits and underscores, starting with a letter."
  }

  validation {
    condition     = var.jira == null || alltrue([for label in try(var.jira.labels, []) : can(regex("^\\S{1,255}$", label))])
    error_message = "A Jira label is 1 to 255 characters with no spaces."
  }
}

variable "location" {
  description = "Azure region for the resource group, the Logic Apps, the connection and the ticket identities. Use the region of the Sentinel workspace."
  type        = string
}

variable "name_prefix" {
  description = "What every Logic App name starts with, such as logic-ldo-uks-dev. The role is appended: -dispatcher, -intake, -responder-<key>, -skipped, -ticket-<system>, -sync, -sweep, -watch. The automation rules take it too."
  type        = string
}

variable "platform" {
  description = <<-EOT
    What the SOAR takes from the platform it runs on (stacks/01-platform).
      workspace_id        Resource id of the Microsoft Sentinel workspace.
      workspace_guid      The workspace's own id (a GUID), which the sweep's and watch's queries are sent to.
      dcr_id              Resource id of the data collection rule that takes rows for the incident
                          table.
      ledger_table_id     Resource id of the ledger table, .../tableServices/default/tables/<table>.
                          The ledger role is assigned here, at the one table.
      ledger_table_url    The ledger table's address on the table endpoint,
                          https://<account>.table.<suffix>/<table>.
      logs_ingestion_uri  The Logs Ingestion API address rows for the incident table are posted to:
                          the data collection endpoint, rule and stream, with the api-version.
      ledger_firewall_resource_ids
                          The resource ids the ledger's firewall lets in (its resource instance
                          rules). Given, the plan stops if a Logic App that reads or writes the
                          ledger is not among them, rather than the firewall refusing it on every
                          call. Null (the default) checks nothing, for a ledger reached another way.
      ledger_public_network_access
                          The ledger storage account's publicNetworkAccess, as Azure Resource
                          Manager gives it. Disabled stops the plan on Consumption, whose Logic Apps
                          reach the ledger only through the account's public endpoint, by the
                          firewall's rules. Any other value, and null (the default), checks
                          nothing. Not read on Standard, where the apps reach the ledger through a
                          private endpoint.
  EOT
  type = object({
    workspace_id       = string
    workspace_guid     = string
    dcr_id             = string
    ledger_table_id    = string
    ledger_table_url   = string
    logs_ingestion_uri = string

    ledger_firewall_resource_ids = optional(list(string))
    ledger_public_network_access = optional(string)
  })
}

variable "resource_group_name" {
  description = "Name of the resource group this module creates to hold everything else it creates. Microsoft Sentinel is given the right to run playbooks in it and nowhere else."
  type        = string
}

variable "responders" {
  description = <<-EOT
    The product responders, keyed by a short name that becomes part of the Logic App's name. Each is its
    own Logic App. products lists the alert product names a responder takes, as Microsoft Sentinel gives
    them in an incident (both the current name and the one it replaced, since incidents carry either);
    priority decides between responders when an incident has alerts from more than one product: the
    incident goes to the first that matches, lowest number first; enrich names the fragment under
    workflows/templates/enrich that builds its ticket sections, and defaults to the fragment named
    after the key; title_prefix is put before the title of every ticket the responder raises, such as
    "Confidential: "; destination names one of ticket_destinations for its tickets, and unset, they
    go where new tickets go. The ledger keeps the destination a ticket was raised in, so every later
    change to that ticket is told to the same place. confidential marks a responder whose products'
    alerts name a person and what they did with the organisation's data: when such an alert joins
    an incident whose ticket another responder raised, sync says only that a confidential alert
    arrived and where it can be read, and names neither it nor the entities that came with it. The
    rows about an incident such a responder takes, or one that holds such an alert, say so in the
    incident table's Confidential column.
  EOT
  type = map(object({
    enrich       = optional(string)
    products     = optional(list(string), [])
    priority     = optional(number, 100)
    title_prefix = optional(string)
    destination  = optional(string)
    confidential = optional(bool, false)
  }))
  nullable = false
  default = {
    default = {}
    # Microsoft Purview comes first: data loss prevention and insider risk alerts name a person and
    # what they did with the organisation's data, so an incident that holds one is confidential,
    # whatever else it holds, and every ticket raised for it says so in its title. Give it a
    # destination only people cleared to see such cases can read (see the README).
    purview = {
      priority     = 5
      title_prefix = "Confidential: "
      confidential = true
      products = [
        "Microsoft Data Loss Prevention",
        "Microsoft Purview Data Loss Prevention",
        "Microsoft Insider Risk Management",
        "Microsoft 365 Insider Risk Management",
        "Microsoft Purview Insider Risk Management",
        "Insider Risk Management",
      ]
    }
    identity = {
      priority = 10
      products = [
        "Microsoft Entra ID Protection",
        "Azure Active Directory Identity Protection",
        "Microsoft Defender for Identity",
        "Azure Advanced Threat Protection",
      ]
    }
    endpoint = {
      priority = 20
      products = [
        "Microsoft Defender for Endpoint",
        "Microsoft Defender Advanced Threat Protection",
        # Defender for IoT: its alerts are about devices, as Defender for Endpoint's are.
        "Microsoft Defender for IoT",
        "Azure Security Center for IoT",
      ]
    }
    email = {
      priority = 30
      products = [
        "Microsoft Defender for Office 365",
        "Office 365 Advanced Threat Protection",
      ]
    }
    cloud = {
      priority = 40
      products = [
        "Microsoft Defender for Cloud",
        "Azure Security Center",
        "Microsoft Defender for Cloud Apps",
        "Microsoft Cloud App Security",
        # App governance, which is part of Defender for Cloud Apps and raises alerts under a name of
        # its own.
        "Microsoft Application Protection",
      ]
    }
    # Last of the routes: an incident from Defender XDR itself, with no alert from a product above.
    # An incident is never sent here because it spans several products; it goes to the first route
    # one of its products matches.
    xdr = {
      priority = 90
      products = [
        "Microsoft Defender XDR",
        "Microsoft 365 Defender",
      ]
    }
  }

  validation {
    condition     = alltrue([for h in values(var.responders) : h.destination == null ? true : contains(keys(var.ticket_destinations), h.destination)])
    error_message = "A responder's destination must be the name of one of ticket_destinations, or unset for where new tickets go."
  }

  validation {
    condition     = alltrue([for h in values(var.responders) : h.title_prefix == null ? true : length(h.title_prefix) <= 40])
    error_message = "A responder's title_prefix is at most 40 characters: the incident's own title follows it, and ServiceNow keeps only the first 160 characters of a title."
  }

  validation {
    condition     = alltrue([for k in keys(var.responders) : !contains(["fallback", "skipped", "sync"], k)])
    error_message = "The responder keys fallback, skipped and sync are taken: the dispatcher uses those names for its own steps, and skipped is the Logic App that raises no ticket."
  }
}

variable "role_assignment_wait" {
  description = "How long to wait after the role assignments before creating the automation rules, which Microsoft Sentinel refuses until it may run the dispatcher."
  type        = string
  default     = "60s"
  nullable    = false
}

variable "sentinel_api_version" {
  description = "API version of the Microsoft Sentinel REST API the Logic Apps comment on incidents and run playbooks with."
  type        = string
  default     = "2025-09-01"
  nullable    = false
}

variable "sentinel_automation_principal_object_id" {
  description = "Object id, in this tenant, of Microsoft Sentinel's own service principal (Azure Security Insights), which runs playbooks. Left unset, it is looked up in Microsoft Entra ID, which the deploying identity must be allowed to read; set it when it is not."
  type        = string
  default     = null

  validation {
    condition     = var.sentinel_automation_principal_object_id == null || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.sentinel_automation_principal_object_id))
    error_message = "sentinel_automation_principal_object_id must be an object id (a GUID)."
  }
}

variable "sentinel_connection_name" {
  description = "Name of the API connection the dispatcher's trigger uses to Microsoft Sentinel."
  type        = string
  default     = "azuresentinel"
  nullable    = false
}

variable "servicenow" {
  description = <<-EOT
    Settings for ServiceNow as a ticket system, signed in to with a managed identity. Left unset, the
    SOAR has no ServiceNow ticket Logic App.
      instance_url      Address of the instance, such as https://example.service-now.com, with no
                        trailing slash.
      audience          The audience the ticket identity asks Microsoft Entra ID for a token for, as
                        ServiceNow's OIDC provider expects it: usually the application ID URI of the
                        app registration that stands for the instance, such as api://<application id>.
      identity_name     Name of the user assigned managed identity the ticket Logic App signs in as,
                        which this module creates. ServiceNow maps it to an account.
      table             The table tickets are raised in. sn_si_incident is Security Incident
                        Response; incident is the ordinary incident table.
      field_defaults    Fields set on every ticket created, such as an assignment group or a contact
                        type. A value for a choice field must be one the instance has, or ServiceNow
                        leaves the field blank.
      severity_field    The field the incident's severity is written to.
      severity_map      The value that field takes for each Microsoft Sentinel severity. A severity
                        that is not listed is sent empty.
      note_field        The field an update is written to as a note.
      close_fields      Fields set on a ticket when its incident is closed. The default is the stock
                        closed state of Security Incident Response; an instance that insists on
                        more, such as a close code, takes it here.
      close_note_field  The field the closing note is written to.
      reopen_fields     Fields set on a ticket when its incident is opened again. The default is the
                        stock Analysis state of Security Incident Response.
  EOT
  type = object({
    instance_url     = string
    audience         = string
    identity_name    = string
    table            = optional(string, "sn_si_incident")
    field_defaults   = optional(map(string), {})
    severity_field   = optional(string, "severity")
    severity_map     = optional(map(string), { High = "1", Medium = "2", Low = "3", Informational = "3" })
    note_field       = optional(string, "work_notes")
    close_fields     = optional(map(string), { state = "3" })
    close_note_field = optional(string, "close_notes")
    reopen_fields    = optional(map(string), { state = "16" })
  })
  default = null

  validation {
    condition     = var.servicenow != null || var.jira != null
    error_message = "No ticket system has settings, so there is nowhere to raise a ticket: give servicenow, jira, or both."
  }

  validation {
    condition     = var.servicenow == null || can(regex("^https://[^/]+$", var.servicenow.instance_url))
    error_message = "servicenow.instance_url must be https://<host> with no path and no trailing slash."
  }

  validation {
    condition     = var.servicenow == null || try(length(trimspace(var.servicenow.audience)) > 0, false)
    error_message = "servicenow.audience must be set: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }

  validation {
    condition     = var.servicenow == null || !(try(var.servicenow.table, "") == "incident" && try(var.servicenow.close_fields.state, "") == "3")
    error_message = "With servicenow.table set to incident, set servicenow.close_fields and servicenow.reopen_fields too: the default closes with state 3, which is On Hold in the incident table, so a ticket would be put on hold and recorded as closed. On a stock instance Resolved is 6 and needs a close_code."
  }
}

variable "skipped" {
  description = <<-EOT
    The incidents no ticket is raised for, by design: a product the SOC does not work from tickets,
    one another team owns elsewhere, one not taken on yet.
      products  The alert product names no ticket is raised for, as Microsoft Sentinel gives them in
                an incident (the current name and the one it replaced, since incidents carry
                either). Matched whatever the case.
    An incident is left without a ticket only when every one of its alerts comes from a product
    named here: one alert from any other product and it is ticketed, by the responder it would have
    gone to if nothing were skipped. So a product can stay in its route in responders and be named
    here too. A label route:skipped on an incident does the same for that one incident, whatever
    its products. Nothing is dropped unseen: the skipped Logic App comments on the incident, writes
    a skipped row to the incident table and marks the ledger, and never closes the incident. If an
    alert from another product joins the incident later, its ticket is raised then.
  EOT
  type = object({
    products = optional(list(string), [])
  })
  default  = {}
  nullable = false

  validation {
    condition     = alltrue([for p in var.skipped.products : length(trimspace(p)) > 0])
    error_message = "skipped.products holds an empty name. Every entry is an alert product name, such as Microsoft Cloud App Security."
  }
}

variable "standard" {
  description = <<-EOT
    The Logic App Standard apps, as modules/soar-standard-hosting built them. Required when hosting
    is standard, and not used otherwise.
      logic_app_ids           Resource id of each app, keyed by its name.
      identity_principal_ids  Object id of each app's own (system-assigned) identity, keyed by the
                              app's name. Null for an app that has none, as a ticket Logic App.
      deployment_ids          The id of each app's workflow deployment, keyed by the app's name.
                              The automation rules wait for these: Microsoft Sentinel refuses a
                              rule whose playbook is not in the app yet.
  EOT
  type = object({
    logic_app_ids          = map(string)
    identity_principal_ids = map(string)
    deployment_ids         = map(string)
  })
  default = null

  validation {
    condition     = var.hosting != "standard" || var.standard != null
    error_message = "standard must be given when hosting is standard: pass the outputs of modules/soar-standard-hosting."
  }
}

variable "storage_api_version" {
  description = "Version of the Azure Table storage REST API the Logic Apps read and write the ledger with (the x-ms-version header)."
  type        = string
  default     = "2019-02-02"
  nullable    = false
}

variable "sweep" {
  description = <<-EOT
    Settings for the sweep, the timer that finds incidents whose ticket is missing or out of step and
    drives them through the dispatcher again.
      enabled           Whether the timer runs.
      interval_minutes  How often it runs. The first run is one interval after the sweep is first
                        deployed, and never sooner than half an hour after, so its identity holds
                        its roles by then.
      lookback_days     How far back it reads incidents, and how long it goes on trying one that
                        stays out of step.
      grace_minutes     How long an incident may sit after its last change before the sweep drives it.
                        Keep it longer than claim_stale_minutes, so a run in progress is left alone.
      batch_size        The most incidents one sweep drives.
      retry_cap_minutes The longest it waits between two tries of one incident. After a try that
                        changes nothing it waits grace_minutes, then twice that, doubling up to
                        this.
  EOT
  type = object({
    enabled           = optional(bool, true)
    interval_minutes  = optional(number, 15)
    lookback_days     = optional(number, 7)
    grace_minutes     = optional(number, 20)
    batch_size        = optional(number, 20)
    retry_cap_minutes = optional(number, 240)
  })
  default  = {}
  nullable = false

  validation {
    condition     = var.sweep.interval_minutes >= 5 && var.sweep.lookback_days >= 1 && var.sweep.lookback_days <= 30 && var.sweep.batch_size >= 1 && var.sweep.batch_size <= 100
    error_message = "The sweep runs at most every 5 minutes, looks back 1 to 30 days and drives 1 to 100 incidents a run."
  }

  validation {
    condition     = var.sweep.grace_minutes > var.claim_stale_minutes
    error_message = "sweep.grace_minutes must be longer than claim_stale_minutes, so the sweep leaves a run in progress alone."
  }

  validation {
    condition     = var.sweep.retry_cap_minutes >= var.sweep.grace_minutes && var.sweep.retry_cap_minutes <= 1440
    error_message = "sweep.retry_cap_minutes must be at least sweep.grace_minutes, the first wait, and no more than 1440, a day."
  }
}

variable "tags" {
  description = "Tags for everything this module creates."
  type        = map(string)
  default     = {}
}

variable "ticket_destinations" {
  description = <<-EOT
    The places a ticket can be raised other than where new tickets go, keyed by the name a caller
    gives, such as platform-outages: intake's callers name one, and so does a responder given a
    destination in responders. A caller names a destination, never a table or a project, so callers
    stay the same when the ticket system changes and nothing is raised anywhere the deployment did
    not choose. Empty (the default) leaves the one place new tickets go.
      system            servicenow or jira: a ticket system this module has settings for.
    For servicenow:
      table             The table, such as incident. The ServiceNow user the ticket identity signs
                        in as needs that table's role (the incident table needs itil).
      field_defaults, severity_field, severity_map, close_fields, reopen_fields
                        As in servicenow, for this table. One left unset is servicenow's own. Set
                        close_fields and reopen_fields for a table whose states are not those of
                        Security Incident Response: its closed state, 3, is On Hold in incident,
                        and the plan stops on a destination there that would close with it. A stock
                        incident table takes Resolved, 6, only with a close_code.
    For jira:
      project           The key of the project, such as OPS. With JIRA_ALLOWED_PROJECTS set in the
                        Forge app, the project must be among them.
      issue_type, priority_map, labels, close_status, reopen_status, close_resolution
                        As in jira, for this project. One left unset is jira's own.
  EOT
  type = map(object({
    system = string

    table          = optional(string)
    field_defaults = optional(map(string))
    severity_field = optional(string)
    severity_map   = optional(map(string))
    close_fields   = optional(map(string))
    reopen_fields  = optional(map(string))

    project          = optional(string)
    issue_type       = optional(string)
    priority_map     = optional(map(string))
    labels           = optional(list(string))
    close_status     = optional(string)
    reopen_status    = optional(string)
    close_resolution = optional(string)
  }))
  default  = {}
  nullable = false

  validation {
    condition     = alltrue([for name in keys(var.ticket_destinations) : can(regex("^[a-z][a-z0-9]*(-[a-z0-9]+)*$", name)) && length(name) <= 64])
    error_message = "A destination's name is lower case words joined by hyphens, such as platform-outages: letters and digits, starting with a letter, at most 64 characters. Callers send it as it is."
  }

  validation {
    condition     = alltrue([for d in values(var.ticket_destinations) : (d.system == "servicenow" && var.servicenow != null) || (d.system == "jira" && var.jira != null)])
    error_message = "A destination's system must be servicenow or jira, and one this module has settings for."
  }

  validation {
    condition     = alltrue([for d in values(var.ticket_destinations) : d.system != "servicenow" || can(regex("^[a-z][a-z0-9_]{0,79}$", d.table))])
    error_message = "A ServiceNow destination names its table, such as incident: lower case letters, digits and underscores, starting with a letter."
  }

  validation {
    condition     = alltrue([for d in values(var.ticket_destinations) : d.system != "jira" || can(regex("^[A-Z][A-Z0-9_]{1,19}$", d.project))])
    error_message = "A Jira destination names its project by key, such as OPS: 2 to 20 capital letters, digits and underscores, starting with a letter."
  }

  validation {
    condition = alltrue([
      for d in values(var.ticket_destinations) : d.system == "servicenow"
      ? alltrue([for v in [d.project, d.issue_type, d.priority_map, d.labels, d.close_status, d.reopen_status, d.close_resolution] : v == null])
      : alltrue([for v in [d.table, d.field_defaults, d.severity_field, d.severity_map, d.close_fields, d.reopen_fields] : v == null])
    ])
    error_message = "A destination gives only its own system's settings: table, field_defaults, severity_field, severity_map, close_fields and reopen_fields for servicenow; project, issue_type, priority_map, labels, close_status, reopen_status and close_resolution for jira."
  }

  validation {
    condition     = alltrue([for d in values(var.ticket_destinations) : !(d.system == "servicenow" && d.table == "incident" && try(coalesce(d.close_fields, var.servicenow.close_fields).state, "") == "3")])
    error_message = "A ServiceNow destination in the incident table must set close_fields and reopen_fields: the default closes with state 3, which is On Hold in the incident table, so a ticket would be put on hold and recorded as closed. On a stock instance Resolved is 6 and needs a close_code."
  }

  validation {
    condition     = alltrue([for d in values(var.ticket_destinations) : alltrue([for label in(d.labels == null ? [] : d.labels) : can(regex("^\\S{1,255}$", label))])])
    error_message = "A Jira label is 1 to 255 characters with no spaces."
  }
}

variable "ticket_identity_api_version" {
  description = "API version the ticket identities are created with. The default, 2025-05-31-preview, is the first that takes an assignment restriction. An earlier one, such as 2024-11-30, creates the identities without one, and ticket_identity_assignment_restrictions must then be empty."
  type        = string
  default     = "2025-05-31-preview"
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}(-preview)?$", var.ticket_identity_api_version))
    error_message = "ticket_identity_api_version must be an Azure api-version such as 2025-05-31-preview."
  }
}

variable "ticket_identity_assignment_restrictions" {
  description = "The resource types a ticket identity can be assigned to. The default allows Logic Apps and nothing else, so an identity a ticket system trusts cannot be put on another kind of resource, such as a virtual machine, by someone who may assign identities. Each entry is a resource provider (Microsoft.Logic) or a full resource type (Microsoft.Logic/workflows). Empty sets no restriction. Assignment restrictions are an Azure preview feature."
  type        = list(string)
  default     = ["Microsoft.Logic/workflows"]
  nullable    = false

  validation {
    condition     = length(var.ticket_identity_assignment_restrictions) == 0 || try(tonumber(replace(substr(var.ticket_identity_api_version, 0, 10), "-", "")), 0) >= 20250531
    error_message = "An assignment restriction needs ticket_identity_api_version 2025-05-31-preview or later: earlier versions have no such property. Empty the list to create the identities without one."
  }
}

variable "ticket_identity_isolation_scope" {
  description = "Where a ticket identity can be assigned. Regional, the default, keeps it to resources in its own region and to global ones; None lifts that."
  type        = string
  default     = "Regional"
  nullable    = false

  validation {
    condition     = contains(["Regional", "None"], var.ticket_identity_isolation_scope)
    error_message = "ticket_identity_isolation_scope must be Regional or None."
  }
}

variable "ticket_system" {
  description = "The ticket system new tickets are raised in: servicenow or jira. Left unset, it is the one that has settings; with both it must be set. A ticket that is already open stays where it was raised: the ledger holds each ticket's system, and changes are told to that one."
  type        = string
  default     = null

  validation {
    condition     = var.ticket_system == null || contains(["servicenow", "jira"], coalesce(var.ticket_system, "unset"))
    error_message = "ticket_system must be servicenow or jira."
  }

  validation {
    condition     = var.ticket_system != null || var.servicenow == null || var.jira == null
    error_message = "With ServiceNow and Jira both given settings, ticket_system must name the one new tickets are raised in."
  }

  validation {
    condition     = (coalesce(var.ticket_system, "unset") != "servicenow" || var.servicenow != null) && (coalesce(var.ticket_system, "unset") != "jira" || var.jira != null)
    error_message = "ticket_system names a ticket system that has no settings: give the servicenow or the jira settings to match."
  }
}

variable "watch" {
  description = <<-EOT
    Settings for watch, the timer that follows each new ticket for its first hour or so. Microsoft
    Sentinel goes on adding alerts and entities to an incident after the ticket opens, and an entity
    arriving on its own starts no automation rule, so watch runs the incident through the dispatcher
    again a set number of minutes after its ticket opened, and sync names on the ticket whatever has
    arrived since it was last told.
      enabled           Whether the timer runs.
      interval_minutes  How often it runs. The first run is one interval after watch is first
                        deployed, and never sooner than half an hour after, so its identity holds
                        its roles by then. Each run looks at the tickets
                        that opened within one interval of each offset, so a shorter interval
                        follows the offsets more closely and costs more runs.
      offsets_minutes   How long after a ticket opened, in minutes, its incident is run through
                        again: once for each, though two closer together than the interval can
                        fall in one run. A ticket opens when the responder records it, and the
                        time is when that record reached the workspace, so a slow record shifts the
                        runs later rather than losing them.
  EOT
  type = object({
    enabled          = optional(bool, true)
    interval_minutes = optional(number, 5)
    offsets_minutes  = optional(list(number), [5, 15, 35, 75])
  })
  default  = {}
  nullable = false

  validation {
    condition     = var.watch.interval_minutes >= 1 && var.watch.interval_minutes <= 60 && floor(var.watch.interval_minutes) == var.watch.interval_minutes
    error_message = "watch.interval_minutes must be a whole number from 1 to 60."
  }

  validation {
    condition     = length(var.watch.offsets_minutes) >= 1 && length(var.watch.offsets_minutes) <= 10 && length(distinct(var.watch.offsets_minutes)) == length(var.watch.offsets_minutes) && alltrue([for m in var.watch.offsets_minutes : m >= 1 && m <= 1440 && floor(m) == m])
    error_message = "watch.offsets_minutes must hold 1 to 10 different whole numbers of minutes, each from 1 to 1440 (a day)."
  }
}

variable "web_api_version" {
  description = "The Microsoft.Web api-version a Logic App Standard app uses when it asks Azure Resource Manager for the address of another app's trigger. Used only when hosting is standard."
  type        = string
  default     = "2024-04-01"
  nullable    = false
}
