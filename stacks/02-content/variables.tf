variable "activity_log_categories" {
  description = "Activity log categories the subscription diagnostic setting exports. All eight by default: Administrative holds every create, update, delete and role assignment, and the rest are small."
  type        = list(string)
  default     = ["Administrative", "Alert", "Autoscale", "Policy", "Recommendation", "ResourceHealth", "Security", "ServiceHealth"]

  validation {
    condition = length(var.activity_log_categories) > 0 && alltrue([
      for c in var.activity_log_categories : contains(["Administrative", "Alert", "Autoscale", "Policy", "Recommendation", "ResourceHealth", "Security", "ServiceHealth"], c)
    ])
    error_message = "activity_log_categories must be a non-empty list of Administrative, Alert, Autoscale, Policy, Recommendation, ResourceHealth, Security and ServiceHealth."
  }
}

variable "activity_log_subscription_ids" {
  description = "Resource ids (/subscriptions/<id>) of the subscriptions whose activity log is exported to the workspace. Empty (the default) means the subscription that holds the workspace. The identity that applies the stack needs Microsoft.Insights/diagnosticSettings/write on each one; Contributor or Monitoring Contributor grants it."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for id in var.activity_log_subscription_ids : can(regex("^/subscriptions/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", id))])
    error_message = "Every entry in activity_log_subscription_ids must be a subscription resource id, /subscriptions/<guid>, with nothing after it."
  }
}

variable "content_hub_solutions" {
  description = <<DESC
Microsoft Sentinel Content Hub solutions to install, keyed by the package content id
(publisherId.offerId from the solution's SolutionMetadata.json in the Azure/Azure-Sentinel
repository). A solution installs templates: analytics rule, workbook and playbook templates and a
data connector page. None of them runs or ingests until it is turned on. The default is three
solutions that need no licence and no directory role: Azure Activity, Sentinel SOAR Essentials and
SOC Handbook.

Per solution, expected_version fails the plan when the catalog serves a different version (a change
gate, not a version selector), and allow_deprecated installs a package the catalog flags deprecated.
Installing needs Microsoft Sentinel Contributor on the workspace.
DESC
  type = map(object({
    expected_version = optional(string)
    allow_deprecated = optional(bool, false)
  }))
  default = {
    "azuresentinel.azure-sentinel-solution-azureactivity"            = {}
    "azuresentinel.azure-sentinel-solution-sentinelsoaressentials"   = {}
    "microsoftsentinelcommunity.azure-sentinel-solution-sochandbook" = {}
  }
}

variable "cost_centre" {
  description = "Cost centre, for the tag module."
  type        = string
  default     = "soc"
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

variable "enable_activity_log" {
  description = "Export the Azure activity log of each subscription in activity_log_subscription_ids to the workspace (the AzureActivity table), with a subscription diagnostic setting. On by default: AzureActivity is free to ingest into Microsoft Sentinel and needs no licence or directory role. Azure refuses a second setting that sends the same category from the same subscription to the same workspace, so turn this off if one already exists."
  type        = bool
  default     = true
}

variable "enable_defender_for_cloud_connector" {
  description = "Connect Microsoft Defender for Cloud alerts from the subscription that holds the workspace (SecurityAlert, free to ingest). Off by default: alerts come only from a paid Defender for Cloud plan on that subscription, so without one the connector delivers nothing. It needs no directory role."
  type        = bool
  default     = false
}

variable "enable_defender_xdr_connector" {
  description = "Connect Microsoft Defender XDR incidents and their alerts (SecurityIncident and SecurityAlert, free to ingest). Off by default: it needs a Microsoft Defender XDR licence on the tenant (Azure refuses it with InvalidLicense otherwise) and the identity that applies the stack must be Security Administrator or Global Administrator in Microsoft Entra ID. Leave it off on a workspace connected to the Microsoft Defender portal, where the portal owns this connector."
  type        = bool
  default     = false
}

variable "enable_entra_id_connector" {
  description = "Connect Microsoft Entra ID Protection alerts (SecurityAlert, free to ingest). Off by default: the identity that applies the stack must be Security Administrator or Global Administrator in Microsoft Entra ID, and the alerts need Microsoft Entra ID P2. Sign-in and audit logs are not part of this connector: they reach the workspace through a tenant diagnostic setting, which this stack does not create."
  type        = bool
  default     = false
}

variable "enable_insider_risk_connector" {
  description = "Connect Microsoft Purview Insider Risk Management alerts (SecurityAlert). Off by default: the tenant needs Insider Risk Management (Microsoft 365 E5, or the Compliance or Insider Risk Management add-on) with policies that raise alerts, Export alerts must be turned on in its settings, and the identity that applies the stack must be Security Administrator or Global Administrator in Microsoft Entra ID. The connector brings in alerts, not incidents: docs/defender-testing.md says what turns them into incidents."
  type        = bool
  default     = false
}

variable "enable_microsoft_365_connector" {
  description = "Connect the Microsoft 365 audit log for Exchange, SharePoint and Teams (OfficeActivity, free to ingest). Off by default: the identity that applies the stack must be Security Administrator or Global Administrator in Microsoft Entra ID, and the tenant needs Microsoft 365."
  type        = bool
  default     = false
}

variable "enable_role_assignment_rule" {
  description = "Run the example analytics rule, which raises an incident for each role assignment written by a caller not on the approved deployers watchlist (watchlists/approved-deployers.csv). When false the rule is still deployed, disabled. Add the identities that deploy the estate to the watchlist first, or every deployment that assigns a role raises an incident."
  type        = bool
  default     = true
}

variable "enable_threat_intelligence_connector" {
  description = "Import Microsoft's threat intelligence indicators (the Microsoft Defender Threat Intelligence emerging threat feed). Off by default: it needs no licence and no directory role, but the indicators are billed as ordinary ingestion. Needs threat_intelligence_lookback_date."
  type        = bool
  default     = false
}

variable "loc" {
  description = "Short region code used in resource names."
  type        = string
  default     = "uks"
}

variable "location" {
  description = "Azure region for the workbooks. The Content Hub installs follow the workspace's own region."
  type        = string
  default     = "uksouth"
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "rehearsal_automation_rule_order" {
  description = "Where the rehearsal rules' tagging automation rules run among the workspace's automation rules. It has to be lower than the order a SOAR stack gives its own rules (100 by default), so a rehearsal incident carries its route tag when the dispatcher reads it."
  type        = number
  default     = 10
  nullable    = false

  validation {
    condition     = var.rehearsal_automation_rule_order >= 1 && var.rehearsal_automation_rule_order <= 1000 && floor(var.rehearsal_automation_rule_order) == var.rehearsal_automation_rule_order
    error_message = "rehearsal_automation_rule_order must be a whole number from 1 to 1000."
  }
}

variable "rehearsal_rules" {
  description = <<DESC
The SOAR responders to keep a rehearsal rule for. Empty (the default) creates none. Each name adds
one scheduled analytics rule, created turned off, that raises a made-up alert carrying the kinds of
entity that responder reads, and one automation rule that tags the rule's incidents
route:<responder>, so the SOAR can be run end to end for that product in a tenant that does not
have it. `just rehearse <responder>` turns a rule on, follows its incident to a ticket, and turns it
off again. See rehearsal.tf and the README.

The names are the responders modules/soar ships: cloud, default, email, endpoint, identity, purview
and xdr.
DESC
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for key in var.rehearsal_rules : contains(keys(local.rehearsal_catalogue), key)])
    error_message = "rehearsal_rules may name only responders that have a rehearsal: cloud, default, email, endpoint, identity, purview and xdr."
  }
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "threat_intelligence_lookback_date" {
  description = "The earliest date, as an RFC3339 timestamp (for example 2026-01-01T00:00:00Z), from which the threat intelligence connector imports indicators. An earlier date imports more indicators and costs more. Required when enable_threat_intelligence_connector is true."
  type        = string
  default     = null

  validation {
    condition     = var.threat_intelligence_lookback_date == null || can(formatdate("YYYY", var.threat_intelligence_lookback_date))
    error_message = "threat_intelligence_lookback_date must be an RFC3339 timestamp, for example 2026-01-01T00:00:00Z."
  }

  validation {
    condition     = !var.enable_threat_intelligence_connector || var.threat_intelligence_lookback_date != null
    error_message = "Set threat_intelligence_lookback_date when enable_threat_intelligence_connector is true."
  }
}

variable "workbook_baseline_overrides" {
  description = "Changes to the workbooks the workbook module ships, keyed by the module's key for each. Four are deployed by default (incident-overview, identity-signin-analysis, ingestion-health and detection-activity): set enabled = false to drop one, for example identity-signin-analysis, which reads Entra ID sign-in logs this stack does not collect. The module ships eleven more that are off by default: naming one, for example shift-handover, adds it."
  type = map(object({
    enabled      = optional(bool, true)
    display_name = optional(string)
    category     = optional(string)
    tags         = optional(map(string))
  }))
  default = {}
}

variable "workbooks" {
  description = "More workbooks, keyed by a label that is also the display name unless display_name is set. data_json is the workbook body from the portal's Advanced Editor (the Gallery Template form). The workbook module derives a stable name from the label and points the workbook at the workspace."
  type = map(object({
    data_json    = string
    display_name = optional(string)
    description  = optional(string)
    category     = optional(string, "sentinel")
    tags         = optional(map(string))
  }))
  default = {}

  validation {
    condition     = alltrue([for w in values(var.workbooks) : can(jsondecode(w.data_json))])
    error_message = "Every workbook's data_json must be valid JSON."
  }
}
