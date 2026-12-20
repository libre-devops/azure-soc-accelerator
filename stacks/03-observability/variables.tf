variable "alert_email_addresses" {
  description = "Email addresses the action group notifies when an alert fires. Empty by default, which leaves the action group with no receiver: the alerts still deploy and fire, but an alert with no receiver only shows in the Azure portal (Monitor, Alerts) and notifies nobody. Set the addresses in a tfvars file (git ignores them) or in TF_VAR_alert_email_addresses, never in the repository."
  type        = list(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for a in var.alert_email_addresses : can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", a))])
    error_message = "Every entry in alert_email_addresses must be an email address."
  }

  validation {
    condition     = length(distinct([for a in var.alert_email_addresses : lower(a)])) == length(var.alert_email_addresses)
    error_message = "alert_email_addresses must not list the same address twice."
  }
}

variable "alert_evaluation_frequency" {
  description = "How often every alert rule runs its query, as an ISO 8601 duration. Each enabled rule is billed per month at a price set by this frequency, so a faster check costs more (see the README). PT1M is not offered: it is the dearest frequency, and Azure Monitor rewrites a one-minute rule's query, which fails for some query operations."
  type        = string
  default     = "PT15M"

  validation {
    condition     = contains(["PT5M", "PT10M", "PT15M", "PT30M", "PT45M", "PT1H", "PT2H", "PT3H", "PT4H", "PT5H", "PT6H", "P1D"], var.alert_evaluation_frequency)
    error_message = "alert_evaluation_frequency must be one of PT5M, PT10M, PT15M, PT30M, PT45M, PT1H, PT2H, PT3H, PT4H, PT5H, PT6H or P1D."
  }
}

variable "alert_incident_without_ticket_enabled" {
  description = "Run the severity 1 alert \"An incident has no ticket\": an open Microsoft Sentinel incident older than the grace period has no \"opened\" row in SocIncidents_CL."
  type        = bool
  default     = true
  nullable    = false
}

variable "alert_logic_app_run_failed_enabled" {
  description = "Run the severity 2 alert \"A Logic App run failed\": a Logic App run ended Failed, TimedOut or Aborted, from the Logic Apps' own runtime diagnostics."
  type        = bool
  default     = true
  nullable    = false
}

variable "alert_sentinel_health_enabled" {
  description = "Run the severity 1 alert \"Sentinel could not run a playbook or rule\": SentinelHealth recorded an automation rule run or a playbook trigger that did not succeed."
  type        = bool
  default     = true
  nullable    = false
}

variable "alert_unfinished_claim_enabled" {
  description = "Run the severity 2 alert \"A claim never finished\": an incident's latest SocIncidents_CL row is \"claimed\" or \"dispatched\" and older than the grace period."
  type        = bool
  default     = true
  nullable    = false
}

variable "alert_window_duration" {
  description = "How much data each run of the failed run and Sentinel health alerts reads, as an ISO 8601 duration. It must not be shorter than alert_evaluation_frequency, or events between two runs are never read. Longer than the frequency, the default, it also reads Logic App diagnostics that reach the workspace after the run that should have seen them; the alerts resolve themselves, so an event read twice still raises one alert, which stays open until a whole window passes without one. The two open item alerts read open_item_lookback instead."
  type        = string
  default     = "PT30M"

  validation {
    condition     = contains(["PT5M", "PT10M", "PT15M", "PT30M", "PT45M", "PT1H", "PT2H", "PT3H", "PT4H", "PT5H", "PT6H", "P1D", "P2D"], var.alert_window_duration)
    error_message = "alert_window_duration must be one of PT5M, PT10M, PT15M, PT30M, PT45M, PT1H, PT2H, PT3H, PT4H, PT5H, PT6H, P1D or P2D."
  }

  validation {
    condition     = lookup(local.duration_minutes, var.alert_window_duration, 0) >= lookup(local.duration_minutes, var.alert_evaluation_frequency, 0)
    error_message = "alert_window_duration must not be shorter than alert_evaluation_frequency, or events between two runs are never read."
  }
}

variable "cost_centre" {
  description = "Cost centre, for the tag module."
  type        = string
  default     = "soc"
}

variable "dashboard_api_version" {
  description = "api-version for Microsoft.Portal/dashboards, passed to the dashboard module. Every version of this API is a preview."
  type        = string
  default     = "2025-04-01-preview"

  validation {
    condition     = can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}(-preview)?$", var.dashboard_api_version))
    error_message = "dashboard_api_version must be an Azure api-version such as 2025-04-01-preview."
  }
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

variable "grace_period_minutes" {
  description = "How many minutes an incident may wait for its ticket, and a claimed or dispatched incident for its next step, before the dashboard and the alerts count it. Long enough for the dispatcher, a responder and the ticket system to finish a normal run."
  type        = number
  default     = 20
  nullable    = false

  validation {
    condition     = floor(var.grace_period_minutes) == var.grace_period_minutes && var.grace_period_minutes >= 5
    error_message = "grace_period_minutes must be a whole number of minutes, at least 5."
  }

  validation {
    condition     = var.grace_period_minutes < lookup(local.duration_minutes, var.open_item_lookback, 0)
    error_message = "grace_period_minutes must be shorter than open_item_lookback, or no incident is ever old enough to count."
  }
}

variable "loc" {
  description = "Short region code used in resource names."
  type        = string
  default     = "uks"
}

variable "location" {
  description = "Azure region for the dashboard and the scheduled query rules. The action group is global."
  type        = string
  default     = "uksouth"
}

variable "no_ticket_accounted_stages" {
  description = "The SocIncidents_CL stages that mean an incident has been dealt with, for the \"incidents with no ticket\" panel and alert. By default a ticket was opened, or the incident was linked to another incident's ticket (\"linked\", kept for the merge Logic App, which nothing writes yet). \"skipped\" is left out on purpose: the dispatcher only skips an incident that is closed, a closed incident is never listed, and counting the row would hide an incident that was skipped, then opened again and still has no ticket."
  type        = list(string)
  default     = ["opened", "linked"]
  nullable    = false

  validation {
    condition = length(var.no_ticket_accounted_stages) > 0 && alltrue([
      for s in var.no_ticket_accounted_stages : contains(["received", "claimed", "duplicate", "skipped", "dispatched", "opened", "noted", "closed", "linked", "failed", "redriven"], s)
    ])
    error_message = "no_ticket_accounted_stages must be a non-empty list of SocIncidents_CL stages: received, claimed, duplicate, skipped, dispatched, opened, noted, closed, linked, failed or redriven."
  }
}

variable "open_item_lookback" {
  description = "How far back the \"incidents with no ticket\" and \"claims that never finished\" alerts and panels read, as an ISO 8601 duration. An incident older than this drops out of both. It must be at least alert_window_duration; P2D, the default, is the longest query time range a scheduled query rule accepts."
  type        = string
  default     = "P2D"

  validation {
    condition     = contains(["PT5M", "PT10M", "PT15M", "PT20M", "PT30M", "PT45M", "PT1H", "PT2H", "PT3H", "PT4H", "PT5H", "PT6H", "P1D", "P2D"], var.open_item_lookback)
    error_message = "open_item_lookback must be one of PT5M, PT10M, PT15M, PT20M, PT30M, PT45M, PT1H, PT2H, PT3H, PT4H, PT5H, PT6H, P1D or P2D."
  }

  validation {
    condition     = lookup(local.duration_minutes, var.open_item_lookback, 0) >= lookup(local.duration_minutes, var.alert_window_duration, 0)
    error_message = "open_item_lookback must not be shorter than alert_window_duration: Azure Monitor refuses a query time range shorter than the window."
  }
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "resource_graph_api_version" {
  description = "api-version for the Azure Resource Graph query that finds the resources the dashboard pins."
  type        = string
  default     = "2024-04-01"

  validation {
    condition     = can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}(-preview)?$", var.resource_graph_api_version))
    error_message = "resource_graph_api_version must be an Azure api-version such as 2024-04-01."
  }
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "soar_resource_group_name" {
  description = "Resource group the SOAR stack deploys its Logic Apps to, whose resources the dashboard's Logic Apps section pins by role. Null (the default) is the SOAR stack's resource group, by the naming convention; set it to the same value as 01-platform's."
  type        = string
  default     = null
}
