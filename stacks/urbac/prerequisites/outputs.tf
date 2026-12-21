output "client_id" {
  description = "The identity's client id: urbac.yml signs in as it, so set it as the URBAC_CLIENT_ID variable on the repository or the urbac environment. Null when an existing identity was given: use that identity's own client id."
  value       = local.create_identity ? module.identity[0].client_ids[local.identity_name] : null
}

output "federated_subject" {
  description = "The subject of the federated credential: the only GitHub Actions jobs that may sign in as the identity are those that present it. Null when an existing identity was given, as no credential is made for it."
  value       = local.create_identity ? local.federated_subject : null
}

output "graph_permissions" {
  description = "The Microsoft Graph application permissions granted to the identity."
  value       = local.graph_permissions
}

output "principal_id" {
  description = "The identity's object id in Microsoft Entra ID: what its Graph permissions, and any state role, are granted to."
  value       = local.principal_id
}

output "resource_id" {
  description = "The identity's Azure resource id. Null when an existing identity was given."
  value       = local.create_identity ? module.identity[0].ids[local.identity_name] : null
}

output "tenant_id" {
  description = "The identity's tenant: set it as AZURE_TENANT_ID, as the other workflows have it. Null when an existing identity was given."
  value       = local.create_identity ? module.identity[0].tenant_ids[local.identity_name] : null
}
