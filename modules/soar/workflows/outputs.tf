output "gate" {
  description = "For each workflow, what the offline checks need: the rendered definition, the parameters the deployment supplies (with their values, for the scenario tests) and the connections it wires."
  value = {
    for name, w in local.workflows : name => {
      connections = keys(try(w.connections, {}))
      definition  = w.definition
      parameters  = w.parameters
      standard    = try(local.standard_apps[name], null)
      supplied    = keys(w.parameters)
    }
  }
}

output "dispatcher_playbook_id" {
  description = "The id Microsoft Sentinel runs the dispatcher by, for an automation rule's playbook. On Consumption it is the Logic App's id. On Standard it is the app's id and then /workflows/ and the workflow's name."
  value       = local.dispatcher_playbook_id
}

output "ids" {
  description = "The resource id each workflow will have: the dispatcher, intake, skipped, sync, a map of responder key to id and a map of ticket system to id."
  value       = local.ids
}

output "names" {
  description = "The workflow names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = local.names
}

output "standard" {
  description = "Only when hosting is standard, and empty otherwise. For each app, keyed by name: workflow_json (its one workflow, stateful, with no parameter declarations), parameters_json (the app's parameters.json), connections (the connection names its connections.json needs) and callees (the apps it calls, each of which it needs a role on to read the trigger's address)."
  value = {
    for name, app in local.standard_apps : name => {
      callees         = app.callees
      connections     = app.connections
      parameters_json = app.parameters_json
      workflow_json   = app.workflow_json
    }
  }

  precondition {
    condition     = alltrue([for app in values(local.standard_apps) : app.unconverted == 0])
    error_message = "A call to another Logic App was not rewritten for Standard, in: ${join(", ", [for name, app in local.standard_apps : name if app.unconverted > 0])}. A Workflow action must be written as the templates write it: type, description, runAfter, then inputs with the host block first."
  }

  precondition {
    condition     = alltrue([for app in values(local.standard_apps) : length(app.unsupplied) == 0])
    error_message = "A parameter is declared with no default and given no value: ${join("; ", [for name, app in local.standard_apps : "${name}: ${join(", ", app.unsupplied)}" if length(app.unsupplied) > 0])}."
  }
}

output "sweep_query" {
  description = "The sweep's query as deployed, with the deployment's lookback, grace period and batch size in place."
  value       = local.sweep_query

  precondition {
    condition = alltrue([
      for line in ["let Lookback = ", "let Grace = ", "let Batch = "] : strcontains(local.sweep_query_file, line)
    ])
    error_message = "queries/sweep.kql must keep its three let lines (Lookback, Grace and Batch): the deployment's values are written into them."
  }
}

output "watch_query" {
  description = "Watch's query as deployed, with the deployment's offsets, interval, timer start and lookback in place."
  value       = local.watch_query

  precondition {
    condition = alltrue([
      for line in ["let Offsets = ", "let Interval = ", "let Anchor = ", "let Lookback = "] : strcontains(local.watch_query_file, line)
    ])
    error_message = "queries/watch.kql must keep its four let lines (Offsets, Interval, Anchor and Lookback): the deployment's values are written into them."
  }
}

output "workflows" {
  description = "Every workflow, whole, keyed by name, in the form the workflow module's workflows input takes."
  value       = local.workflows
}
