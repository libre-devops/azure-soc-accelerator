# Plans the stack with both providers mocked: no sign-in, and nothing created in any tenant. It proves
# the stack deploys nothing until roles are named, refuses a role while anything it needs is
# unconfirmed, resolves inheritance and data source sets as the model means them, and assigns each
# role to one group over the data sources it names, never every data source.
#
# The confirmed catalogues in tests/fixtures are made up: their action strings and identifiers are
# stand-ins (microsoft.xdr/test/..., test-...), never something read from a tenant.

mock_provider "azuread" {}
mock_provider "msgraph" {}

override_data {
  target = data.azuread_client_config.current
  values = {
    object_id = "44444444-4444-4444-4444-444444444444"
  }
}

# The group the runs below give for XDR-SOC-Reader, named as the model names that role's group.
override_data {
  target = data.azuread_group.existing
  values = {
    display_name     = "SG-XDR-SOC-Reader"
    security_enabled = true
  }
}

# What Graph would say each principal is: 1111... is a group.
override_data {
  target = module.urbac.data.msgraph_resource_action.principals
  values = {
    output = {
      objects = [
        { id = "11111111-1111-1111-1111-111111111111", type = "#microsoft.graph.group" },
      ]
    }
  }
}

run "nothing_is_deployed_until_roles_are_named" {
  command = plan

  assert {
    condition     = local.role_definitions == {} && local.role_assignments == {} && local.new_group_names == {}
    error_message = "With roles empty, the stack should define, assign and create nothing."
  }

  assert {
    condition     = output.permission_keys == {} && output.roles_without_group == [] && output.group_object_ids == {}
    error_message = "With roles empty, the outputs should be empty."
  }
}

run "the_shipped_catalogue_confirms_nothing_so_every_role_is_refused" {
  command = plan

  variables {
    roles = ["XDR-SOC-Reader"]
  }

  expect_failures = [var.roles]
}

run "an_unknown_role_name_is_refused" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader", "XDR-No-Such-Role"]
  }

  expect_failures = [var.roles]
}

run "inheritance_is_resolved_into_one_flat_list" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Analyst-T3"]
  }

  assert {
    condition = output.permission_keys["XDR-SOC-Analyst-T3"] == tolist([
      "security_data_basics:read", "alerts:manage", "response:manage", "email_metadata:read",
      "execute_query_actions:manage", "execute_soft_actions:manage", "automation_rules:read", "playbooks:read",
      "basic_live_response:manage", "file_collection:manage", "email_quarantine:manage", "email_advanced_actions:manage",
      "email_content_alert_linked:read", "execute_hard_actions:manage",
      "advanced_live_response:manage", "approve_soft_actions:manage", "analytics_jobs_schedule:read",
    ])
    error_message = "T3 should hold T1's permissions, then T2's, then its own, each once."
  }

  assert {
    condition     = length(local.role_definitions["XDR-SOC-Analyst-T3"].permissions) == 17 && contains(local.role_definitions["XDR-SOC-Analyst-T3"].permissions, "microsoft.xdr/test/alerts/manage")
    error_message = "T3's role definition should carry one confirmed action string for each of its 17 keys, T1's included."
  }

  assert {
    condition     = output.roles_without_group == ["XDR-SOC-Analyst-T3"] && local.role_assignments == {}
    error_message = "A role with no group should get its definition and no assignment."
  }
}

run "a_workload_admin_role_is_assigned_exactly_its_one_data_source" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-Workload-Admin-Endpoint"]
    group_object_ids          = { "XDR-Workload-Admin-Endpoint" = "11111111-1111-1111-1111-111111111111" }
  }

  override_data {
    target = data.azuread_group.existing
    values = {
      display_name     = "SG-XDR-Workload-Admin-Endpoint"
      security_enabled = true
    }
  }

  assert {
    condition     = local.role_assignments["XDR-Workload-Admin-Endpoint"].data_sources == ["Mde"] && local.role_assignments["XDR-Workload-Admin-Endpoint"].app_scope_ids == []
    error_message = "The endpoint admin role should cover the endpoint and nothing else."
  }

  assert {
    condition     = local.role_definitions["XDR-Workload-Admin-Endpoint"].permissions == tolist(["microsoft.xdr/test/core-security-settings/manage", "microsoft.xdr/test/security-data-basics/read", "microsoft.xdr/test/system-settings/read"])
    error_message = "The endpoint admin role should hold the three permissions the workload admin roles share, sorted."
  }
}

run "a_sentinel_role_is_refused_until_its_workspace_is_confirmed" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-workspace-unconfirmed.yaml"
    roles                     = ["XDR-SOC-Reader"]
    group_object_ids          = { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
  }

  expect_failures = [var.roles]
}

run "a_confirmed_sentinel_workspace_is_carried_in_app_scope_ids" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader"]
    group_object_ids          = { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
  }

  assert {
    condition     = local.role_assignments["XDR-SOC-Reader"].app_scope_ids == ["test-cloud-apps-scope", "test-sentinel-scope"]
    error_message = "The Sentinel workspace, and a workload identifier the module does not know, should go in app_scope_ids."
  }

  assert {
    condition     = local.role_assignments["XDR-SOC-Reader"].data_sources == ["Mde", "Mdi", "Mdo"]
    error_message = "The workload identifiers the module knows should go in data_sources."
  }

  assert {
    condition     = local.role_assignments["XDR-SOC-Reader"].principal_ids == ["11111111-1111-1111-1111-111111111111"] && local.role_assignments["XDR-SOC-Reader"].role_definition_keys == ["XDR-SOC-Reader"]
    error_message = "The role should be assigned to its one group, and to nothing else."
  }
}

run "another_set_of_sentinel_workspaces_replaces_the_models" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader"]
    sentinel_workspace_names  = ["log-another-estate-001"]
  }

  # The catalogue has no app_scope_id for the workspace named instead, so the role is refused.
  expect_failures = [var.roles]
}

run "create_groups_plans_a_group_named_for_the_role_and_assigns_the_role_to_it" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader"]
    create_groups             = true
    group_owner_object_ids    = ["22222222-2222-2222-2222-222222222222"]
  }

  assert {
    condition     = local.new_group_names == { "XDR-SOC-Reader" = "SG-XDR-SOC-Reader" } && contains(keys(module.groups.group_object_ids), "SG-XDR-SOC-Reader")
    error_message = "create_groups should make one group, SG- and the role's name."
  }

  assert {
    condition     = local.role_assignments["XDR-SOC-Reader"].display_name == "XDR-SOC-Reader to SG-XDR-SOC-Reader"
    error_message = "The assignment should be named <role> to <group>."
  }

  assert {
    condition     = output.roles_without_group == []
    error_message = "Every selected role should have a group when create_groups is on."
  }
}

run "an_existing_group_is_used_when_given" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader", "XDR-Auditor"]
    create_groups             = true
    group_object_ids          = { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
  }

  assert {
    condition     = local.new_group_names == { "XDR-Auditor" = "SG-XDR-Auditor" }
    error_message = "No group should be created for a role that was given one."
  }

  assert {
    condition     = local.role_assignments["XDR-SOC-Reader"].principal_ids == ["11111111-1111-1111-1111-111111111111"] && local.role_assignments["XDR-SOC-Reader"].display_name == "XDR-SOC-Reader to SG-XDR-SOC-Reader"
    error_message = "The group given should be assigned the role, and the assignment named after it."
  }
}

run "a_role_with_no_group_gets_a_definition_and_no_assignment" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-Auditor", "XDR-SOC-Reader"]
    group_object_ids          = { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
  }

  assert {
    condition     = keys(local.role_definitions) == ["XDR-Auditor", "XDR-SOC-Reader"] && keys(local.role_assignments) == ["XDR-SOC-Reader"]
    error_message = "Both roles should be defined, and only the one with a group assigned."
  }

  assert {
    condition     = output.roles_without_group == ["XDR-Auditor"]
    error_message = "roles_without_group should name the role that has no group."
  }
}

run "every_data_source_is_never_asked_for" {
  command = plan

  # Every role the confirmed catalogue lets through (all but the AppSec one, whose data source is a
  # placeholder), each with a group created for it.
  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    create_groups             = true
    roles = [
      "XDR-SOC-Reader", "XDR-SOC-Analyst-T1", "XDR-SOC-Analyst-T2", "XDR-SOC-Analyst-T3", "XDR-SOC-Lead",
      "XDR-Detection-Engineer", "XDR-Automation-Engineer", "XDR-Platform-Engineer", "XDR-Platform-Admin",
      "XDR-Workload-Admin-Endpoint", "XDR-Workload-Admin-Identity", "XDR-Workload-Admin-Email", "XDR-Workload-Admin-CloudApps",
      "XDR-Posture-Reader", "XDR-Posture-Remediator", "XDR-Posture-Manager", "XDR-Email-Content-Investigator",
      "XDR-Access-Admin", "XDR-Auditor",
    ]
  }

  assert {
    condition     = length(local.role_assignments) == 19 && alltrue([for a in values(local.role_assignments) : a.all_data_sources == false])
    error_message = "No assignment should ask for every data source."
  }

  assert {
    condition     = alltrue([for a in values(local.role_assignments) : !contains(a.app_scope_ids, "/") && length(a.data_sources) + length(a.app_scope_ids) > 0])
    error_message = "Every assignment should name its data sources, and none should be the every-data-source scope."
  }
}

run "a_placeholder_data_source_is_refused" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-AppSec-Scanner"]
  }

  expect_failures = [var.roles]
}

run "a_group_for_a_role_the_model_lacks_is_refused" {
  command = plan

  variables {
    group_object_ids = { "XDR-No-Such-Role" = "11111111-1111-1111-1111-111111111111" }
  }

  expect_failures = [var.group_object_ids]
}

run "an_existing_group_that_is_not_a_security_group_is_refused" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-Auditor"]
    group_object_ids          = { "XDR-Auditor" = "11111111-1111-1111-1111-111111111111" }
  }

  override_data {
    target = data.azuread_group.existing
    values = {
      display_name     = "SG-XDR-Auditor"
      security_enabled = false
    }
  }

  expect_failures = [data.azuread_group.existing]
}

run "a_group_given_to_the_wrong_role_is_refused" {
  command = plan

  # The reader group's id, given for the role that manages access: the mistake the name catches.
  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-Access-Admin"]
    group_object_ids          = { "XDR-Access-Admin" = "11111111-1111-1111-1111-111111111111" }
  }

  expect_failures = [data.azuread_group.existing]
}

run "one_group_given_to_two_roles_is_refused" {
  command = plan

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader", "XDR-Auditor"]
    group_object_ids = {
      "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111"
      "XDR-Auditor"    = "11111111-1111-1111-1111-111111111111"
    }
  }

  expect_failures = [var.group_object_ids]
}

run "a_permission_key_the_model_does_not_list_stops_the_plan" {
  command = plan

  variables {
    role_model_file = "tests/fixtures/model-unknown-key.yaml"
  }

  expect_failures = [output.permission_keys]
}

run "a_cycle_in_the_model_stops_the_plan" {
  command = plan

  variables {
    role_model_file = "tests/fixtures/model-cycle.yaml"
  }

  expect_failures = [output.permission_keys]
}

run "a_missing_parent_in_the_model_stops_the_plan" {
  command = plan

  variables {
    role_model_file = "tests/fixtures/model-missing-parent.yaml"
  }

  expect_failures = [output.permission_keys]
}

run "inheritance_deeper_than_four_roles_stops_the_plan" {
  command = plan

  variables {
    role_model_file = "tests/fixtures/model-too-deep.yaml"
  }

  expect_failures = [output.permission_keys]
}

run "data_source_sets_nested_too_deep_stop_the_plan" {
  command = plan

  variables {
    role_model_file = "tests/fixtures/model-sets-too-deep.yaml"
  }

  expect_failures = [output.permission_keys]
}

run "the_outputs_are_keyed_by_role" {
  # Applied against the mocks, so Graph's ids exist.
  command = apply

  variables {
    permission_catalogue_file = "tests/fixtures/catalogue-confirmed.yaml"
    roles                     = ["XDR-SOC-Reader", "XDR-Auditor"]
    group_object_ids          = { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
  }

  assert {
    condition     = keys(output.role_definition_ids) == ["XDR-Auditor", "XDR-SOC-Reader"] && keys(output.role_assignment_ids) == ["XDR-SOC-Reader"]
    error_message = "Role definition and assignment ids should be keyed by role name."
  }

  assert {
    condition     = output.group_object_ids == { "XDR-SOC-Reader" = "11111111-1111-1111-1111-111111111111" }
    error_message = "group_object_ids should map each assigned role to its group."
  }
}
