variable "address_space" {
  description = "Address space of the virtual network this stack builds, as one CIDR prefix. The two subnets below must be inside it."
  type        = string
  default     = "10.40.0.0/22"
}

variable "allow_runner_ip" {
  description = "Let the public IP of whatever runs Terraform reach the storage account the workflows are uploaded to. On by default, because the upload is how a workflow reaches its app. Turn it off for a machine inside the network. A storage firewall ignores an address rule for a caller in the account's own region, so a runner hosted in that region needs a path inside the network instead."
  type        = bool
  default     = true
}

variable "app_call_audience" {
  description = "api://<application id> of the app registration that stands for calls between the apps, as this stack's prerequisites folder gives it (its output app_call_audience). A caller asks Microsoft Entra ID for a token for it, and a callee accepts no other. It is an audience and nothing more: it has no secret, and nothing signs in as it. Required with app_call_authentication = entra_id, the default, and not used with signed_url. An empty string counts as not given."
  type        = string
  default     = null

  validation {
    condition     = var.app_call_audience == null || var.app_call_audience == "" || can(regex("^api://[0-9a-fA-F-]{36}$", var.app_call_audience))
    error_message = "app_call_audience must be api://<application id>, as the prerequisites folder gives it."
  }
}

variable "app_call_authentication" {
  description = "How one app calls another. entra_id (the default): the caller posts to the callee's own address with a Microsoft Entra ID token for its own identity, and the callee lets in only the apps that call it. Nothing is asked of Azure Resource Manager and no address carries a signature. It needs app_call_audience, from this stack's prerequisites folder. signed_url: the caller asks Azure Resource Manager for the callee's callback URL, which carries a signature, and posts to it. It needs no prerequisites, but Azure throttles that request for a whole subscription, so under a burst of incidents a call waits for minutes. No secret is stored either way."
  type        = string
  default     = "entra_id"

  validation {
    condition     = contains(["signed_url", "entra_id"], var.app_call_authentication)
    error_message = "app_call_authentication must be signed_url or entra_id."
  }

  validation {
    condition     = var.app_call_authentication != "entra_id" || try(length(var.app_call_audience) > 0, false)
    error_message = "app_call_audience must be given when app_call_authentication is entra_id, the default: apply this stack's prerequisites folder and pass its output app_call_audience. Or set app_call_authentication to signed_url, which needs none."
  }
}

variable "application_insights_daily_data_cap_gb" {
  description = "The most the apps' Application Insights component takes in a day, in GB. Null sets no cap of its own: its data is kept in the Sentinel workspace, and the workspace's daily cap applies to it."
  type        = number
  default     = null
}

variable "ase_subnet_prefix" {
  description = "Address prefix of the App Service Environment's subnet. Microsoft recommends a /24."
  type        = string
  default     = "10.40.0.0/24"
}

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

variable "connectors_service_tag" {
  description = "The service tag the apps may reach Microsoft's managed connectors on, for the Microsoft Sentinel connector behind the dispatcher's trigger. AzureConnectors (the default) is every region's. Name your own region's, such as AzureConnectors.UKSouth, to narrow it."
  type        = string
  default     = "AzureConnectors"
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

variable "deny_other_outbound" {
  description = "Deny every outbound destination the two subnets' rules do not name. On by default. Turn it off only to find out what a new workflow needs to reach, then name it and turn this back on."
  type        = bool
  default     = true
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

variable "diagnostic_log_categories" {
  description = "The log categories each app sends to the Sentinel workspace. WorkflowRuntime is the run history (the LogicAppWorkflowRuntime table), and AppServiceIPSecAuditLogs is what each app's firewall let in or turned away. Empty sends every category, which adds the host's own logs (FunctionAppLogs): in the live proof they were about six times the size of the run history, and they count towards the workspace's daily cap."
  type        = list(string)
  default     = ["WorkflowRuntime", "AppServiceIPSecAuditLogs"]
}

variable "incident_table_name" {
  description = "Name of the custom log table the Logic Apps write incident rows to, as 01-platform created it."
  type        = string
  default     = "SocIncidents_CL"
}

variable "intake_allowed_caller_ips" {
  description = "Address ranges allowed to call intake as well as Azure Monitor's action groups, which are always let in from the ActionGroup service tag. Empty (the default) lets in nobody else. Each range is let through the App Service Environment subnet's network security group and intake's own access restriction, and a caller still needs the trigger's signed URL."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for address in var.intake_allowed_caller_ips : can(cidrhost(address, 0))])
    error_message = "Each of intake_allowed_caller_ips must be an address range, such as 203.0.113.0/24 or 203.0.113.7/32."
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
  description = "Azure region for everything this stack creates: the network, the App Service Environment, the apps, the connection and the ticket identity. Use the region of the Sentinel workspace."
  type        = string
  default     = "uksouth"
}

variable "logs_ingestion_api_version" {
  description = "API version of the Logs Ingestion API the Logic Apps post incident rows with."
  type        = string
  default     = "2023-01-01"
}

variable "monitor_private_link" {
  description = "Build an Azure Monitor private link scope, and send incident rows, workspace queries and the apps' telemetry through its private endpoint, with no outbound rule to Azure Monitor's public addresses. false builds none: the apps reach Azure Monitor's public endpoints signed in with Microsoft Entra ID, through the outbound rule for the AzureMonitor service tag. Use true only where this network keeps its private DNS to itself: the scope's zones answer for every Azure Monitor resource. Set it before the first apply: switched on later, incident rows are refused for some minutes."
  type        = bool
  default     = false
}

variable "monitor_private_link_scope_id" {
  description = "The resource id of an Azure Monitor private link scope the estate already has, read only with monitor_private_link = true. The stack then builds no scope of its own: it adds the workspace, the data collection endpoint and the Application Insights component to this one, and connects its private endpoint to it. The scope's access modes are left as they are. It may be in another subscription and resource group. Whatever runs Terraform needs Microsoft.Insights/PrivateLinkScopes/ScopedResources/Write and Microsoft.Insights/PrivateLinkScopes/PrivateEndpointConnectionsApproval/action on it. null (the default) builds a scope for this stack alone."
  type        = string
  default     = null

  validation {
    condition     = var.monitor_private_link_scope_id == null || can(regex("^(?i)/subscriptions/[0-9a-f-]{36}/resourceGroups/[^/]+/providers/microsoft\\.insights/privateLinkScopes/[^/]+$", var.monitor_private_link_scope_id))
    error_message = "monitor_private_link_scope_id must be the resource id of a private link scope: /subscriptions/<id>/resourceGroups/<name>/providers/Microsoft.Insights/privateLinkScopes/<name>."
  }

  validation {
    condition     = var.monitor_private_link_scope_id == null || var.monitor_private_link
    error_message = "monitor_private_link_scope_id is read only with monitor_private_link = true."
  }
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "package_sas_type" {
  description = "How the read-only link an app takes its workflow from is signed. user_delegation (the default) uses no account key, and needs the Azure CLI signed in as whatever runs Terraform. service is signed with the account key, so it turns shared key access on for the package account."
  type        = string
  default     = "user_delegation"
}

variable "plan_sku_name" {
  description = "Size of the App Service plan every app shares: an Isolated v2 size. I1v2 by default, or I1mv2 for twice the memory. An App Service Environment bills for one instance of this size for every hour it exists."
  type        = string
  default     = "I1v2"
}

variable "private_endpoint_subnet_prefix" {
  description = "Address prefix of the private endpoint subnet. With the default responders this stack creates 54 private endpoints: three for each of the fourteen apps' host storage, one for each of the ten apps that is called, the package account's and the ledger's."
  type        = string
  default     = "10.40.1.0/24"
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

variable "servicenow_audience" {
  description = "The audience the ticket identity asks Microsoft Entra ID for a token for, as ServiceNow's OIDC provider expects it: usually the application ID URI of the app registration that stands for the ServiceNow instance, such as api://<application id>."
  type        = string
  nullable    = false

  validation {
    condition     = length(trimspace(var.servicenow_audience)) > 0
    error_message = "servicenow_audience must be set: without it Microsoft Entra ID has nothing to issue the ticket identity a token for."
  }
}

variable "servicenow_close_fields" {
  description = "Fields set on a ticket when its incident is closed. Unset means { state = \"3\" }, the stock closed state of Security Incident Response; an instance that insists on more, such as a close code, takes it here."
  type        = map(string)
  default     = null
}

variable "servicenow_close_note_field" {
  description = "The field the closing note is written to. Unset means close_notes."
  type        = string
  default     = null
}

variable "servicenow_field_defaults" {
  description = "Fields set on every ticket the Logic App creates, such as an assignment group or a contact type. A value for a choice field must be one the instance has, or ServiceNow leaves the field blank."
  type        = map(string)
  default     = {}
}

variable "servicenow_instance_url" {
  description = "Address of the ServiceNow instance, such as https://example.service-now.com, with no trailing slash."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^https://[^/]+$", var.servicenow_instance_url))
    error_message = "servicenow_instance_url must be https://<host> with no path and no trailing slash."
  }
}

variable "servicenow_note_field" {
  description = "The field an update is written to as a note. Unset means work_notes."
  type        = string
  default     = null
}

variable "servicenow_reopen_fields" {
  description = "Fields set on a ticket when its incident is opened again. Unset means { state = \"16\" }, the stock Analysis state of Security Incident Response."
  type        = map(string)
  default     = null
}

variable "servicenow_severity_field" {
  description = "The field the incident's severity is written to. Unset means severity."
  type        = string
  default     = null
}

variable "servicenow_severity_map" {
  description = "The value the severity field takes for each Microsoft Sentinel severity. A severity that is not listed is sent empty. Unset means High 1, Medium 2, Low 3 and Informational 3."
  type        = map(string)
  default     = null
}

variable "servicenow_table" {
  description = "The ServiceNow table tickets are raised in. Unset means sn_si_incident, Security Incident Response; incident is the ordinary incident table."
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
  description = "Places other than where new tickets go that a ticket can be raised in, keyed by the name a caller or a responder gives, each a ServiceNow table, and the fields a ticket there is given, such as a restricted assignment group: see Destinations in modules/soar's README. A responder's destination must be one of these. Unset means none."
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
  description = "The resource types the ticket identity can be assigned to. By default it is Microsoft.Web/sites and nothing else: the type of a Logic App Standard app, which is the type of every web app and function app as well. That is broader than on the get-started tier, where the type is Logic Apps alone, so who may assign the identity (Managed Identity Operator on it) is the control that matters here. Each entry is a resource provider (Microsoft.Web) or a full resource type (Microsoft.Web/sites). Empty sets no restriction."
  type        = list(string)
  default     = ["Microsoft.Web/sites"]
}

variable "ticket_identity_isolation_scope" {
  description = "Where the ticket identity can be assigned. Unset means Regional, which keeps it to resources in its own region and to global ones; None lifts that."
  type        = string
  default     = null
}

variable "ticket_system_address_prefixes" {
  description = "Where the apps may reach the ticket system on HTTPS. Required, so that the one rule that lets traffic leave for the internet is a decision and not a default. Name the address ranges ServiceNow publishes for your instance, such as [\"203.0.113.0/24\"], or one service tag: [\"Internet\"] is any public address, for an estate that filters outbound traffic at its own firewall. The rule is for the whole App Service Environment subnet."
  type        = list(string)

  validation {
    condition     = length(var.ticket_system_address_prefixes) > 0
    error_message = "ticket_system_address_prefixes must name at least one destination: the address ranges of the ServiceNow instance, or [\"Internet\"] for any public address."
  }

  validation {
    condition     = length(var.ticket_system_address_prefixes) < 2 || alltrue([for prefix in var.ticket_system_address_prefixes : can(cidrhost(prefix, 0))])
    error_message = "With more than one entry, each must be an address range such as 203.0.113.0/24. A network security group rule takes one service tag or several address ranges, not both."
  }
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
