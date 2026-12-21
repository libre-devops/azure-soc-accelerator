# Plans and applies the folder against mocked providers: no sign-in, and nothing created. It proves
# the federated credential names this repository and environment and nothing wider, that the identity
# is granted the two Graph permissions the stack always needs and Group.Create only on request, that
# it is given nothing on the state account unless asked, and that an identity which already exists
# is granted the same and nothing is made for it. The ids and app role ids below are made up.

mock_provider "azurerm" {}
mock_provider "azapi" {}

# The tenant's Microsoft Graph service principal, as the Graph permission module looks it up.
mock_provider "azuread" {
  mock_data "azuread_application_published_app_ids" {
    defaults = {
      result = { MicrosoftGraph = "00000003-0000-0000-c000-000000000000" }
    }
  }

  mock_data "azuread_service_principal" {
    defaults = {
      object_id = "55555555-5555-5555-5555-555555555555"
      app_role_ids = {
        "RoleManagement.ReadWrite.Defender" = "aaaaaaaa-0000-0000-0000-000000000001"
        "Directory.Read.All"                = "aaaaaaaa-0000-0000-0000-000000000002"
        "Group.Create"                      = "aaaaaaaa-0000-0000-0000-000000000003"
      }
    }
  }
}

# The resource group's id, which the identity module reads its name from.
override_resource {
  target = module.rg[0].azurerm_resource_group.this
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003"
  }
}

override_resource {
  target = module.identity[0].azurerm_user_assigned_identity.this
  values = {
    id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-ldo-uks-default-003/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-ldo-uks-default-002"
    client_id    = "66666666-6666-6666-6666-666666666666"
    principal_id = "77777777-7777-7777-7777-777777777777"
    tenant_id    = "11111111-1111-1111-1111-111111111111"
  }
}

run "the_identity_is_named_by_the_convention" {
  command = plan

  assert {
    condition     = local.rg_name == "rg-ldo-uks-default-003" && local.identity_name == "id-ldo-uks-default-002"
    error_message = "The resource group and identity should take the next free numbers by the naming convention, rg -003 and id -002."
  }
}

run "the_federated_subject_names_the_repository_and_environment" {
  command = plan

  assert {
    condition     = output.federated_subject == "repo:libre-devops/azure-soc-accelerator:environment:urbac"
    error_message = "By default only a job in the urbac environment of this repository should be able to sign in as the identity."
  }
}

run "another_repository_and_environment_make_their_own_subject" {
  command = apply

  variables {
    github_repository  = "example-org/soc-estate"
    github_environment = "urbac-prd"
  }

  assert {
    condition     = output.federated_subject == "repo:example-org/soc-estate:environment:urbac-prd"
    error_message = "The subject should be built from github_repository and github_environment."
  }

  assert {
    condition     = module.identity[0].federated_credentials["id-ldo-uks-default-002|github-urbac-prd"].subject == "repo:example-org/soc-estate:environment:urbac-prd" && module.identity[0].federated_credentials["id-ldo-uks-default-002|github-urbac-prd"].issuer == "https://token.actions.githubusercontent.com" && module.identity[0].federated_credentials["id-ldo-uks-default-002|github-urbac-prd"].audience == tolist(["api://AzureADTokenExchange"])
    error_message = "The identity should have one federated credential, for GitHub's issuer and Microsoft Entra ID's token exchange audience, with that subject."
  }
}

run "the_two_graph_permissions_are_always_granted" {
  command = apply

  assert {
    condition     = sort(keys(module.graph_permissions.graph_app_role_grant_ids)) == tolist(["urbac|Directory.Read.All", "urbac|RoleManagement.ReadWrite.Defender"])
    error_message = "The identity should be granted RoleManagement.ReadWrite.Defender and Directory.Read.All, and nothing else by default."
  }

  assert {
    condition     = output.client_id == "66666666-6666-6666-6666-666666666666" && output.principal_id == "77777777-7777-7777-7777-777777777777" && output.tenant_id == "11111111-1111-1111-1111-111111111111"
    error_message = "The outputs should give the identity's client id, object id and tenant."
  }
}

run "group_creation_is_granted_only_on_request" {
  command = apply

  variables {
    grant_group_creation = true
  }

  assert {
    condition     = sort(keys(module.graph_permissions.graph_app_role_grant_ids)) == tolist(["urbac|Directory.Read.All", "urbac|Group.Create", "urbac|RoleManagement.ReadWrite.Defender"])
    error_message = "With grant_group_creation, Group.Create should be granted beside the other two."
  }
}

run "an_identity_that_exists_is_granted_the_permissions_and_none_is_made" {
  command = apply

  # The managed identity your own runners run as, for one: its object id, made up here.
  variables {
    existing_identity_principal_id = "88888888-8888-8888-8888-888888888888"
    grant_group_creation           = true
    state_storage_account_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state/providers/Microsoft.Storage/storageAccounts/saexamplestate"
    state_container_name           = "tfstate"
  }

  assert {
    condition     = length(module.rg) == 0 && length(module.identity) == 0
    error_message = "Given an identity that exists, no resource group, identity or federated credential should be made."
  }

  assert {
    condition     = sort(keys(module.graph_permissions.graph_app_role_grant_ids)) == tolist(["urbac|Directory.Read.All", "urbac|Group.Create", "urbac|RoleManagement.ReadWrite.Defender"])
    error_message = "The identity given should be granted the same Graph permissions a new one would be."
  }

  assert {
    condition = (
      module.state_access[0].role_assignments["state_firewall|r0|p0"].principal_id == "88888888-8888-8888-8888-888888888888" &&
      module.state_access[0].role_assignments["state_blobs|r0|p0"].principal_id == "88888888-8888-8888-8888-888888888888" &&
      local.state_firewall_role_name == "Terraform state firewall (88888888-8888-8888-8888-888888888888)"
    )
    error_message = "The state roles should go to the identity given, and the firewall role should be named after it."
  }

  assert {
    condition     = output.principal_id == "88888888-8888-8888-8888-888888888888" && output.client_id == null && output.federated_subject == null && output.resource_id == null && output.tenant_id == null
    error_message = "The outputs should give the object id that was given, and nothing for an identity this folder did not make."
  }
}

run "an_identity_given_as_anything_but_an_object_id_is_refused" {
  command = plan

  # A resource id is the easy mistake: the Graph permissions are granted to the object id.
  variables {
    existing_identity_principal_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-runners/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-runners"
  }

  expect_failures = [var.existing_identity_principal_id]
}

run "nothing_is_granted_on_the_state_account_unless_asked" {
  command = plan

  assert {
    condition     = length(module.state_access) == 0
    error_message = "Without state_storage_account_id the identity should be given no Azure role."
  }
}

run "state_access_is_the_firewall_and_the_one_container" {
  # Applied against the mocks, so the assignments' scopes and roles can be read back.
  command = apply

  variables {
    state_storage_account_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state/providers/Microsoft.Storage/storageAccounts/saexamplestate"
    state_container_name     = "tfstate"
  }

  assert {
    condition     = local.state_container_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state/providers/Microsoft.Storage/storageAccounts/saexamplestate/blobServices/default/containers/tfstate"
    error_message = "Storage Blob Data Contributor should be scoped to the state container alone."
  }

  assert {
    condition     = local.state_resource_group_id == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state"
    error_message = "The custom role should be defined at the state account's resource group."
  }

  assert {
    condition     = length(module.state_access) == 1
    error_message = "With state_storage_account_id the state roles should be planned."
  }

  assert {
    condition = (
      module.state_access[0].role_assignments["state_firewall|r0|p0"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state/providers/Microsoft.Storage/storageAccounts/saexamplestate" &&
      module.state_access[0].role_assignments["state_blobs|r0|p0"].role_definition_name == "Storage Blob Data Contributor" &&
      module.state_access[0].role_assignments["state_blobs|r0|p0"].principal_id == "77777777-7777-7777-7777-777777777777" &&
      length(module.state_access[0].role_assignments) == 2
    )
    error_message = "The identity should get the firewall role on the state account and Storage Blob Data Contributor on its container, and nothing more."
  }
}

run "a_state_account_without_its_container_is_refused" {
  command = plan

  variables {
    state_storage_account_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-state/providers/Microsoft.Storage/storageAccounts/saexamplestate"
  }

  expect_failures = [var.state_container_name]
}

run "a_repository_not_written_as_owner_and_name_is_refused" {
  command = plan

  variables {
    github_repository = "https://github.com/libre-devops/azure-soc-accelerator"
  }

  expect_failures = [var.github_repository]
}

run "an_environment_name_with_a_colon_is_refused" {
  command = plan

  # A colon would let the subject say something other than one environment.
  variables {
    github_environment = "urbac:ref:refs/heads/main"
  }

  expect_failures = [var.github_environment]
}
