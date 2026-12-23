# Renders every Logic App definition with made-up values, with no provider and no Azure sign-in, so
# the definitions can be checked before anything is deployed. scripts/render_definitions.py reads
# this and writes build/definitions. Every id below is invented: the zeros stand for a real
# subscription and tenant.

locals {
  subscription_id   = "00000000-0000-0000-0000-000000000000"
  resource_group_id = "/subscriptions/${local.subscription_id}/resourceGroups/rg-ldo-uks-dev-002"
  platform_rg_id    = "/subscriptions/${local.subscription_id}/resourceGroups/rg-ldo-uks-dev-001"

  # Both ticket systems have settings in both renders, so both ticket Logic Apps are rendered and
  # sync has a ticket system to tell for each. The renders differ in where new tickets are raised,
  # and so only in the responders and intake: which ticket Logic App they call by default, and
  # whether a failed open is tried again at once. The second render's names carry the system, which
  # keeps the two apart.
  renders = {
    servicenow = { name_prefix = "logic-ldo-uks-dev", ticket_system = "servicenow", hosting = "consumption", app_calls = {} }
    jira       = { name_prefix = "logic-ldo-uks-dev-jira", ticket_system = "jira", hosting = "consumption", app_calls = {} }
    # The first render again, as Logic App Standard hosts it: one app for each workflow. Its names
    # carry "std", which keeps it apart from the other two.
    standard = { name_prefix = "logic-ldo-uks-dev-std", ticket_system = "servicenow", hosting = "standard", app_calls = {} }
    # The Standard render again, with each call between apps carrying a Microsoft Entra ID token
    # and not a signed callback URL. Its names carry "ent".
    entra = { name_prefix = "logic-ldo-uks-dev-ent", ticket_system = "servicenow", hosting = "standard", app_calls = local.app_calls }
  }

  # What the entra render is given: a made-up app registration and App Service Environment.
  app_calls = {
    authentication = "entra_id"
    audience       = "api://00000000-0000-0000-0000-000000000002"
    host_suffix    = "ase-ldo-uks-dev-001.p.azurewebsites.net"
  }

  gate = merge(
    module.workflows["servicenow"].gate,
    { for name, workflow in module.workflows["jira"].gate : name => workflow if strcontains(name, "-responder-") || endswith(name, "-intake") },
  )

  # Kept apart from the gate above: the scenario tests run the Consumption definitions, and the
  # Standard ones are checked for what the rewrite must have done to them.
  gate_standard = module.workflows["standard"].gate
  gate_entra    = module.workflows["entra"].gate
}

module "workflows" {
  source   = "../"
  for_each = local.renders

  hosting           = each.value.hosting
  app_calls         = each.value.app_calls
  name_prefix       = each.value.name_prefix
  resource_group_id = local.resource_group_id

  claim_stale_minutes = 15
  default_responder   = "default"
  responders = {
    default  = {}
    cloud    = { products = ["Microsoft Defender for Cloud", "Azure Security Center", "Microsoft Defender for Cloud Apps", "Microsoft Cloud App Security"], priority = 40 }
    email    = { products = ["Microsoft Defender for Office 365", "Office 365 Advanced Threat Protection"], priority = 30 }
    endpoint = { products = ["Microsoft Defender for Endpoint", "Microsoft Defender Advanced Threat Protection"], priority = 20 }
    identity = { products = ["Microsoft Entra ID Protection", "Azure Active Directory Identity Protection"], priority = 10 }
    xdr      = { products = ["Microsoft Defender XDR", "Microsoft 365 Defender"], priority = 90 }
    # Confidential, and raised in a ServiceNow destination of its own in both renders. In the second,
    # where new tickets go to Jira, it still raises them through ServiceNow's ticket Logic App: a
    # responder's tickets go to its destination's system, not to the one new tickets go to.
    purview = {
      priority     = 5
      title_prefix = "Confidential: "
      destination  = "confidential"
      confidential = true
      products = [
        "Microsoft Data Loss Prevention",
        "Microsoft Purview Data Loss Prevention",
        "Microsoft Insider Risk Management",
        "Microsoft 365 Insider Risk Management",
        "Microsoft Purview Insider Risk Management",
        "Insider Risk Management",
      ]
    }
  }
  # Left without a ticket in both renders: Defender for Cloud Apps, which the cloud route names too,
  # as the module's own default does, and Defender for IoT's older name, which no route here names. The
  # scenario tests run the dispatcher and skipped on these.
  skipped = {
    products = ["Microsoft Defender for Cloud Apps", "Microsoft Cloud App Security", "Azure Security Center for IoT"]
  }
  ticket_system = each.value.ticket_system

  ledger_table_url     = "https://saldouksdev001.table.core.windows.net/ledger"
  logs_ingestion_uri   = "https://dce-ldo-uks-dev-001.uksouth-1.ingest.monitor.azure.com/dataCollectionRules/dcr-00000000000000000000000000000000/streams/Custom-SocIncidents_CL?api-version=2023-01-01"
  sentinel_api_version = "2025-09-01"
  storage_api_version  = "2019-02-02"

  sentinel_connection = {
    connection_id   = "${local.resource_group_id}/providers/Microsoft.Web/connections/azuresentinel"
    connection_name = "azuresentinel"
    managed_api_id  = "/subscriptions/${local.subscription_id}/providers/Microsoft.Web/locations/uksouth/managedApis/azuresentinel"
  }

  servicenow = {
    instance_url     = "https://example.service-now.com"
    audience         = "api://00000000-0000-0000-0000-000000000000"
    identity_id      = "${local.resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-dev-001"
    table            = "sn_si_incident"
    field_defaults   = { contact_type = "integration" }
    severity_field   = "severity"
    severity_map     = { High = "1", Medium = "2", Low = "3", Informational = "3" }
    note_field       = "work_notes"
    close_fields     = { state = "3" }
    close_note_field = "close_notes"
    reopen_fields    = { state = "16" }
  }

  jira = {
    web_trigger_url  = "https://00000000-0000-0000-0000-000000000000.hello.atlassian-dev.net/x1/made-up"
    audience         = "api://00000000-0000-0000-0000-000000000001"
    identity_id      = "${local.resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-dev-002"
    project          = "SOC"
    issue_type       = "Task"
    priority_map     = { High = "High", Medium = "Medium", Low = "Low", Informational = "Lowest" }
    labels           = ["sentinel-incident"]
    close_status     = ""
    reopen_status    = ""
    close_resolution = ""
  }

  # A destination in each ticket system besides the default, so intake and both ticket Logic Apps
  # are rendered with somewhere a named ticket can go. The ServiceNow one is the incident table,
  # with that table's own fields and states. The confidential one is where the purview responder
  # raises its tickets: Security Incident Response, with a made-up restricted assignment group.
  ticket_destinations = {
    platform-outages = {
      system         = "servicenow"
      table          = "incident"
      field_defaults = { contact_type = "monitoring" }
      severity_field = "impact"
      close_fields   = { state = "6" }
      reopen_fields  = { state = "2" }
    }
    service-desk = {
      system     = "jira"
      project    = "OPS"
      issue_type = "Incident"
    }
    confidential = {
      system         = "servicenow"
      table          = "sn_si_incident"
      field_defaults = { contact_type = "integration", assignment_group = "0f0e0d0c0b0a09080706050403020100" }
    }
  }

  sweep = {
    enabled          = true
    interval_minutes = 15
    start_time       = "2026-01-01T00:00:00Z"
    lookback_days    = 7
    grace_minutes    = 20
    batch_size       = 20

    retry_cap_minutes = 240
  }

  watch = {
    enabled          = true
    interval_minutes = 5
    offsets_minutes  = [5, 15, 35, 75]
    start_time       = "2026-01-01T00:00:00Z"
  }

  tenant_id        = "00000000-0000-0000-0000-000000000000"
  workspace_arm_id = "${local.platform_rg_id}/providers/Microsoft.OperationalInsights/workspaces/log-ldo-uks-dev-001"
  workspace_guid   = "00000000-0000-0000-0000-000000000000"
}

output "gate_standard" {
  description = "The same for the Logic App Standard render, with what each app's package holds."
  value       = local.gate_standard
}

output "gate" {
  description = "For each workflow, the rendered definition and what the deployment supplies to it."
  value       = local.gate
}
