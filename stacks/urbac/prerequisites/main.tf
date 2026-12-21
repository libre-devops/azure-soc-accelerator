# The identity the unified RBAC stack runs as: a user-assigned managed identity that a GitHub Actions
# job in one repository and one environment signs in as, through a federated credential, so no
# secret exists anywhere. It is granted the Microsoft Graph application permissions the stack needs
# and nothing in Azure, except, when asked, enough on the state account to keep the stack's state.
#
# Given existing_identity_principal_id, no identity is made: the same permissions go to the identity
# named, such as the managed identity your own runners already run as.

module "tags" {
  source  = "libre-devops/tags/azurerm"
  version = "~> 4.0"

  cost_centre     = var.cost_centre
  owner           = var.owner
  deployed_branch = var.deployed_branch
  deployed_repo   = var.deployed_repo
  additional_tags = { Application = "azure-soc-accelerator" }

  # LastUpdated changes on every plan; left on, every apply would update every resource's tags.
  include_timestamp_tags = false
}

# A resource group of its own, so the identity is kept apart from the SOC's resources, and whoever
# may change those is not thereby able to change it.
module "rg" {
  source  = "libre-devops/rg/azurerm"
  version = "~> 5.1"
  count   = local.create_identity ? 1 : 0

  resource_groups = [{ name = local.rg_name, location = var.location, tags = merge(module.tags.tags, { "hidden-title" = "SOC unified RBAC" }) }]
}

module "identity" {
  source  = "libre-devops/user-assigned-managed-identity/azurerm"
  version = "~> 5.1"
  count   = local.create_identity ? 1 : 0

  resource_group_id = module.rg[0].ids[local.rg_name]
  location          = var.location
  tags              = module.tags.tags

  user_assigned_identities = {
    (local.identity_name) = {
      federated_credentials = {
        (local.federated_cred_key) = {
          issuer   = local.github_issuer
          subject  = local.federated_subject
          audience = ["api://AzureADTokenExchange"]
        }
      }
    }
  }
}

# Each permission is tenant-wide admin consent: granting them needs a Privileged Role Administrator
# or a Global Administrator, which is why a person applies this folder.
module "graph_permissions" {
  source  = "libre-devops/role-assignment/azuread"
  version = "~> 4.3"

  graph_app_role_grants = {
    urbac = {
      principal_object_id = local.principal_id
      role_names          = local.graph_permissions
    }
  }
}

# Only when the stack's state is kept in the state account, as urbac.yml keeps it. The workflow opens
# the account's firewall to its runner for the run and shuts it after, which needs read and write on
# the account itself; no built-in role gives that without also giving the account's keys, so a custom
# role gives those two actions and nothing else, at the account alone. Storage Blob Data Contributor
# on the state container alone reads and writes the state.
module "state_access" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.2"
  count   = var.state_storage_account_id == null ? 0 : 1

  role_definitions = {
    (local.state_firewall_role_name) = {
      # A custom role can be assignable at a resource group at the narrowest, so it is defined at
      # the account's resource group and assigned at the account.
      scope       = local.state_resource_group_id
      description = "Lets ${local.identity_label} open the Terraform state account's firewall to its runner for a run, and shut it again. Read and write on storage accounts, and none of their keys or data."
      permissions = {
        actions = [
          "Microsoft.Storage/storageAccounts/read",
          "Microsoft.Storage/storageAccounts/write",
        ]
      }
    }
  }

  role_assignments = {
    state_firewall = {
      scope                = var.state_storage_account_id
      principal_ids        = [local.principal_id]
      role_definition_keys = [local.state_firewall_role_name]
      principal_type       = "ServicePrincipal"
    }
    state_blobs = {
      scope          = local.state_container_id
      principal_ids  = [local.principal_id]
      role_names     = ["Storage Blob Data Contributor"]
      principal_type = "ServicePrincipal"
    }
  }
}
