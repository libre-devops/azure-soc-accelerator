variable "allow_runner_ip" {
  description = "Let the public IP of whatever runs Terraform reach the ledger, through its firewall, to read the table while testing. Off by default: nothing in the estate needs it."
  type        = bool
  default     = false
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

variable "ledger_allowed_address_prefixes" {
  description = "Public address prefixes (CIDR, or single addresses) let through the ledger's firewall for people who read it from a known network. Empty by default."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for p in var.ledger_allowed_address_prefixes : can(cidrhost(strcontains(p, "/") ? p : "${p}/32", 0))])
    error_message = "Every entry in ledger_allowed_address_prefixes must be an address or a CIDR prefix, for example 203.0.113.7 or 203.0.113.0/24."
  }

  validation {
    condition     = alltrue([for p in var.ledger_allowed_address_prefixes : !endswith(p, "/31")])
    error_message = "A storage firewall refuses /31 prefixes: give the two addresses as separate entries."
  }
}

variable "ledger_logic_apps" {
  description = <<-EOT
    The Logic Apps the ledger's firewall lets in, by their own managed identities, one resource
    instance rule each. Each is named by the part of its name after logic-<short>-<loc>-<env>- in the
    SOAR resource group. The default is every Logic App the SOAR stacks build that reads or writes
    the ledger: the dispatcher, skipped, sync and one responder for each responder key. A SOAR stack
    refuses to plan while one of its ledger Logic Apps is missing here, so a new responder is added
    here, and this stack applied, first.
  EOT
  type        = list(string)
  default = [
    "dispatcher",
    "skipped",
    "sync",
    "responder-cloud",
    "responder-default",
    "responder-email",
    "responder-endpoint",
    "responder-identity",
    "responder-purview",
    "responder-xdr",
  ]

  validation {
    condition     = alltrue([for n in var.ledger_logic_apps : can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", n))])
    error_message = "Every entry in ledger_logic_apps must be lowercase letters and digits in words joined by single hyphens, for example responder-cloud."
  }

  validation {
    condition     = length(distinct(var.ledger_logic_apps)) == length(var.ledger_logic_apps)
    error_message = "ledger_logic_apps names a Logic App twice."
  }
}

variable "ledger_public_network_access_enabled" {
  description = <<-EOT
    Whether the ledger's storage account has a public endpoint. On by default: the endpoint is
    there, behind the firewall, and it is the only way a Consumption Logic App reaches the ledger,
    so a SOAR stack on Consumption refuses to plan while this is off. Turn it off only where the
    SOAR reaches the ledger through a private endpoint (stacks/soar-servicenow-oidc-ase). The
    firewall's rules are rules on the public endpoint, so with it off they let nobody in, and
    allow_runner_ip and ledger_allowed_address_prefixes cannot be set.
  EOT
  type        = bool
  default     = true

  validation {
    condition     = var.ledger_public_network_access_enabled || (!var.allow_runner_ip && length(var.ledger_allowed_address_prefixes) == 0)
    error_message = "With ledger_public_network_access_enabled off the ledger has no public endpoint, so allow_runner_ip and ledger_allowed_address_prefixes would let nobody in. Leave both unset, or leave the public endpoint on."
  }
}

variable "ledger_table_name" {
  description = "Name of the storage table that holds one row per incident: its correlation id, the claim and the ticket it became. Letters and digits only, starting with a letter."
  type        = string
  default     = "ledger"

  validation {
    condition     = can(regex("^[A-Za-z][A-Za-z0-9]{2,62}$", var.ledger_table_name))
    error_message = "ledger_table_name must be 3 to 63 letters and digits, starting with a letter."
  }
}

variable "loc" {
  description = "Short region code used in resource names."
  type        = string
  default     = "uks"
}

variable "location" {
  description = "Azure region for every resource in the stack."
  type        = string
  default     = "uksouth"
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "soar_resource_group_name" {
  description = "Resource group whose Logic Apps the ledger's firewall lets in, by their own managed identities. Null (the default) is the SOAR stack's resource group, by the naming convention."
  type        = string
  default     = null
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "workspace_daily_quota_gb" {
  description = "Daily ingestion cap of the Microsoft Sentinel workspace, in GB. Null (the default) sets no cap. A cap stops ingestion for the rest of the day once reached, security data included, so use it only to bound the cost of a test estate."
  type        = number
  default     = null
}

variable "workspace_retention_days" {
  description = "Interactive retention, in days, of the Microsoft Sentinel workspace. Microsoft Sentinel includes 90 days at no extra charge."
  type        = number
  default     = 90
}
