locals {
  env = terraform.workspace

  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"

  # Named for the workspace it ships to: the target is a subscription, whose only name is its id,
  # and each environment that shares a subscription needs a setting of its own.
  activity_log_diagnostic_setting_name = "diag-${local.workspace_name}"

  # The alias is also written into rules/unapproved-role-assignment.kql, which has to stay plain KQL
  # so it can be linted on its own. A check in main.tf keeps the two in step.
  approved_deployers_watchlist = "wl-approved-deployers"

  role_assignment_rule = "unapproved-role-assignment"
}
