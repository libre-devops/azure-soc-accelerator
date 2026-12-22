variable "automation_rule_order" {
  description = "Where the two ticket automation rules run among the workspace's automation rules: the rule for a new incident takes this number, and the rule for a changed one the next. Lower runs first. Unset means 100."
  type        = number
  default     = null
}

variable "claim_stale_minutes" {
  description = "How long, in minutes, a claim may sit on the ledger with no ticket before the dispatcher lets another run take it over. Longer than a responder ever takes, shorter than you would wait for a ticket: at least 10, since a responder's one ask of a ticket system that has stopped answering can take about 8 minutes. Unset means 15."
  type        = number
  default     = null
}

variable "cost_centre" {
  description = "Cost centre, for the tag module."
  type        = string
  default     = "soc"
}

variable "default_responder" {
  description = "The responder an incident goes to when no route names one of its products. It must be a key of responders. Unset means the one named default."
  type        = string
  default     = null
}

variable "defender_unified_actions" {
  description = "Give Microsoft's UnifiedActions service principal Logic App Contributor on this stack's resource group: the Defender portal's newer permission model for running playbooks. The service principal must already be in the tenant; where it is missing, an admin runs `just defender-unified-actions` once (docs/defender.md). Unset means true; set false to leave the role out."
  type        = bool
  default     = null
}

variable "defender_unified_actions_object_id" {
  description = "Object id, in this tenant, of Microsoft's UnifiedActions service principal. Left unset, it is looked up in Microsoft Entra ID, which the deploying identity must be allowed to read; set it when it is not."
  type        = string
  default     = null
}

variable "deployed_branch" {
  description = "Branch this was deployed from, for the tag module."
  type        = string
  default     = "local"
}

variable "deployed_repo" {
  description = "Repository this was deployed from, for the tag module."
  type        = string
  default     = "azure-soc-accelerator"
}

variable "dispatcher_allowed_caller_ips" {
  description = "Address ranges allowed to call the dispatcher's trigger. Empty (the default) leaves it open to any address, with the signed callback URL as the gate: Microsoft Sentinel calls from the AzureSentinel service tag, which is global and several hundred ranges long."
  type        = list(string)
  default     = []
}

variable "incident_table_name" {
  description = "Name of the custom log table the Logic Apps write incident rows to, as 01-platform created it."
  type        = string
  default     = "SocIncidents_CL"
}

variable "intake_allowed_caller_ips" {
  description = "Address ranges allowed to call intake's trigger. Empty (the default) leaves it open to any address, with the signed callback URL as the gate: Azure Monitor's action groups call from the ActionGroup service tag, which is global and long."
  type        = list(string)
  default     = []
}

variable "jira_audience" {
  description = "The audience the ticket identity asks Microsoft Entra ID for a token for, which the Forge app in apps/jira is told to expect: the application ID URI of an app registration that stands for the Jira site, such as api://<application id>."
  type        = string
  nullable    = false

  validation {
    condition     = length(trimspace(var.jira_audience)) > 0
    error_message = "jira_audience must be set: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }
}

variable "jira_close_resolution" {
  description = "The resolution set on an issue when it is closed, for a Jira workflow whose closing transition asks for one. Empty sets none."
  type        = string
  default     = ""
}

variable "jira_close_status" {
  description = "The status an issue is moved to when its incident is closed. Empty takes the first transition the issue's Jira workflow offers into a status in the Done category."
  type        = string
  default     = ""
}

variable "jira_issue_type" {
  description = "The type of issue raised for an incident, as the project names it. Unset means Task."
  type        = string
  default     = null
}

variable "jira_labels" {
  description = "Labels put on every issue raised. A Jira label holds no spaces. Unset means the one label sentinel-incident; an empty list means none."
  type        = list(string)
  default     = null
}

variable "jira_priority_map" {
  description = "The priority an issue takes for each Microsoft Sentinel severity, by the priority's name in Jira. A severity that is not listed sets none, and Jira gives the issue its default. Unset means High, Medium and Low under their own names, and Lowest for Informational."
  type        = map(string)
  default     = null
}

variable "jira_project" {
  description = "The key of the Jira project issues are raised in, such as SOC."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[A-Z][A-Z0-9_]{1,19}$", var.jira_project))
    error_message = "jira_project must be a project key: 2 to 20 capital letters, digits and underscores, starting with a letter."
  }
}

variable "jira_reopen_status" {
  description = "The status an issue is moved to when its incident is opened again. Empty takes the first transition the issue's Jira workflow offers into a status in the In Progress category, or failing that a To Do one."
  type        = string
  default     = ""
}

variable "jira_web_trigger_url" {
  description = "Address of the web trigger of the Forge app in apps/jira, as forge webtrigger create prints it. The address is not a credential, since the app answers only a caller that proves who it is, but there is no reason to publish it."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^https://[^/\\s]+(/\\S*)?$", var.jira_web_trigger_url))
    error_message = "jira_web_trigger_url must be an https address."
  }
}

variable "ledger_table_name" {
  description = "Name of the storage table that holds one row per incident, as 01-platform created it."
  type        = string
  default     = "ledger"
}

variable "loc" {
  description = "Short region code used in resource names."
  type        = string
  default     = "uks"
}

variable "location" {
  description = "Azure region for the resource group, the Logic Apps, the connection and the ticket identity. Use the region of the Sentinel workspace."
  type        = string
  default     = "uksouth"
}

variable "logs_ingestion_api_version" {
  description = "API version of the Logs Ingestion API the Logic Apps post incident rows with."
  type        = string
  default     = "2023-01-01"
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "responders" {
  description = <<-EOT
    The product responders, keyed by a short name that becomes part of the Logic App's name. Each is its
    own Logic App. products lists the alert product names a responder takes, as Microsoft Sentinel gives
    them in an incident (both the current name and the one it replaced, since incidents carry either);
    priority decides between responders when an incident has alerts from more than one product: the
    incident goes to the first that matches, lowest number first; enrich names the fragment under
    modules/soar/workflows/templates/enrich that builds its ticket sections, and defaults to the
    fragment named after the key; title_prefix is put before the title of every ticket the responder
    raises; destination names one of ticket_destinations for its tickets, and unset, they go where new
    tickets go; confidential marks a responder whose alerts' detail sync keeps off any ticket another
    responder raised, and whose incidents the incident table's rows mark as confidential. Unset means
    the seven that modules/soar comes with: default, identity, endpoint, email, cloud, purview and
    xdr, with purview's tickets titled Confidential.
  EOT
  type = map(object({
    enrich       = optional(string)
    products     = optional(list(string), [])
    priority     = optional(number, 100)
    title_prefix = optional(string)
    destination  = optional(string)
    confidential = optional(bool, false)
  }))
  default = null
}

variable "role_assignment_wait" {
  description = "How long to wait after the role assignments before creating the automation rules, which Microsoft Sentinel refuses until it may run the dispatcher. Unset means 60s."
  type        = string
  default     = null
}

variable "sentinel_api_version" {
  description = "API version of the Microsoft Sentinel REST API the Logic Apps comment on incidents and run playbooks with. Unset means 2025-09-01."
  type        = string
  default     = null
}

variable "sentinel_automation_principal_object_id" {
  description = "Object id, in this tenant, of Microsoft Sentinel's own service principal (Azure Security Insights), which runs playbooks. Left unset, it is looked up in Microsoft Entra ID, which the deploying identity must be allowed to read; set it when it is not."
  type        = string
  default     = null
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "skipped" {
  description = <<-EOT
    The incidents no ticket is raised for, by design. products lists alert product names, as
    Microsoft Sentinel gives them in an incident (the current name and the one it replaced, since
    incidents carry either), matched whatever the case. An incident is left without a ticket only
    when every one of its alerts comes from a product named here: one alert from any other product
    and it is ticketed, by the responder it would have gone to anyway, so a product can stay in its
    route in responders and be named here too. A label route:skipped on an incident does the same
    for that one incident. The skipped Logic App comments on the incident, writes a skipped row to
    the incident table and marks the ledger, and never closes the incident. Unset means no product
    is skipped.
  EOT
  type = object({
    products = optional(list(string), [])
  })
  default = null
}

variable "storage_api_version" {
  description = "Version of the Azure Table storage REST API the Logic Apps read and write the ledger with (the x-ms-version header). Unset means 2019-02-02."
  type        = string
  default     = null
}

variable "storage_arm_api_version" {
  description = "API version the ledger storage account's table address is read with, through Azure Resource Manager."
  type        = string
  default     = "2023-05-01"
}

variable "sweep" {
  description = <<-EOT
    Settings for the sweep, the timer that finds incidents whose ticket is missing or out of step and
    drives them through the dispatcher again. Each one left unset takes the value in brackets.
      enabled           Whether the timer runs (true).
      interval_minutes  How often it runs (15).
      lookback_days     How far back it reads incidents, and how long it goes on trying one that
                        stays out of step (7).
      grace_minutes     How long an incident may sit after its last change before the sweep drives it
                        (20). Keep it longer than claim_stale_minutes, so a run in progress is left
                        alone.
      batch_size        The most incidents one sweep drives (20).
      retry_cap_minutes The longest it waits between two tries of one incident (240). The waits
                        start at grace_minutes and double up to this.
  EOT
  type = object({
    enabled           = optional(bool)
    interval_minutes  = optional(number)
    lookback_days     = optional(number)
    grace_minutes     = optional(number)
    batch_size        = optional(number)
    retry_cap_minutes = optional(number)
  })
  default = {}
}

variable "ticket_destinations" {
  description = "Places other than where new tickets go that a ticket can be raised in, keyed by the name a caller or a responder gives, each a Jira project, and how an issue there is made and closed: see Destinations in modules/soar's README. A responder's destination must be one of these. Unset means none."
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
  default = null
}

variable "ticket_identity_api_version" {
  description = "API version the ticket identity is created with. Unset means 2025-05-31-preview, the first that takes an assignment restriction. An earlier one, such as 2024-11-30, creates the identity without one, and ticket_identity_assignment_restrictions must then be empty."
  type        = string
  default     = null
}

variable "ticket_identity_assignment_restrictions" {
  description = "The resource types the ticket identity can be assigned to. Unset means Logic Apps and nothing else (Microsoft.Logic/workflows), so an identity the ticket system trusts cannot be put on another kind of resource, such as a virtual machine, by someone who may assign identities. Each entry is a resource provider (Microsoft.Logic) or a full resource type (Microsoft.Logic/workflows). Empty sets no restriction. Assignment restrictions are an Azure preview feature."
  type        = list(string)
  default     = null
}

variable "ticket_identity_isolation_scope" {
  description = "Where the ticket identity can be assigned. Unset means Regional, which keeps it to resources in its own region and to global ones; None lifts that."
  type        = string
  default     = null
}

variable "watch" {
  description = <<-EOT
    Settings for watch, the timer that runs a new ticket's incident through the dispatcher again a
    set number of minutes after the ticket opened, so the ticket is told of the alerts and entities
    Microsoft Sentinel adds after it opens. Each one left unset takes the value in brackets.
      enabled           Whether the timer runs (true).
      interval_minutes  How often it runs (5).
      offsets_minutes   How long after a ticket opened, in minutes, its incident is run through
                        again: once for each ([5, 15, 35, 75]).
  EOT
  type = object({
    enabled          = optional(bool)
    interval_minutes = optional(number)
    offsets_minutes  = optional(list(number))
  })
  default = {}
}
