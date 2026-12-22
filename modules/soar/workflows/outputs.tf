output "gate" {
  description = "For each workflow, what the offline checks need: the rendered definition, the parameters the deployment supplies (with their values, for the scenario tests) and the connections it wires."
  value = {
    for name, w in local.workflows : name => {
      connections = keys(try(w.connections, {}))
      definition  = w.definition
      parameters  = w.parameters
      supplied    = keys(w.parameters)
    }
  }
}

output "ids" {
  description = "The resource id each workflow will have: the dispatcher, intake, skipped, sync, a map of responder key to id and a map of ticket system to id."
  value       = local.ids
}

output "names" {
  description = "The workflow names: the dispatcher, intake, skipped, sync, sweep, watch, a map of responder key to name and a map of ticket system to name."
  value       = local.names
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
