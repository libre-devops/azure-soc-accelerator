locals {
  env = terraform.workspace

  # What 01-platform created, found by name.
  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dce_name         = "dce-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # What this stack creates.
  soar_rg_name         = "rg-${var.short}-${var.loc}-${local.env}-002"
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}"
  sentinel_connection  = "azuresentinel"

  # A ticket system is part of the deployment when its address is given. An empty address, the
  # default, leaves it out.
  ticket_systems = concat(
    var.servicenow_instance_url != "" ? ["servicenow"] : [],
    var.jira_web_trigger_url != "" ? ["jira"] : [],
  )

  # Where new tickets are raised: the system named, or the only one there is.
  ticket_system = var.ticket_system != "" ? var.ticket_system : one(local.ticket_systems)

  # One identity per ticket system, numbered from a fixed table, so adding or removing a ticket
  # system never renames the identity another one trusts.
  ticket_identity_numbers = { servicenow = "001", jira = "002" }
  ticket_identity_names = {
    for system in local.ticket_systems : system => "id-${var.short}-${var.loc}-${local.env}-${local.ticket_identity_numbers[system]}"
  }
}
