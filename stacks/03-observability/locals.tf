locals {
  env = terraform.workspace

  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # The SOAR stack's resource group and Logic App names, by the same conventions the SOAR stacks use.
  soar_rg_name         = coalesce(var.soar_resource_group_name, "rg-${var.short}-${var.loc}-${local.env}-002")
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}-"

  dashboard_name = "dshbrd-${var.short}-${var.loc}-${local.env}-001"

  # Two action groups: the SOC health alerts, which email and raise a ticket through the SOAR's
  # intake Logic App, and the outages, which only email.
  action_group_name        = "ag-${var.short}-${var.loc}-${local.env}-001"
  outage_action_group_name = "ag-${var.short}-${var.loc}-${local.env}-002"

  # The SOAR's intake Logic App and its trigger, which the first action group calls.
  intake_name         = "${local.workflow_name_prefix}intake"
  intake_trigger_name = "When_called"

  # One scheduled query rule per alert. The resource name follows the naming convention; the rule's
  # display name says what happened, since that is what the alert and its notification show.
  sqr_incident_without_ticket_name = "sqr-${var.short}-${var.loc}-${local.env}-001"
  sqr_unfinished_claim_name        = "sqr-${var.short}-${var.loc}-${local.env}-002"
  sqr_logic_app_run_failed_name    = "sqr-${var.short}-${var.loc}-${local.env}-003"
  sqr_sentinel_health_name         = "sqr-${var.short}-${var.loc}-${local.env}-004"
  sqr_ticket_not_raised_name       = "sqr-${var.short}-${var.loc}-${local.env}-005"

  # One activity log alert per kind of outage. An activity log alert has no display name, so its
  # hidden-title tag says what it watches.
  ala_service_health_name  = "ala-${var.short}-${var.loc}-${local.env}-001"
  ala_resource_health_name = "ala-${var.short}-${var.loc}-${local.env}-002"
}
