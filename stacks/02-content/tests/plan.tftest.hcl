# Plans the stack with every provider mocked: no Azure sign-in and nothing created. Content Hub is
# stood in for whole, since its module reads Microsoft's catalogue to plan and has tests of its own.
# What is proven here is the stack's own rules: that no rehearsal rule exists unless one is asked
# for, that each is created turned off with the entities its responder reads and a rule that tags
# its incidents for that responder before the ticket automation runs, and that every rehearsal the
# stack can make fits what Microsoft Sentinel allows of a rule.

mock_provider "azurerm" {}
mock_provider "azapi" {}
mock_provider "time" {}

override_data {
  target = data.azurerm_resource_group.platform
  values = {
    id   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001"
    name = "rg-ldo-uks-default-001"
  }
}

override_data {
  target = data.azurerm_log_analytics_workspace.sentinel
  values = {
    id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-001/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-default-001"
    workspace_id = "22222222-2222-2222-2222-222222222222"
  }
}

override_module {
  target = module.content_hub
  outputs = {
    installed_versions                = {}
    solution_ids                      = {}
    solutions_with_ui_only_connectors = []
  }
}

run "no_connector_exists_unless_its_switch_is_on" {
  command = plan

  assert {
    condition     = length(module.sentinel_data_connector.data_connector_ids) == 0
    error_message = "Every connector that needs a licence or a directory role is off by default, so a first apply needs neither."
  }
}

run "the_insider_risk_switch_creates_only_that_connector" {
  command = plan

  variables {
    enable_insider_risk_connector = true
  }

  assert {
    condition     = toset(keys(module.sentinel_data_connector.data_connectors)) == toset(["insider-risk"])
    error_message = "The insider risk switch creates the insider risk connector and no other."
  }

  assert {
    condition     = module.sentinel_data_connector.data_connectors["insider-risk"].kind == "office_irm"
    error_message = "The insider risk connector is Microsoft Sentinel's Microsoft 365 Insider Risk Management connector."
  }
}

run "the_four_baseline_workbooks_are_the_default" {
  command = plan

  assert {
    condition     = toset(keys(module.sentinel_workbook.workbooks)) == toset(["incident-overview", "identity-signin-analysis", "ingestion-health", "detection-activity"])
    error_message = "With nothing set, the stack deploys the workbook module's four baseline workbooks and no other."
  }
}

run "naming_another_of_the_modules_workbooks_adds_only_that_one" {
  command = plan

  variables {
    workbook_baseline_overrides = {
      "shift-handover"           = {}
      "identity-signin-analysis" = { enabled = false }
    }
  }

  assert {
    condition     = toset(keys(module.sentinel_workbook.workbooks)) == toset(["incident-overview", "ingestion-health", "detection-activity", "shift-handover"])
    error_message = "Naming one of the module's other workbooks adds that one, and enabled = false drops a baseline workbook."
  }
}

run "no_rehearsal_exists_unless_one_is_asked_for" {
  command = plan

  assert {
    condition     = toset(keys(module.sentinel_alert_rule.scheduled_alert_rules)) == toset(["unapproved-role-assignment"])
    error_message = "With rehearsal_rules left empty, the stack's one scheduled rule is the role assignment rule."
  }

  assert {
    condition     = length(module.rehearsal_automation_rules.automation_rules) == 0 && length(time_static.rehearsal_rule) == 0
    error_message = "With rehearsal_rules left empty, nothing of a rehearsal is created."
  }
}

run "a_rehearsal_is_created_turned_off_and_tagged_for_its_responder" {
  command = plan

  variables {
    rehearsal_rules = ["endpoint", "purview", "default"]
  }

  assert {
    condition = toset(keys(module.sentinel_alert_rule.scheduled_alert_rules)) == toset([
      "rehearsal-default",
      "rehearsal-endpoint",
      "rehearsal-purview",
      "unapproved-role-assignment",
    ])
    error_message = "Each responder named gets one rehearsal rule beside the stack's own rule, and no other responder does."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules : rule.enabled == false if startswith(label, "rehearsal-")
    ])
    error_message = "A rehearsal rule is created turned off: only `just rehearse` turns one on, and an apply turns it off again."
  }

  assert {
    condition     = module.sentinel_alert_rule.scheduled_alert_rules["unapproved-role-assignment"].enabled == true
    error_message = "Rehearsal rules must leave the stack's own rule as it was."
  }

  assert {
    condition = (
      module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].display_name == "Rehearsal: the endpoint responder"
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].severity == "Low"
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].query_frequency == "PT5M"
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].query_period == "PT2H"
    )
    error_message = "A rehearsal rule is named for its responder, is Low, and runs every five minutes over the two hours its query counts its own alerts in."
  }

  assert {
    condition = [
      for mapping in module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].entity_mapping : mapping.entity_type
    ] == ["Host", "Account", "File", "FileHash", "Process"]
    error_message = "The endpoint rehearsal carries what the endpoint responder reads: a device, an account, a file, its hash and a process."
  }

  assert {
    condition = [
      for mapping in module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-purview"].entity_mapping : mapping.entity_type
    ] == ["Account", "File", "Host", "Mailbox", "MailMessage", "URL", "CloudApplication"]
    error_message = "The purview rehearsal carries what the purview responder reads: a person, a file, a device, a mailbox, a message, a link and a cloud application."
  }

  assert {
    condition = (
      module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].alert_details_override[0].display_name_format == "Rehearsal (endpoint): a made-up alert about {{HostName}}"
      && strcontains(module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].query, "AlertName startswith \"Rehearsal (endpoint)\"")
    )
    error_message = "A rehearsal alert's name starts with what its query counts its own alerts by, or the rule could not limit itself."
  }

  assert {
    condition = (
      module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].incident[0].create_incident_enabled == true
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].incident[0].grouping[0].enabled == true
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].incident[0].grouping[0].entity_matching_method == "AnyAlert"
      && module.sentinel_alert_rule.scheduled_alert_rules["rehearsal-endpoint"].incident[0].grouping[0].reopen_closed_incidents == false
    )
    error_message = "A rehearsal's alerts join one open incident, so the second alert shows the ticket being told of it, and a closed incident is never reopened."
  }

  assert {
    condition = toset(keys(module.rehearsal_automation_rules.automation_rules)) == toset([
      "ldo-uks-default-rehearsal-default",
      "ldo-uks-default-rehearsal-endpoint",
      "ldo-uks-default-rehearsal-purview",
    ])
    error_message = "Each rehearsal rule has one automation rule that tags its incidents."
  }

  assert {
    condition = alltrue([
      for rule in module.rehearsal_automation_rules.automation_rules :
      rule.order == 10 && rule.triggers_on == "Incidents" && rule.triggers_when == "Created" && length(rule.action_playbook) == 0
    ])
    error_message = "A tagging rule runs for a new incident at order 10, ahead of the ticket automation at 100, and runs no playbook itself."
  }

  assert {
    condition = (
      module.rehearsal_automation_rules.automation_rules["ldo-uks-default-rehearsal-endpoint"].action_incident[0].labels == tolist(["rehearsal", "route:endpoint"])
      && module.rehearsal_automation_rules.automation_rules["ldo-uks-default-rehearsal-purview"].action_incident[0].labels == tolist(["rehearsal", "route:purview"])
    )
    error_message = "A rehearsal incident is tagged as a rehearsal and with route:<responder>, which is what sends it to that responder."
  }

  assert {
    condition     = module.rehearsal_automation_rules.automation_rules["ldo-uks-default-rehearsal-default"].action_incident[0].labels == tolist(["rehearsal"])
    error_message = "The default responder's rehearsal carries no route tag: it has to reach that responder by matching no route, as an incident from an unlisted product does."
  }
}

run "every_rehearsal_fits_what_sentinel_allows_of_a_rule" {
  command = plan

  variables {
    rehearsal_rules = ["cloud", "default", "email", "endpoint", "identity", "purview", "xdr"]
  }

  assert {
    condition     = length(module.sentinel_alert_rule.scheduled_alert_rules) == 8 && length(module.rehearsal_automation_rules.automation_rules) == 7
    error_message = "Every responder modules/soar ships has a rehearsal: seven rules beside the stack's own, and seven tagging rules."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules : length(rule.entity_mapping) >= 1 && length(rule.entity_mapping) <= 10
      if startswith(label, "rehearsal-")
    ])
    error_message = "Microsoft Sentinel takes at most ten entity mappings on a rule."
  }

  assert {
    condition = alltrue(flatten([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules : [
        for mapping in rule.entity_mapping : length(mapping.field_mapping) >= 1 && length(mapping.field_mapping) <= 3
      ] if startswith(label, "rehearsal-")
    ]))
    error_message = "Microsoft Sentinel takes at most three identifiers for an entity."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules :
      length(regexall("\\{\\{", rule.alert_details_override[0].display_name_format)) <= 3
      && length(regexall("\\{\\{", rule.alert_details_override[0].description_format)) <= 3
      && length(rule.alert_details_override[0].dynamic_property) == 0
      if startswith(label, "rehearsal-")
    ])
    error_message = "A rehearsal alert takes at most three parameters in its name and in its description, and never names a product: Microsoft drops an alert that claims to come from one of its own."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules :
      startswith(rule.description, "#DONT_CORR# ") if startswith(label, "rehearsal-")
    ])
    error_message = "A rehearsal rule's description starts with #DONT_CORR#, which keeps Microsoft Defender from merging its alerts with another rehearsal's: the tag is read only at the very start."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules :
      !strcontains(rule.description, "#DONT_CORR#") if !startswith(label, "rehearsal-")
    ])
    error_message = "Only the rehearsal rules are kept out of Microsoft Defender's correlation: a detection's alerts belong in the incident Defender builds."
  }

  assert {
    condition = alltrue([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules :
      strcontains(rule.query, "example.com") && !can(regex("(?i)\\b(DeviceEvents|DeviceInfo|SigninLogs|EmailEvents|CloudAppEvents|IdentityLogonEvents)\\b", rule.query))
      if startswith(label, "rehearsal-")
    ])
    error_message = "A rehearsal's values are made up, under example.com, and its query reads no table of the product it stands in for."
  }

  assert {
    condition = length(distinct([
      for label, rule in module.sentinel_alert_rule.scheduled_alert_rules : rule.alert_details_override[0].display_name_format
      if startswith(label, "rehearsal-")
    ])) == 7
    error_message = "Each rehearsal's alerts have a name of their own, or one rule's limit would count another's alerts."
  }
}

run "the_tagging_rules_take_the_order_they_are_given" {
  command = plan

  variables {
    rehearsal_rules                 = ["identity"]
    rehearsal_automation_rule_order = 5
  }

  assert {
    condition     = module.rehearsal_automation_rules.automation_rules["ldo-uks-default-rehearsal-identity"].order == 5
    error_message = "rehearsal_automation_rule_order is where the tagging rules run."
  }
}

run "a_responder_with_no_rehearsal_is_refused" {
  command = plan

  variables {
    rehearsal_rules = ["endpoint", "firewall"]
  }

  expect_failures = [var.rehearsal_rules]
}

run "an_order_sentinel_would_refuse_is_refused" {
  command = plan

  variables {
    rehearsal_automation_rule_order = 1001
  }

  expect_failures = [var.rehearsal_automation_rule_order]
}
