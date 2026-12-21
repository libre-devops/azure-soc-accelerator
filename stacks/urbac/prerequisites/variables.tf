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

variable "existing_identity_principal_id" {
  description = "Object id (principal id) of an identity that already exists, to grant the permissions to in place of making one: the managed identity your own runners run as, for one. Null (the default) makes the user-assigned managed identity and its federated credential. Given, no resource group, identity or federated credential is made, and github_repository, github_environment, identity_name and resource_group_name are not used: how that identity signs in from the workflow is already arranged, or yours to arrange."
  type        = string
  default     = null

  validation {
    condition     = var.existing_identity_principal_id == null ? true : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.existing_identity_principal_id))
    error_message = "existing_identity_principal_id must be the identity's object id in Microsoft Entra ID, such as 00000000-0000-0000-0000-000000000000: its principal id, not its client id or its resource id."
  }
}

variable "github_environment" {
  description = "The GitHub environment urbac.yml runs in, which the federated credential names, so only a run in that environment can sign in as the identity and that environment's protection rules gate every run. urbac by default, an environment of its own."
  type        = string
  default     = "urbac"
  nullable    = false

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]{1,255}$", var.github_environment))
    error_message = "github_environment must be a GitHub environment name of letters, digits, dots, hyphens and underscores, such as urbac."
  }
}

variable "github_repository" {
  description = "The GitHub repository whose workflows may sign in as the identity, as owner/name. The federated credential names it."
  type        = string
  default     = "libre-devops/azure-soc-accelerator"
  nullable    = false

  validation {
    condition     = can(regex("^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$", var.github_repository))
    error_message = "github_repository must be a GitHub repository as owner/name, such as libre-devops/azure-soc-accelerator."
  }
}

variable "grant_group_creation" {
  description = "Also grant the identity Group.Create, which the stack needs for create_groups: it lets the identity create groups, and manage only the groups it owns. Off by default, as create_groups is; leave it off when the groups are made elsewhere."
  type        = bool
  default     = false
  nullable    = false
}

variable "identity_name" {
  description = "Name of the user-assigned managed identity the unified RBAC stack runs as. Null (the default) is id-<short>-<loc>-<env>-002, by the naming convention."
  type        = string
  default     = null
}

variable "loc" {
  description = "Short region code used in resource names."
  type        = string
  default     = "uks"
}

variable "location" {
  description = "Azure region for the resource group and the identity."
  type        = string
  default     = "uksouth"
}

variable "owner" {
  description = "Owner, for the tag module."
  type        = string
  default     = "soc"
}

variable "resource_group_name" {
  description = "Resource group the identity is created in, which holds nothing else. Null (the default) is rg-<short>-<loc>-<env>-003, by the naming convention."
  type        = string
  default     = null
}

variable "short" {
  description = "Short organisation prefix used in resource names."
  type        = string
  default     = "ldo"
}

variable "state_container_name" {
  description = "The blob container in state_storage_account_id that holds the state. Needed with state_storage_account_id: the identity is given Storage Blob Data Contributor on this container alone."
  type        = string
  default     = null

  validation {
    condition     = var.state_container_name == null ? true : can(regex("^[a-z0-9](?:[a-z0-9]|-[a-z0-9]){2,62}$", var.state_container_name))
    error_message = "state_container_name must be a blob container name: 3 to 63 lowercase letters, digits and single hyphens."
  }

  validation {
    condition     = var.state_storage_account_id == null ? true : var.state_container_name != null
    error_message = "state_storage_account_id is set, so state_container_name must name the container that holds the state."
  }
}

variable "state_storage_account_id" {
  description = "Resource id of the storage account that holds Terraform state, when urbac.yml keeps this stack's state there as deploy.yml keeps the others'. Null (the default) grants nothing on it. Set, the identity may open the account's firewall to its runner for a run (read and write on the account, through a custom role) and read and write blobs in state_container_name."
  type        = string
  default     = null

  validation {
    condition     = var.state_storage_account_id == null ? true : can(regex("(?i)^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\\.Storage/storageAccounts/[a-z0-9]{3,24}$", var.state_storage_account_id))
    error_message = "state_storage_account_id must be a storage account's resource id: /subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.Storage/storageAccounts/<name>."
  }
}
