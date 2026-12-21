locals {
  model     = yamldecode(file(coalesce(var.role_model_file, "${path.module}/role-model.yaml")))
  catalogue = yamldecode(file(coalesce(var.permission_catalogue_file, "${path.module}/permission-catalogue.yaml")))

  # Every permission key the model knows. A section of permission_catalogue is a list of keys, or
  # groups of lists.
  model_permission_keys = distinct(flatten([
    for section in values(local.model.permission_catalogue) : try(tolist(section), flatten(values(section)))
  ]))

  role_names = keys(local.model.roles)

  # Each role's own permissions, and the role it inherits from.
  own_permissions = tomap({ for name, role in local.model.roles : name => [for key in try(role.permissions, []) : tostring(key)] })
  parents         = { for name, role in local.model.roles : name => try(tostring(role.inherits), null) }

  # Unified RBAC has no inheritance of its own, so a role is given every permission of the roles above
  # it. Terraform cannot recurse, so the chain is followed a fixed four steps; a chain still going at
  # the fifth is deeper than that, or a cycle, and the plan stops (outputs.tf).
  ancestor_1 = local.parents
  ancestor_2 = { for name, parent in local.ancestor_1 : name => parent == null ? null : lookup(local.parents, parent, null) }
  ancestor_3 = { for name, parent in local.ancestor_2 : name => parent == null ? null : lookup(local.parents, parent, null) }
  ancestor_4 = { for name, parent in local.ancestor_3 : name => parent == null ? null : lookup(local.parents, parent, null) }
  ancestor_5 = { for name, parent in local.ancestor_4 : name => parent == null ? null : lookup(local.parents, parent, null) }

  ancestors = {
    for name in local.role_names : name => [
      for ancestor in [local.ancestor_1[name], local.ancestor_2[name], local.ancestor_3[name], local.ancestor_4[name]] : ancestor if ancestor != null
    ]
  }

  missing_parents    = [for name, parent in local.parents : "${name} inherits ${parent}" if parent != null && !contains(local.role_names, coalesce(parent, "-"))]
  inheritance_cycles = [for name in local.role_names : name if contains(local.ancestors[name], name)]
  inheritance_deep   = [for name in local.role_names : name if local.ancestor_5[name] != null && !contains(local.inheritance_cycles, name)]
  unknown_permission_keys = flatten([
    for name in local.role_names : [for key in local.own_permissions[name] : "${name} (${key})" if !contains(local.model_permission_keys, key)]
  ])

  # Each role's permission keys after inheritance, the furthest ancestor's first, each once.
  resolved_permission_keys = {
    for name in local.role_names : name => distinct(concat(
      flatten([for ancestor in reverse(local.ancestors[name]) : try(local.own_permissions[ancestor], [])]),
      local.own_permissions[name],
    ))
  }

  # Data source sets, with every sentinel_ set replaced by sentinel_workspace_names when it is given.
  data_source_sets = tomap({
    for name, members in local.model.data_source_sets : name => (
      startswith(name, "sentinel_") && var.sentinel_workspace_names != null ? var.sentinel_workspace_names : [for member in members : tostring(member)]
    )
  })

  # What each role names as its data sources (a set name, or a list of sets and data sources), then
  # the sets expanded a fixed four levels into the data sources they come down to. Anything still a
  # set after the fourth is nested too deep, or in a cycle.
  data_sources_named = tomap({
    for name, role in local.model.roles : name => try([tostring(role.data_sources)], [for source in role.data_sources : tostring(source)], [])
  })
  data_sources_1 = { for name, sources in local.data_sources_named : name => flatten([for s in sources : lookup(local.data_source_sets, s, [s])]) }
  data_sources_2 = { for name, sources in local.data_sources_1 : name => flatten([for s in sources : lookup(local.data_source_sets, s, [s])]) }
  data_sources_3 = { for name, sources in local.data_sources_2 : name => flatten([for s in sources : lookup(local.data_source_sets, s, [s])]) }
  data_sources_4 = { for name, sources in local.data_sources_3 : name => flatten([for s in sources : lookup(local.data_source_sets, s, [s])]) }

  data_source_leaves = { for name, sources in local.data_sources_4 : name => distinct(sources) }
  sets_too_deep      = [for name, sources in local.data_sources_4 : name if anytrue([for s in sources : contains(keys(local.data_source_sets), s)])]

  # What the catalogue has confirmed, and nothing else: a hint is never used.
  confirmed_actions = tomap({
    for key, entry in try(local.catalogue.permissions, {}) : key => [for action in try(entry.actions, []) : tostring(action)]
    if try(entry.confirmed, false) == true && length(try(entry.actions, [])) > 0
  })
  catalogue_workloads = keys(try(local.catalogue.data_sources, {}))
  confirmed_workloads = tomap({
    for name, entry in try(local.catalogue.data_sources, {}) : name => tostring(entry.identifier)
    if try(entry.confirmed, false) == true && try(entry.identifier, null) != null
  })
  confirmed_workspaces = tomap({
    for name, entry in try(local.catalogue.sentinel_workspaces, {}) : name => tostring(entry.app_scope_id)
    if try(entry.confirmed, false) == true && try(entry.app_scope_id, null) != null
  })

  # Why each role in the model could not be deployed today, if it could not. roles is checked
  # against these before anything is planned (variables.tf).
  unconfirmed_keys = tomap({
    for name in local.role_names : name => [for key in local.resolved_permission_keys[name] : key if !contains(keys(local.confirmed_actions), key)]
  })
  data_source_problems = tomap({
    for name in local.role_names : name => [
      for source in local.data_source_leaves[name] : (
        can(regex("^<.*>$", source)) ? "${source} is a placeholder still to be filled in" : (
          contains(local.catalogue_workloads, source) ? "${source} has no confirmed identifier" : "${source} has no confirmed app_scope_id"
        )
      ) if !contains(keys(local.confirmed_workloads), source) && !contains(keys(local.confirmed_workspaces), source)
    ]
  })

  # The roles to deploy: those named in roles that pass every check. A role that fails one is refused
  # by the variable's validation, so it never reaches the module and adds no second error there.
  selected = [for name in sort(tolist(var.roles)) : name if contains(local.role_names, name)]
  deployed = [
    for name in local.selected : name
    if length(local.unconfirmed_keys[name]) == 0 && length(local.data_source_problems[name]) == 0
  ]

  # Graph's identifier for each data source a role covers. The module takes the workload identifiers
  # it knows in data_sources, and anything else, Sentinel workspaces included, in app_scope_ids.
  module_data_sources = ["Mde", "Mdi", "Mdo", "Mda", "Mdc", "SecureScoreExternal"]
  scope_ids = {
    for name in local.deployed : name => distinct([
      for source in local.data_source_leaves[name] : lookup(local.confirmed_workloads, source, lookup(local.confirmed_workspaces, source, ""))
    ])
  }

  # Groups: one given in group_object_ids wins; create_groups makes one for each other role.
  existing_group_ids = { for name in local.selected : name => var.group_object_ids[name] if contains(keys(var.group_object_ids), name) }
  new_group_roles    = var.create_groups ? [for name in local.selected : name if !contains(keys(var.group_object_ids), name)] : []
  new_group_names    = { for name in local.new_group_roles : name => "SG-${name}" }

  group_object_ids = merge(
    local.existing_group_ids,
    { for name, group in local.new_group_names : name => module.groups.group_object_ids[group] },
  )
  group_names = merge(
    { for name in keys(local.existing_group_ids) : name => data.azuread_group.existing[name].display_name },
    local.new_group_names,
  )
  roles_without_group = [for name in local.selected : name if !contains(keys(local.existing_group_ids), name) && !contains(local.new_group_roles, name)]

  # What the module is given. Every permission is a confirmed action string from the catalogue, each
  # once. One assignment per role that has a group, keyed by the role and named "<role> to <group>",
  # over the data sources it names: all_data_sources, every data source now and in future, is never
  # asked for.
  role_definitions = {
    for role in local.deployed : role => {
      description = tostring(local.model.roles[role].description)
      permissions = sort(distinct(flatten([for key in local.resolved_permission_keys[role] : local.confirmed_actions[key]])))
    }
  }
  role_assignments = {
    for role in local.deployed : role => {
      role_definition_keys = [role]
      principal_ids        = [local.group_object_ids[role]]
      data_sources         = [for id in local.scope_ids[role] : id if contains(local.module_data_sources, id)]
      app_scope_ids        = [for id in local.scope_ids[role] : id if !contains(local.module_data_sources, id)]
      all_data_sources     = false
      display_name         = "${role} to ${local.group_names[role]}"
    } if contains(keys(local.group_object_ids), role)
  }
}
