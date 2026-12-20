locals {
  env = terraform.workspace

  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # The SOAR stack's resource group and Logic App names, by the same conventions the SOAR stacks use.
  soar_rg_name         = coalesce(var.soar_resource_group_name, "rg-${var.short}-${var.loc}-${local.env}-002")
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}-"

  dashboard_name    = "dshbrd-${var.short}-${var.loc}-${local.env}-001"
  action_group_name = "ag-${var.short}-${var.loc}-${local.env}-001"

  # One scheduled query rule per alert. The resource name follows the naming convention; the rule's
  # display name says what happened, since that is what the alert and its notification show.
  sqr_incident_without_ticket_name = "sqr-${var.short}-${var.loc}-${local.env}-001"
  sqr_unfinished_claim_name        = "sqr-${var.short}-${var.loc}-${local.env}-002"
  sqr_logic_app_run_failed_name    = "sqr-${var.short}-${var.loc}-${local.env}-003"
  sqr_sentinel_health_name         = "sqr-${var.short}-${var.loc}-${local.env}-004"
}
