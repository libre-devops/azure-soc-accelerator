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
                           Azure Resource Manager.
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

variable "claim_stale_minutes" {
  description = "How long a claim may sit on the ledger with no ticket before the dispatcher lets another run take it over."
  type        = number
}

variable "default_responder" {
  description = "The responder an incident goes to when no route names one of its products. It must be a key of responders."
  type        = string

  validation {
    condition     = contains(keys(var.responders), var.default_responder)
    error_message = "default_responder must be one of the keys of responders."
  }
}

variable "dispatcher_allowed_caller_ips" {
  description = "Address ranges allowed to call the dispatcher's trigger. Empty leaves the trigger open to any address, with the signed callback URL as the gate. It is never passed as an empty list, which the platform reads as other Logic Apps only and would shut Microsoft Sentinel out."
  type        = list(string)
  default     = []
}

variable "hosting" {
  description = "Where the workflows run. consumption: each is a Logic App of its own. standard: each is the one workflow of a Logic App Standard app of the same name. The definitions are the same templates either way. On standard a call from one Logic App to another is rendered as two steps, because an app cannot call a workflow in another app directly, and the Microsoft Sentinel trigger names its connection the way Standard does."
  type        = string
  default     = "consumption"

  validation {
    condition     = contains(["consumption", "standard"], var.hosting)
    error_message = "hosting must be consumption or standard."
  }
}

variable "intake_allowed_caller_ips" {
  description = "Address ranges allowed to call intake's trigger. Empty leaves the trigger open to any address, with the signed callback URL as the gate. It is never passed as an empty list, which the platform reads as other Logic Apps only and would shut out every action group and caller."
  type        = list(string)
  default     = []
}

variable "jira" {
  description = <<-EOT
    Settings for the Jira ticket Logic App. Left unset, the deployment has none.
      web_trigger_url   The address of the web trigger of the Forge app in apps/jira, which every
                        request is posted to.
      audience          The audience of the token the Logic App asks Microsoft Entra for, which the
                        Forge app expects.
      identity_id       The user assigned managed identity the Logic App signs in as. The Forge app
                        answers only the identities it has been given.
      project           The key of the project issues are created in.
      issue_type        The issue type created.
      priority_map      The priority an issue takes for each Sentinel severity. A severity that is
                        not listed sets none, and Jira gives the issue its default.
      labels            Labels put on every issue created.
      close_status      The status an issue is moved to on close. Empty takes the first transition
                        the Jira workflow offers into a status in the Done category.
      reopen_status     The status an issue is moved to on reopen. Empty takes the first transition
                        into a status in the In Progress category, or failing that a To Do one.
      close_resolution  The resolution set on close, for a Jira workflow whose closing transition
                        asks for one. Empty sets none.
  EOT
  type = object({
    web_trigger_url  = string
    audience         = string
    identity_id      = string
    project          = string
    issue_type       = string
    priority_map     = map(string)
    labels           = list(string)
    close_status     = string
    reopen_status    = string
    close_resolution = string
  })
  default = null
}

variable "ledger_table_url" {
  description = "The ledger table's URL on the table endpoint, https://<account>.table.<suffix>/<table>."
  type        = string
}

variable "logs_ingestion_uri" {
  description = "The Logs Ingestion API URL that rows for the incident table are posted to: the data collection endpoint, rule and stream, with the api-version."
  type        = string
}

variable "name_prefix" {
  description = "What every Logic App name starts with, for example logic-ldo-uks-dev. The role is appended: -dispatcher, -intake, -responder-<key>, -skipped, -ticket-<system>, -sync, -sweep, -watch."
  type        = string
}

variable "resource_group_id" {
  description = "The resource group the Logic Apps deploy into. Each call from one Logic App to another names its target by an id built from this, because the target is checked when the caller is deployed."
  type        = string
}

variable "responders" {
  description = <<-EOT
    The product responders, keyed by a short name that becomes part of the Logic App's name
    (responder-<key>). Each is its own Logic App, rendered from the one responder template with its own
    enrichment fragment.
      enrich    The fragment under templates/enrich that builds this product's ticket sections,
                without the .json. Left unset, the fragment named after the key is used when there
                is one, and "default" otherwise.
      products      The alert product names this responder takes, as Microsoft Sentinel gives them in
                    an incident's alertProductNames. Matched without regard to case.
      priority      The order routes are tried in when an incident carries alerts from more than one
                    product: the first route that matches takes the incident, the lowest number
                    first, and the key breaks a tie.
      title_prefix  Put before the title of every ticket this responder raises. Unset puts nothing.
      destination   The name of one of ticket_destinations, where this responder's tickets are
                    raised, through the ticket Logic App of that destination's system. Unset, they
                    go where new tickets go.
      confidential  True for a responder whose products' alerts name a person and what they did with
                    the organisation's data, such as data loss prevention and insider risk. Sync
                    keeps the detail of such an alert off any ticket this responder did not raise,
                    and the rows about an incident it takes, or one that holds such an alert, say
                    so in the incident table's Confidential column.
  EOT
  type = map(object({
    enrich       = optional(string)
    products     = optional(list(string), [])
    priority     = optional(number, 100)
    title_prefix = optional(string)
    destination  = optional(string)
    confidential = optional(bool, false)
  }))

  validation {
    condition     = alltrue([for k in keys(var.responders) : can(regex("^[a-z][a-z0-9]{1,19}$", k))])
    error_message = "A responder key is 2 to 20 lower case letters and digits, starting with a letter: it is part of a Logic App name and of action names."
  }

  validation {
    condition     = alltrue([for k in keys(var.responders) : !contains(["fallback", "skipped", "sync"], k)])
    error_message = "The responder keys fallback, skipped and sync are taken: the dispatcher uses those names for its own steps, and skipped is the Logic App that raises no ticket."
  }

  validation {
    condition     = alltrue([for h in values(var.responders) : h.priority >= 0 && h.priority <= 9999 && floor(h.priority) == h.priority])
    error_message = "A responder's priority is a whole number from 0 to 9999."
  }

  validation {
    condition     = alltrue([for h in values(var.responders) : h.destination == null ? true : contains(keys(var.ticket_destinations), h.destination)])
    error_message = "A responder's destination must be the name of one of ticket_destinations, or unset for where new tickets go."
  }
}

variable "sentinel_api_version" {
  description = "The Microsoft.SecurityInsights api-version used for incident comments and for running the dispatcher on an incident."
  type        = string
}

variable "sentinel_connection" {
  description = "The Microsoft Sentinel API connection the dispatcher's trigger uses, signed in with the dispatcher's managed identity."
  type = object({
    connection_id   = string
    connection_name = string
    managed_api_id  = string
  })
}

variable "servicenow" {
  description = <<-EOT
    Settings for the ServiceNow ticket Logic App. Left unset, the deployment has none.
      instance_url          https://<instance>.service-now.com, with no trailing slash.
      audience              The audience of the token the Logic App asks Microsoft Entra for, which
                            ServiceNow's OIDC provider entry expects.
      identity_id           The user assigned managed identity the Logic App signs in as. User
                            assigned, so the identity ServiceNow trusts survives a redeploy.
      table                 The table tickets are created in.
      field_defaults        Fields set on every ticket created.
      severity_field        The field that takes the severity.
      severity_map          The value that field takes for each Sentinel severity.
      note_field            The field a note is written to.
      close_fields          Fields set when a ticket is closed.
      close_note_field      The field the resolution is written to on close.
      reopen_fields         Fields set when a ticket is reopened.
  EOT
  type = object({
    instance_url     = string
    audience         = string
    identity_id      = string
    table            = string
    field_defaults   = map(string)
    severity_field   = string
    severity_map     = map(string)
    note_field       = string
    close_fields     = map(string)
    close_note_field = string
    reopen_fields    = map(string)
  })
  default = null
}

variable "skipped" {
  description = <<-EOT
    The incidents no ticket is raised for, by design.
      products  The alert product names no ticket is raised for, as Microsoft Sentinel gives them in
                an incident's alertProductNames. Matched without regard to case. An incident is
                left without a ticket only when every one of its alerts comes from a product named
                here.
  EOT
  type = object({
    products = optional(list(string), [])
  })

  validation {
    condition     = alltrue([for p in var.skipped.products : length(trimspace(p)) > 0])
    error_message = "skipped.products holds an empty name. Every entry is an alert product name, such as Microsoft Cloud App Security."
  }
}

variable "storage_api_version" {
  description = "The x-ms-version sent to the table endpoint."
  type        = string
}

variable "sweep" {
  description = <<-EOT
    Settings for the sweep.
      enabled           Whether the sweep's timer runs.
      interval_minutes  How often it runs.
      start_time        When the timer first fires, as yyyy-MM-ddTHH:mm:ssZ. A timer with no start
                        time fires the moment its workflow is created, before the workflow's own
                        identity can have been given a role, so that run is refused.
      lookback_days     How far back it reads incidents.
      grace_minutes     How long an incident may sit after its last change before the sweep drives it.
      batch_size        The most incidents one sweep drives.
      retry_cap_minutes The longest it waits between two tries of one incident that stays out of step.
  EOT
  type = object({
    enabled           = bool
    interval_minutes  = number
    start_time        = string
    lookback_days     = number
    grace_minutes     = number
    batch_size        = number
    retry_cap_minutes = number
  })

  validation {
    condition     = can(regex("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$", var.sweep.start_time))
    error_message = "sweep.start_time must be a UTC time with no fraction of a second, such as 2026-01-01T00:00:00Z: the form a Recurrence trigger takes without a time zone."
  }
}

variable "tenant_id" {
  description = "The tenant the Logic Apps are in. The sweep and watch name it when they ask Microsoft Sentinel to run the dispatcher, and the responders and sync put it in an incident's link in the Microsoft Defender portal, which Sentinel does not hand a playbook."
  type        = string
}

variable "ticket_destinations" {
  description = <<-EOT
    The places a ticket can be raised other than where new tickets go, keyed by the name a caller
    gives: intake's callers name one, and so does a responder given a destination in responders.
    Each names its ticket system and its place there: a table for servicenow, a project for
    jira. Any other setting a destination gives is used instead of its system's own; one it leaves
    unset is its system's. The servicenow settings a destination may give are table,
    field_defaults, severity_field, severity_map, close_fields and reopen_fields; the jira ones are
    project, issue_type, priority_map, labels, close_status, reopen_status and close_resolution.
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
    condition     = alltrue([for d in values(var.ticket_destinations) : (d.system == "servicenow" && var.servicenow != null && d.table != null) || (d.system == "jira" && var.jira != null && d.project != null)])
    error_message = "Each destination names a ticket system this deployment has settings for, servicenow with a table or jira with a project."
  }
}

variable "ticket_system" {
  description = "The ticket system the responders raise new tickets in: servicenow or jira. It must be one this deployment has settings for. Every system with settings gets its own ticket Logic App, and a ticket already open is told of changes in its own system, whichever this names."
  type        = string

  validation {
    condition     = contains(["servicenow", "jira"], var.ticket_system)
    error_message = "ticket_system must be servicenow or jira."
  }

  validation {
    condition     = (var.ticket_system != "servicenow" || var.servicenow != null) && (var.ticket_system != "jira" || var.jira != null)
    error_message = "ticket_system names a ticket system this deployment has no settings for: give the servicenow or the jira settings to match."
  }
}

variable "watch" {
  description = <<-EOT
    Settings for watch.
      enabled           Whether watch's timer runs.
      interval_minutes  How often it runs.
      offsets_minutes   How long after an incident's ticket opened, in minutes, watch runs the
                        incident through the dispatcher again: once for each.
      start_time        When the timer first fires, as yyyy-MM-ddTHH:mm:ssZ. A timer with no start
                        time fires the moment its workflow is created, before the workflow's own
                        identity can have been given a role, so that run is refused. The query
                        keeps time with it.
  EOT
  type = object({
    enabled          = bool
    interval_minutes = number
    offsets_minutes  = list(number)
    start_time       = string
  })

  validation {
    condition     = can(regex("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$", var.watch.start_time))
    error_message = "watch.start_time must be a UTC time with no fraction of a second, such as 2026-01-01T00:00:00Z: the form a Recurrence trigger takes without a time zone."
  }

  validation {
    condition     = var.watch.interval_minutes >= 1 && var.watch.interval_minutes <= 60 && floor(var.watch.interval_minutes) == var.watch.interval_minutes
    error_message = "watch.interval_minutes must be a whole number from 1 to 60."
  }

  validation {
    condition     = length(var.watch.offsets_minutes) >= 1 && length(var.watch.offsets_minutes) <= 10 && length(distinct(var.watch.offsets_minutes)) == length(var.watch.offsets_minutes) && alltrue([for m in var.watch.offsets_minutes : m >= 1 && m <= 1440 && floor(m) == m])
    error_message = "watch.offsets_minutes must hold 1 to 10 different whole numbers of minutes, each from 1 to 1440."
  }
}

variable "web_api_version" {
  description = "The Microsoft.Web api-version a Logic App Standard app uses when it asks Azure Resource Manager for the address of another app's trigger. Used only when hosting is standard."
  type        = string
  default     = "2024-04-01"
}

variable "workspace_arm_id" {
  description = "The resource id of the Microsoft Sentinel workspace."
  type        = string
}

variable "workspace_guid" {
  description = "The workspace id (a GUID) of the Microsoft Sentinel workspace, which the sweep's and watch's queries are sent to."
  type        = string
}
