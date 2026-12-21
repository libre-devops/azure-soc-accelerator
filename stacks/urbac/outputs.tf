output "group_object_ids" {
  description = "Map of role name to the object id of the group it is assigned to: the one given in group_object_ids, or the one created for it."
  value       = local.group_object_ids
}

output "permission_keys" {
  description = "Map of each role in roles to its permission keys after inheritance, the furthest ancestor's first, each once."
  value       = { for role in local.selected : role => local.resolved_permission_keys[role] }

  # The role model is checked here, whatever roles names: a model the stack cannot resolve stops the
  # plan, however few roles are deployed.
  precondition {
    condition     = try(local.model.version, null) == 1 && try(local.catalogue.version, null) == 1
    error_message = "role-model.yaml and permission-catalogue.yaml must both be version 1."
  }

  precondition {
    condition     = length(local.unknown_permission_keys) == 0
    error_message = "The role model has roles that name permission keys its permission_catalogue does not list: ${join(", ", local.unknown_permission_keys)}."
  }

  precondition {
    condition     = length(local.missing_parents) == 0
    error_message = "The role model has roles that inherit from a role it does not have: ${join(", ", local.missing_parents)}."
  }

  precondition {
    condition     = length(local.inheritance_cycles) == 0
    error_message = "The role model has roles that inherit from themselves, through a cycle: ${join(", ", local.inheritance_cycles)}."
  }

  precondition {
    condition     = length(local.inheritance_deep) == 0
    error_message = "The role model has roles that inherit through more than four roles, deeper than the stack resolves, or lead into a cycle: ${join(", ", local.inheritance_deep)}."
  }

  precondition {
    condition     = length(local.sets_too_deep) == 0
    error_message = "The role model has roles whose data source sets nest more than four levels deep, or in a cycle: ${join(", ", local.sets_too_deep)}."
  }
}

output "role_assignment_ids" {
  description = "Map of role name to the id Graph gave its assignment."
  value       = { for key, id in module.urbac.role_assignment_ids : split("|", key)[0] => id }
}

output "role_definition_ids" {
  description = "Map of role name to the id Graph gave its role definition."
  value       = module.urbac.role_definition_ids
}

output "roles_without_group" {
  description = "The roles in roles that have a role definition and no assignment, because no group was given or created for them."
  value       = local.roles_without_group
}
