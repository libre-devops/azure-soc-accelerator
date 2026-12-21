locals {
  env = terraform.workspace

  platform_rg_name = "rg-${var.short}-${var.loc}-${local.env}-001"
  workspace_name   = "log-${var.short}-${var.loc}-${local.env}-001"
  dce_name         = "dce-${var.short}-${var.loc}-${local.env}-001"
  dcr_name         = "dcr-${var.short}-${var.loc}-${local.env}-001"
  ledger_sa_name   = "sa${var.short}${var.loc}${local.env}001"

  # The SOAR stack's resource group, named by the same convention the SOAR stacks use. The ledger's
  # firewall admits the Logic Apps in it before they exist, so it is named here, not looked up.
  soar_rg_name = coalesce(var.soar_resource_group_name, "rg-${var.short}-${var.loc}-${local.env}-002")

  # The SOAR stacks name their Logic Apps logic-<short>-<loc>-<env>-<role>, and the ledger's firewall
  # names each Logic App it lets in by the same convention.
  workflow_name_prefix = "logic-${var.short}-${var.loc}-${local.env}"

  # The custom log table every Logic App writes to, one row per step in an incident's journey, and
  # the stream the data collection rule takes those rows on. The schema is part of the product:
  # the dashboard, the alerts and the sweep all read these columns.
  incident_table  = "SocIncidents_CL"
  incident_stream = "Custom-${local.incident_table}"

  incident_columns = [
    { name = "TimeGenerated", type = "datetime", description = "When the step happened." },
    { name = "CorrelationId", type = "string", description = "The Microsoft Sentinel incident's resource name. One per incident, on every row, ticket and Logic App run." },
    { name = "IncidentNumber", type = "int", description = "The Microsoft Sentinel incident number." },
    { name = "IncidentTitle", type = "string", description = "The incident's title at the time." },
    { name = "Severity", type = "string", description = "High, Medium, Low or Informational." },
    { name = "Status", type = "string", description = "The incident's status at the time: New, Active or Closed, or Deleted on a row about an incident someone deleted." },
    { name = "IncidentCreatedTime", type = "datetime", description = "When Microsoft Sentinel created the incident." },
    { name = "ProviderIncidentId", type = "string", description = "The Microsoft Defender incident id, when there is one." },
    { name = "Stage", type = "string", description = "What happened: received, claimed, dispatched, duplicate, skipped, opened, noted, closed, held, deleted, redriven or failed." },
    { name = "Decision", type = "string", description = "What the incident was found to need: open, resume, defer, sync or skip from the dispatcher, or deleted from the sweep." },
    { name = "Responder", type = "string", description = "The product responder chosen for the incident." },
    { name = "TicketSystem", type = "string", description = "The ticket system the ticket is in." },
    { name = "TicketId", type = "string", description = "The ticket system's own id for the ticket." },
    { name = "TicketNumber", type = "string", description = "The ticket number a person reads." },
    { name = "TicketUrl", type = "string", description = "A link to the ticket." },
    { name = "Workflow", type = "string", description = "The Logic App that wrote the row." },
    { name = "RunId", type = "string", description = "That Logic App's run id." },
    { name = "Detail", type = "string", description = "A reason or an error, in words." },
    { name = "Confidential", type = "boolean", description = "True when the incident's detail is for cleared readers only: on the dispatched row when the responder chosen is a confidential one, on every row a confidential responder writes, and on sync's rows when such a responder raised the ticket or the incident holds a confidential alert. False on every other row, one that could not tell included." },
  ]
}
