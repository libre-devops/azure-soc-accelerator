output "automation_rule_ids" {
  description = "Resource ids of the automation rules that send incidents to the dispatcher, keyed by rule label."
  value       = merge(module.automation_rules.automation_rule_ids, module.automation_rules_standard.automation_rule_ids)
}

output "dispatcher_playbook_id" {
  description = "The id Microsoft Sentinel runs the dispatcher by. On Consumption it is the Logic App's id. On Standard it is the app's id, then /workflows/ and the workflow's name."
  value       = local.dispatcher_playbook_id
}

output "hosting" {
  description = "Where the Logic Apps run: consumption or standard."
  value       = var.hosting
}

output "intake" {
  description = "Intake, for whatever calls it, such as an action group: its name, its resource id and the name of its Request trigger. On Consumption listCallbackUrl on <id>/triggers/<trigger_name> gives the trigger's signed URL. On Standard the id is the app's, and callback_path is what follows it in that request: the workflow inside the app."
  value = {
    callback_path = local.standard ? "/hostruntime/runtime/webhooks/workflow/api/management/workflows/${local.names.intake}" : ""
    id            = local.logic_app_ids[local.names.intake]
    name          = local.names.intake
    trigger_name  = "When_called"
  }
}

output "resource_group_id" {
  description = "Resource id of the resource group that holds the Logic Apps."
  value       = module.rg.ids[var.resource_group_name]
}

output "resource_group_name" {
  description = "Name of the resource group that holds the Logic Apps."
  value       = var.resource_group_name
}

output "standard_apps" {
  description = "Only when hosting is standard, and empty otherwise: what modules/soar-standard-hosting builds each app from, keyed by the app's name. workflow_json is its one workflow, parameters_json its parameters.json, connections the connection names its connections.json needs, callees the apps it calls (each of which it must be allowed to ask for the callback URL of), identity the identity setting of an app that signs in as something other than itself (a ticket Logic App), inbound_service_tag the service tag its caller comes from (AzureSentinel for the dispatcher, ActionGroup for intake, null for an app nothing outside the network calls), and title what the app is for."
  value = {
    for name, app in module.definitions.standard : name => merge(app, {
      # Read from the identity itself and not built from its name, so the app that carries it is
      # created after it.
      identity = contains(values(local.names.tickets), name) ? {
        type         = "UserAssigned"
        identity_ids = [for system, ticket in local.names.tickets : module.ticket_identity.ids[local.ticket_identity_names[system]] if ticket == name]
        # What the app's telemetry is sent as: it has no identity of its own to send it with.
        client_id    = one([for system, ticket in local.names.tickets : module.ticket_identity.client_ids[local.ticket_identity_names[system]] if ticket == name])
        principal_id = one([for system, ticket in local.names.tickets : module.ticket_identity.principal_ids[local.ticket_identity_names[system]] if ticket == name])
      } : null
      # Microsoft Sentinel calls the dispatcher and an Azure Monitor action group calls intake, each
      # from its own service tag. Nothing outside the network calls any other app.
      inbound_service_tag = name == local.names.dispatcher ? "AzureSentinel" : name == local.names.intake ? "ActionGroup" : null
      # Intake's other callers, by address, let in as well as the action groups.
      inbound_ip_addresses = name == local.names.intake ? var.intake_allowed_caller_ips : []
      title                = try(module.definitions.workflows[name].title, name)
    })
  }
}

output "ticket_identities" {
  description = "What each ticket identity is created with, keyed by ticket system: its name, where it can be assigned (isolation_scope) and the resource types it can be assigned to (assignment_restrictions, null when the API version in use has no such property)."
  value       = { for system, name in local.ticket_identity_names : system => merge({ name = name }, local.ticket_identities[name]) }
}

output "ticket_identity_assignment_restrictions" {
  description = "The resource types each ticket identity can be assigned to, as Azure returns them, keyed by ticket system. An empty list means no restriction; null means the API version in use has no such property."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.assignment_restrictions[name] }
}

output "ticket_identity_client_ids" {
  description = "Client id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.client_ids[name] }
}

output "ticket_identity_ids" {
  description = "Resource id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.ids[name] }
}

output "ticket_identity_principal_ids" {
  description = "Object id of the identity each ticket Logic App signs in to its ticket system with, keyed by ticket system. This is the value the ticket system is given: ServiceNow maps it to an account, and the Jira app answers only the object ids it holds."
  value       = { for system, name in local.ticket_identity_names : system => module.ticket_identity.principal_ids[name] }
}

output "ticket_system" {
  description = "The ticket system new tickets are raised in."
  value       = local.ticket_system
}

output "workflow_ids" {
  description = "Resource id of every Logic App, keyed by its name. On Standard each is the id of the app that holds the workflow."
  value       = local.logic_app_ids
}

output "workflow_definitions" {
  description = "Every Logic App as it is deployed, keyed by its name: the definition, the parameters it is given, its identity and who may call it."
  value       = module.definitions.workflows
}

output "workflow_names" {
  description = "The Logic App names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = module.definitions.names
}
