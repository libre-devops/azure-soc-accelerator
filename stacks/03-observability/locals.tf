locals {
  env = terraform.workspace

  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"

  dashboard_name    = "dshbrd-${var.short}-${var.loc}-${local.env}-001"
  action_group_name = "ag-${var.short}-${var.loc}-${local.env}-001"

  # One scheduled query rule per alert. The resource name follows the naming convention; the rule's
  # display name says what happened, since that is what the alert and its notification show.
  sqr_incident_without_ticket_name = "sqr-${var.short}-${var.loc}-${local.env}-001"
  sqr_unfinished_claim_name        = "sqr-${var.short}-${var.loc}-${local.env}-002"
  sqr_logic_app_run_failed_name    = "sqr-${var.short}-${var.loc}-${local.env}-003"
  sqr_sentinel_health_name         = "sqr-${var.short}-${var.loc}-${local.env}-004"
}
