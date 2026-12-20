variable "allow_runner_ip" {
  description = "Let the public IP of whatever runs Terraform through the network security perimeter, to read the ledger table and query the perimeter's access logs while testing. Off by default: nothing in the estate needs it."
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

variable "nsp_access_mode" {
  description = "Access mode of every network security perimeter association. Enforced (the default) obeys only the perimeter's rules; Learning falls back to each resource's own firewall for anything the rules do not admit, and logs what Enforced would refuse."
  type        = string
  default     = "Enforced"

  validation {
    condition     = contains(["Enforced", "Learning"], var.nsp_access_mode)
    error_message = "nsp_access_mode must be Enforced or Learning."
  }
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "perimeter_allowed_address_prefixes" {
  description = "Public address prefixes (CIDR) let through the network security perimeter, for people who read the ledger or the perimeter's access logs from a known network. Empty by default."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for p in var.perimeter_allowed_address_prefixes : can(cidrhost(p, 0))])
    error_message = "Every entry in perimeter_allowed_address_prefixes must be a CIDR prefix, for example 203.0.113.0/24."
  }
}

variable "perimeter_log_retention_days" {
  description = "Retention, in days, of the workspace inside the perimeter that holds the perimeter's access logs and the ledger's resource logs."
  type        = number
  default     = 30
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
