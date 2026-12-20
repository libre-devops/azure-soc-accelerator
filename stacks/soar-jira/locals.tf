locals {
  env = terraform.workspace

  # What 01-platform created, found by name.
  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dce_name         = "dce-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # What this stack creates. Every SOAR stack uses these names, so a second one cannot be applied
  # beside the first: an environment has one SOAR, and its incidents go to one place.
  soar_rg_name         = "rg-${var.short}-${var.loc}-${local.env}-002"
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}"
  ticket_identity_name = "id-${var.short}-${var.loc}-${local.env}-001"
}
