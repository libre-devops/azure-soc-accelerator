locals {
  env = terraform.workspace

  # The next free numbers by the naming convention: the platform holds rg -001, the SOAR rg -002 and
  # its ticket identity id -001.
  rg_name       = coalesce(var.resource_group_name, "rg-${var.short}-${var.loc}-${local.env}-003")
  identity_name = coalesce(var.identity_name, "id-${var.short}-${var.loc}-${local.env}-002")

  # An identity is made unless one that already exists is given. The permissions go to whichever it
  # is, and the state firewall role is named after it: the new identity's name, or the object id given.
  create_identity = var.existing_identity_principal_id == null
  principal_id    = local.create_identity ? module.identity[0].principal_ids[local.identity_name] : var.existing_identity_principal_id
  identity_label  = local.create_identity ? local.identity_name : var.existing_identity_principal_id

  # The token GitHub issues to a job in this repository and environment carries this subject, and
  # Microsoft Entra ID exchanges no other for the identity.
  github_issuer      = "https://token.actions.githubusercontent.com"
  federated_subject  = "repo:${var.github_repository}:environment:${var.github_environment}"
  federated_cred_key = "github-${var.github_environment}"

  # Microsoft Graph application permissions. RoleManagement.ReadWrite.Defender creates and changes
  # the unified RBAC roles and their assignments, and nothing else. Directory.Read.All lets the stack
  # check that each assignment goes to a group, and read the groups it is given. Group.Create only
  # when the stack creates the groups.
  graph_permissions = concat(
    ["RoleManagement.ReadWrite.Defender", "Directory.Read.All"],
    var.grant_group_creation ? ["Group.Create"] : [],
  )

  # The state account, when given: its resource group holds the custom role that opens the
  # firewall, and the container its blobs are read and written in.
  state_account            = var.state_storage_account_id == null ? null : provider::azurerm::parse_resource_id(var.state_storage_account_id)
  state_resource_group_id  = local.state_account == null ? null : "/subscriptions/${local.state_account.subscription_id}/resourceGroups/${local.state_account.resource_group_name}"
  state_container_id       = var.state_storage_account_id == null ? null : "${var.state_storage_account_id}/blobServices/default/containers/${coalesce(var.state_container_name, "-")}"
  state_firewall_role_name = "Terraform state firewall (${local.identity_label})"
}
