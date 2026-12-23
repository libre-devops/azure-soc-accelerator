variable "app_host_suffix" {
  description = "What follows an app's name in its host name. For an External App Service Environment v3 it is <ASE name>.p.azurewebsites.net. Each app another app calls gets a private DNS zone named <app>.<this>."
  type        = string
  nullable    = false
}

variable "app_service_environment_id" {
  description = "Resource id of the App Service Environment v3 the apps run in. It must be External, because Microsoft Sentinel calls the dispatcher from outside the network, and it must allow private endpoints on its apps."
  type        = string
  nullable    = false
}

variable "app_settle_wait" {
  description = "How long to wait after the apps' diagnostic settings before deploying a workflow. Creating a diagnostic setting restarts an app's deployment service, and a deployment that lands then fails."
  type        = string
  default     = "60s"
  nullable    = false
}

variable "apps" {
  description = <<-EOT
    The apps to build, keyed by name: the output standard_apps of modules/soar, passed as it is.
      workflow_json        The app's one workflow.
      parameters_json      The app's parameters.json.
      connections          The connection names its connections.json needs.
      callees              The apps it calls. It is given the role to read each one's callback URL.
      identity             The identity setting of an app that signs in as something other than
                           itself, as a ticket Logic App does. Null gives the app its own identity.
      title                What the app is for, shown in the portal as its hidden-title tag.
      inbound_service_tag  The service tag its caller comes from, for an app that is called from
                           outside the network. Null lets no service tag in.
      inbound_ip_addresses Address ranges let in from outside the network as well, such as
                           203.0.113.0/24. Empty by default.
  EOT
  type = map(object({
    workflow_json   = string
    parameters_json = string
    connections     = list(string)
    callees         = list(string)
    title           = string

    identity = optional(object({
      type         = string
      identity_ids = optional(list(string))
    }))
    inbound_service_tag  = optional(string)
    inbound_ip_addresses = optional(list(string), [])
  }))
  nullable = false

  validation {
    condition     = alltrue(flatten([for app in values(var.apps) : [for callee in app.callees : contains(keys(var.apps), callee)]]))
    error_message = "Every app named in an app's callees must itself be in apps."
  }

  validation {
    condition     = alltrue(flatten([for app in values(var.apps) : [for address in app.inbound_ip_addresses : can(cidrhost(address, 0))]]))
    error_message = "Each of an app's inbound_ip_addresses must be an address range, such as 203.0.113.0/24 or 203.0.113.7/32."
  }
}

variable "dependency_ids" {
  description = "Resource ids the apps wait for before their first start: whatever must exist for an app to reach its host storage, such as the links of the storage DNS zones to the network."
  type        = list(string)
  default     = []
  nullable    = false
}

variable "diagnostic_log_categories" {
  description = "The log categories each app sends to the workspace. WorkflowRuntime is the run history (the LogicAppWorkflowRuntime table), and AppServiceIPSecAuditLogs is what each app's firewall let in or turned away. Empty sends every category, which adds the host's own logs (FunctionAppLogs): in the live proof they were about six times the size of the run history."
  type        = list(string)
  default     = ["WorkflowRuntime", "AppServiceIPSecAuditLogs"]
  nullable    = false
}

variable "location" {
  description = "Azure region for the plan, the apps, the storage accounts, the private endpoints and the connection. It is the region of the App Service Environment."
  type        = string
  nullable    = false
}

variable "log_analytics_workspace_id" {
  description = "Resource id of the Log Analytics workspace the apps' logs go to: the Microsoft Sentinel workspace."
  type        = string
  nullable    = false
}

variable "package_allowed_ip_addresses" {
  description = "Public IP addresses allowed to upload the workflows to the package storage account: whatever runs Terraform. Empty turns the account's public network access off, for a machine inside the network. A storage firewall ignores an address rule for a caller in the account's own region, so a runner hosted in that region needs a path inside the network."
  type        = list(string)
  default     = []
  nullable    = false
}

variable "package_role_wait" {
  description = "How long to wait after giving whatever runs Terraform its role on the package storage account before the first upload. A new role takes a while to be honoured by a storage account."
  type        = string
  default     = "180s"
  nullable    = false
}

variable "package_sas_type" {
  description = "How the read-only link an app takes its workflow from is signed. user_delegation (the default) uses no account key, and needs the Azure CLI signed in as whatever runs Terraform. service is signed with the account key, so it turns shared key access on for the package account."
  type        = string
  default     = "user_delegation"
  nullable    = false

  validation {
    condition     = contains(["user_delegation", "service"], var.package_sas_type)
    error_message = "package_sas_type must be user_delegation or service."
  }
}

variable "plan_name" {
  description = "Name of the App Service plan the apps share."
  type        = string
  nullable    = false
}

variable "plan_sku_name" {
  description = "Size of the plan: an Isolated v2 size, such as I1v2, or I1mv2 for twice the memory."
  type        = string
  default     = "I1v2"
  nullable    = false
}

variable "private_dns_zone_ids" {
  description = "Resource ids of the private DNS zones for blob, queue and table storage (privatelink.blob.core.windows.net and so on), keyed by zone name. They must be linked to the network."
  type        = map(string)
  nullable    = false
}

variable "private_endpoint_subnet_id" {
  description = "Resource id of the subnet the private endpoints go in."
  type        = string
  nullable    = false
}

variable "resource_group_id" {
  description = "Resource id of the resource group the apps go in: the SOAR resource group that modules/soar creates."
  type        = string
  nullable    = false
}

variable "resource_group_name" {
  description = "Name of that resource group. The role that lets one app call another carries it in its own name, because a role's name is unique in the tenant."
  type        = string
  nullable    = false
}

variable "sentinel_connection_name" {
  description = "Name of the API connection the dispatcher's trigger uses to Microsoft Sentinel."
  type        = string
  default     = "azuresentinel"
  nullable    = false
}

variable "storage_account_name_prefix" {
  description = "What every storage account name here starts with, for example saldouksdev. Each app's host storage account adds eight characters taken from the app's name, and the package account adds pkg, so it is at most 16 lowercase letters and digits."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z0-9]{3,16}$", var.storage_account_name_prefix))
    error_message = "storage_account_name_prefix must be 3 to 16 lowercase letters and digits."
  }
}

variable "tags" {
  description = "Tags for every resource."
  type        = map(string)
  default     = {}
  nullable    = false
}

variable "virtual_network_id" {
  description = "Resource id of the virtual network. The DNS zone of each app another app calls is linked to it."
  type        = string
  nullable    = false
}

variable "virtual_network_name" {
  description = "Name of the virtual network: the name each DNS zone's link to it is given."
  type        = string
  nullable    = false
}
