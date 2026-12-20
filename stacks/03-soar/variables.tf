variable "automation_rule_order" {
  description = "Where the three ticket automation rules run among the workspace's automation rules: they take this number and the two after it. Lower runs first."
  type        = number
  default     = 100

  validation {
    condition     = var.automation_rule_order >= 1 && var.automation_rule_order <= 998 && floor(var.automation_rule_order) == var.automation_rule_order
    error_message = "automation_rule_order must be a whole number from 1 to 998."
  }
}

variable "claim_stale_minutes" {
  description = "How long a claim may sit on the ledger with no ticket before the dispatcher lets another run take it over. Longer than a responder ever takes, shorter than you would wait for a ticket."
  type        = number
  default     = 15

  validation {
    condition     = var.claim_stale_minutes >= 5 && var.claim_stale_minutes <= 1440
    error_message = "claim_stale_minutes must be between 5 and 1440."
  }
}

variable "cost_centre" {
  description = "Cost centre, for the tag module."
  type        = string
  default     = "soc"
}

variable "default_responder" {
  description = "The responder an incident goes to when no route names one of its products. It must be a key of responders."
  type        = string
  default     = "default"

  validation {
    condition     = contains(keys(var.responders), var.default_responder)
    error_message = "default_responder must be one of the keys of responders."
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

variable "jira_audience" {
  description = "The audience the Jira ticket identity asks Microsoft Entra ID for a token for, which the Forge app in apps/jira is told to expect: the application ID URI of an app registration that stands for the Jira site, such as api://<application id>. Needed when jira_web_trigger_url is set."
  type        = string
  default     = ""

  validation {
    condition     = var.jira_web_trigger_url == "" || length(trimspace(var.jira_audience)) > 0
    error_message = "jira_audience must be set when jira_web_trigger_url is: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }
}

variable "jira_close_resolution" {
  description = "The resolution set on an issue when it is closed, for a workflow whose closing transition asks for one. Empty sets none."
  type        = string
  default     = ""
}

variable "jira_close_status" {
  description = "The status an issue is moved to when its incident is closed. Empty takes the first transition the issue's workflow offers into a status in the Done category."
  type        = string
  default     = ""
}

variable "jira_issue_type" {
  description = "The type of issue raised for an incident, as the project names it."
  type        = string
  default     = "Task"
}

variable "jira_labels" {
  description = "Labels put on every issue raised. A Jira label holds no spaces."
  type        = list(string)
  default     = ["sentinel-incident"]

  validation {
    condition     = alltrue([for label in var.jira_labels : can(regex("^\\S{1,255}$", label))])
    error_message = "A Jira label is 1 to 255 characters with no spaces."
  }
}

variable "jira_priority_map" {
  description = "The priority an issue takes for each Microsoft Sentinel severity, by the priority's name in Jira. A severity that is not listed sets none, and Jira gives the issue its default."
  type        = map(string)
  default = {
    High          = "High"
    Medium        = "Medium"
    Low           = "Low"
    Informational = "Lowest"
  }
}

variable "jira_project" {
  description = "The key of the Jira project issues are raised in, such as SOC. Needed when jira_web_trigger_url is set."
  type        = string
  default     = ""

  validation {
    condition     = var.jira_project == "" || can(regex("^[A-Z][A-Z0-9_]{1,19}$", var.jira_project))
    error_message = "jira_project must be a project key: 2 to 20 capital letters, digits and underscores, starting with a letter."
  }

  validation {
    condition     = var.jira_web_trigger_url == "" || var.jira_project != ""
    error_message = "jira_project must be set when jira_web_trigger_url is."
  }
}

variable "jira_reopen_status" {
  description = "The status an issue is moved to when its incident is opened again. Empty takes the first transition the issue's workflow offers into a status in the In Progress category, or failing that a To Do one."
  type        = string
  default     = ""
}

variable "jira_web_trigger_url" {
  description = "Address of the web trigger of the Forge app in apps/jira, as forge webtrigger create prints it. Setting it is what makes Jira part of the deployment: empty, the default, deploys no Jira ticket Logic App. The address is not a credential, since the app answers only a caller that proves who it is, but there is no reason to publish it."
  type        = string
  default     = ""

  validation {
    condition     = var.jira_web_trigger_url == "" || can(regex("^https://[^/\\s]+(/\\S*)?$", var.jira_web_trigger_url))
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
  description = "Azure region for the Logic Apps, the connection and the ticket identity. Use the region of the Sentinel workspace."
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
    priority decides between responders when an incident has alerts from more than one product, lowest
    first; enrich names the fragment under workflows/templates/enrich that builds its ticket
    sections, and defaults to the fragment named after the key.
  EOT
  type = map(object({
    enrich   = optional(string)
    products = optional(list(string), [])
    priority = optional(number, 100)
  }))
  default = {
    default = {}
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
      ]
    }
  }
}

variable "role_assignment_wait" {
  description = "How long to wait after the role assignments before creating the automation rules, which Microsoft Sentinel refuses until it may run the dispatcher."
  type        = string
  default     = "60s"
}

variable "sentinel_api_version" {
  description = "API version of the Microsoft Sentinel REST API the Logic Apps comment on incidents and run playbooks with."
  type        = string
  default     = "2025-09-01"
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

variable "servicenow_audience" {
  description = "The audience the ServiceNow ticket identity asks Microsoft Entra ID for a token for, as ServiceNow's OIDC provider expects it: usually the application ID URI of the app registration that stands for the ServiceNow instance, such as api://<application id>. Needed when servicenow_instance_url is set."
  type        = string
  default     = ""

  validation {
    condition     = var.servicenow_instance_url == "" || length(trimspace(var.servicenow_audience)) > 0
    error_message = "servicenow_audience must be set when servicenow_instance_url is: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }
}

variable "servicenow_close_fields" {
  description = "Fields set on a ticket when its incident is closed. Defaults to the stock closed state of Security Incident Response; an instance that insists on more, such as a close code, takes it here."
  type        = map(string)
  default     = { state = "3" }
}

variable "servicenow_close_note_field" {
  description = "The field the closing note is written to."
  type        = string
  default     = "close_notes"
}

variable "servicenow_field_defaults" {
  description = "Fields set on every ticket the Logic App creates, such as an assignment group or a contact type. A value for a choice field must be one the instance has, or ServiceNow leaves the field blank."
  type        = map(string)
  default     = {}
}

variable "servicenow_instance_url" {
  description = "Address of the ServiceNow instance, such as https://example.service-now.com, with no trailing slash. Setting it is what makes ServiceNow part of the deployment: empty, the default, deploys no ServiceNow ticket Logic App."
  type        = string
  default     = ""

  validation {
    condition     = var.servicenow_instance_url == "" || can(regex("^https://[^/]+$", var.servicenow_instance_url))
    error_message = "servicenow_instance_url must be https://<host> with no path and no trailing slash."
  }

  validation {
    condition     = var.servicenow_instance_url != "" || var.jira_web_trigger_url != ""
    error_message = "No ticket system is configured, so there is nowhere to raise a ticket: set servicenow_instance_url, jira_web_trigger_url, or both."
  }
}

variable "servicenow_note_field" {
  description = "The field an update is written to as a note."
  type        = string
  default     = "work_notes"
}

variable "servicenow_reopen_fields" {
  description = "Fields set on a ticket when its incident is opened again. Defaults to the stock Analysis state of Security Incident Response."
  type        = map(string)
  default     = { state = "16" }
}

variable "servicenow_severity_field" {
  description = "The field the incident's severity is written to."
  type        = string
  default     = "severity"
}

variable "servicenow_severity_map" {
  description = "The value the severity field takes for each Microsoft Sentinel severity. A severity that is not listed is sent empty."
  type        = map(string)
  default = {
    High          = "1"
    Medium        = "2"
    Low           = "3"
    Informational = "3"
  }
}

variable "servicenow_table" {
  description = "The ServiceNow table tickets are raised in. sn_si_incident is Security Incident Response; incident is the ordinary incident table."
  type        = string
  default     = "sn_si_incident"
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "storage_api_version" {
  description = "Version of the Azure Table storage REST API the Logic Apps read and write the ledger with (the x-ms-version header)."
  type        = string
  default     = "2019-02-02"
}

variable "storage_arm_api_version" {
  description = "API version the ledger storage account's table address is read with, through Azure Resource Manager."
  type        = string
  default     = "2023-05-01"
}

variable "sweep" {
  description = <<-EOT
    Settings for the sweep, the timer that finds incidents whose ticket is missing or out of step and
    drives them through the dispatcher again.
      enabled           Whether the timer runs.
      interval_minutes  How often it runs.
      lookback_days     How far back it reads incidents.
      grace_minutes     How long an incident may sit after its last change before the sweep drives it.
                        Keep it longer than claim_stale_minutes, so a run in progress is left alone.
      batch_size        The most incidents one sweep drives.
  EOT
  type = object({
    enabled          = optional(bool, true)
    interval_minutes = optional(number, 15)
    lookback_days    = optional(number, 7)
    grace_minutes    = optional(number, 20)
    batch_size       = optional(number, 20)
  })
  default = {}

  validation {
    condition     = var.sweep.interval_minutes >= 5 && var.sweep.lookback_days >= 1 && var.sweep.lookback_days <= 30 && var.sweep.batch_size >= 1 && var.sweep.batch_size <= 100
    error_message = "The sweep runs at most every 5 minutes, looks back 1 to 30 days and drives 1 to 100 incidents a run."
  }

  validation {
    condition     = var.sweep.grace_minutes > var.claim_stale_minutes
    error_message = "sweep.grace_minutes must be longer than claim_stale_minutes, so the sweep leaves a run in progress alone."
  }
}

variable "ticket_system" {
  description = "The ticket system new tickets are raised in: servicenow or jira. Empty, the default, takes the one that is configured (a ticket system is configured by giving its address: servicenow_instance_url or jira_web_trigger_url). With both configured it must be set. A ticket that is already open stays where it was raised: the ledger holds each ticket's system, and changes are told to that one."
  type        = string
  default     = ""

  validation {
    condition     = contains(["", "servicenow", "jira"], var.ticket_system)
    error_message = "ticket_system must be servicenow, jira or empty."
  }

  validation {
    condition     = var.ticket_system != "" || var.servicenow_instance_url == "" || var.jira_web_trigger_url == ""
    error_message = "With ServiceNow and Jira both configured, ticket_system must name the one new tickets are raised in."
  }

  validation {
    condition     = (var.ticket_system != "servicenow" || var.servicenow_instance_url != "") && (var.ticket_system != "jira" || var.jira_web_trigger_url != "")
    error_message = "ticket_system names a ticket system that is not configured: set servicenow_instance_url for servicenow, or jira_web_trigger_url for jira."
  }
}
