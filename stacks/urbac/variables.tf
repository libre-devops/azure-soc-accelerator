variable "check_principals" {
  description = "Have the module look up each group before it is assigned, so a group id that is not in the directory, or is not a group, fails the plan by name. The module's guard for privileged roles uses the same lookup to see that they go only to groups. Needs Directory.Read.All, which prerequisites/ grants. Set false only to plan without that permission."
  type        = bool
  default     = true
  nullable    = false
}

variable "create_groups" {
  description = "Create one empty Microsoft Entra ID security group for each role in roles that has no entry in group_object_ids, named SG- and the role's name, and assign the role to it. Off by default: groups are often made and governed elsewhere. The identity that applies the stack owns each group it creates (with anyone in group_owner_object_ids), and needs Group.Create, which prerequisites/ grants with grant_group_creation. Membership is never managed here."
  type        = bool
  default     = false
  nullable    = false
}

variable "group_object_ids" {
  description = "Existing Microsoft Entra ID security groups to assign roles to, by role name, such as { \"XDR-SOC-Reader\" = \"00000000-0000-0000-0000-000000000000\" }. Each must be a security group named SG- and the role's name (SG-XDR-SOC-Reader), and no group may be given to two roles: the plan fails otherwise, so an id given to the wrong role is caught. A group given here is used even with create_groups. A role in roles with no group here, and no group created for it, gets its role definition and no assignment: the roles_without_group output lists them."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition     = alltrue([for id in values(var.group_object_ids) : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", id))])
    error_message = "Every value in group_object_ids must be a group's object id, such as 00000000-0000-0000-0000-000000000000."
  }

  validation {
    condition     = length(distinct([for id in values(var.group_object_ids) : lower(id)])) == length(var.group_object_ids)
    error_message = "group_object_ids gives one group to more than one role. Each role has a group of its own, assigned to that role only."
  }

  validation {
    condition     = alltrue([for role in keys(var.group_object_ids) : contains(keys(local.model.roles), role)])
    error_message = "group_object_ids names roles that are not in the role model: ${join(", ", [for role in keys(var.group_object_ids) : role if !contains(keys(local.model.roles), role)])}. Use the role names in role-model.yaml exactly."
  }
}

variable "group_owner_object_ids" {
  description = "Object ids of users or service principals to own each group this stack creates, beside the identity that applies it, so a group is never left with only an automation identity to look after it. Used only with create_groups."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for id in var.group_owner_object_ids : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", id))])
    error_message = "Every entry in group_owner_object_ids must be an object id, such as 00000000-0000-0000-0000-000000000000."
  }
}

variable "permission_catalogue_file" {
  description = "The permission catalogue: the Graph strings behind each permission key, and the identifiers behind each data source and Sentinel workspace, with whether each was confirmed in a tenant. Null (the default) is permission-catalogue.yaml in this folder."
  type        = string
  default     = null

  validation {
    condition     = var.permission_catalogue_file == null ? true : fileexists(var.permission_catalogue_file)
    error_message = "permission_catalogue_file names a file that does not exist."
  }
}

variable "role_model_file" {
  description = "The role model: every role, its permission keys, what it inherits and the data sources it covers. Null (the default) is role-model.yaml in this folder."
  type        = string
  default     = null

  validation {
    condition     = var.role_model_file == null ? true : fileexists(var.role_model_file)
    error_message = "role_model_file names a file that does not exist."
  }
}

variable "roles" {
  description = "The roles from the role model to deploy, by name, such as [\"XDR-SOC-Reader\"]. Empty by default, so the stack deploys nothing until roles are named. A role is refused while any permission or data source it needs is unconfirmed in the catalogue: each name is checked before anything is planned."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for role in var.roles : contains(keys(local.model.roles), role)])
    error_message = "roles names roles that are not in the role model: ${join(", ", [for role in var.roles : role if !contains(keys(local.model.roles), role)])}. Use the role names in role-model.yaml exactly, such as XDR-SOC-Reader."
  }

  validation {
    condition     = alltrue([for role in var.roles : try(length(local.unconfirmed_keys[role]), 0) == 0])
    error_message = "These roles use permissions the catalogue has not confirmed, so they are refused: ${join("; ", [for role in sort(tolist(var.roles)) : "${role} (${join(", ", local.unconfirmed_keys[role])})" if try(length(local.unconfirmed_keys[role]), 0) > 0])}. Confirm each key's action strings in a tenant and record them in permission-catalogue.yaml (README.md, The first run in a tenant), or take the role out of roles."
  }

  validation {
    condition     = alltrue([for role in var.roles : try(length(local.data_source_problems[role]), 0) == 0])
    error_message = "These roles cover data sources the stack cannot scope an assignment to yet, so they are refused: ${join("; ", [for role in sort(tolist(var.roles)) : "${role} (${join(", ", local.data_source_problems[role])})" if try(length(local.data_source_problems[role]), 0) > 0])}. Confirm each one in a tenant and record it in permission-catalogue.yaml, fill in the placeholder in role-model.yaml, or take the role out of roles."
  }
}

variable "sentinel_workspace_names" {
  description = "The Microsoft Sentinel workspaces, by name, that the SOC roles cover. Null (the default) takes the names the role model lists in its sentinel_ sets; a list replaces every such set, for another tenant or estate. Each name needs a confirmed app_scope_id in the catalogue before a role that covers it is deployed."
  type        = list(string)
  default     = null

  validation {
    condition     = alltrue([for name in(var.sentinel_workspace_names == null ? [] : var.sentinel_workspace_names) : can(regex("^[A-Za-z0-9][A-Za-z0-9-]{2,61}[A-Za-z0-9]$", name))])
    error_message = "Every entry in sentinel_workspace_names must be a workspace's name (4 to 63 letters, digits and hyphens), never an id or a wildcard: the roles name each Sentinel workspace they cover."
  }

  validation {
    condition     = var.sentinel_workspace_names == null ? true : length(distinct(var.sentinel_workspace_names)) == length(var.sentinel_workspace_names)
    error_message = "sentinel_workspace_names names a workspace twice."
  }
}
