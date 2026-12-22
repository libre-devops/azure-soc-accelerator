# urbac: prerequisites

This folder creates the identity the unified RBAC stack runs as and grants the Microsoft Graph
permissions it needs. It is Terraform, like the rest of the repository, so the identity's
permissions are defined in this folder and are removed again with one destroy.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| Resource group | `rg-<short>-<loc>-<env>-003` | Contains only the identity, so that people who can change the SOC's resources cannot change it. |
| User-assigned managed identity | `id-<short>-<loc>-<env>-002` | The identity `urbac.yml` signs in as. |
| Federated credential | `github-<environment>` | Allows a GitHub Actions job to sign in as the identity with the token GitHub issues to it, so there is no secret. Only a job in `github_repository` that runs in the GitHub environment `github_environment` presents the matching subject, which is `repo:libre-devops/azure-soc-accelerator:environment:urbac` by default. |
| Graph application permissions | `RoleManagement.ReadWrite.Defender`, `Directory.Read.All` | The first allows creating and changing the unified RBAC roles and their assignments, and nothing else. The second allows the stack to read the groups it is given and to check that each assignment goes to a group. |
| Graph application permission, only with `grant_group_creation` | `Group.Create` | For the stack's `create_groups`. It allows the identity to create groups and to manage only the groups it owns. The stack makes its identity an owner of every group it creates, so this permission is enough and `Group.ReadWrite.All`, which covers every group in the tenant, is not needed. |
| Azure roles on the state account, only with `state_storage_account_id` | see below | Allow `urbac.yml` to store the stack's state alongside the other stacks' state. |

The names follow the repository's naming convention and use the next free numbers. Set
`resource_group_name` and `identity_name` to override them.

Each Graph permission is granted with tenant-wide admin consent. The identity gets nothing else in
Microsoft Entra ID and no Azure role other than those on the state account. Only a job in that
repository and environment can sign in as it. Protect the environment with required reviewers,
because the environment is what separates a workflow run from the tenant's Defender roles.

### Using an existing identity

Set `existing_identity_principal_id` to the object id of an existing identity and this folder
creates no resource group, no identity and no federated credential. The Graph permissions, and the
state roles if requested, are granted to that identity instead. This option is for your own runners
that already run as a managed identity. Grant that identity the permissions here, set
`URBAC_RUNS_ON` to your runners, and set `URBAC_SIGN_IN` to `managed-identity` and `URBAC_CLIENT_ID`
to the identity's client id. [The stack's README](../README.md#usage) compares the two options
side by side.

Consider the trade-off first. Anything else that runs on those runners can then change the tenant's
Defender roles, so an identity dedicated to this stack, which is the default, is the more
restrictive choice. Supply the object id (the principal id), not the client id or the resource id.

### State account access

`urbac.yml` stores the stack's state in the same storage account as the other stacks, under its own
key. Like `deploy.yml`, it opens the account's firewall to its runner for the run. When
`state_storage_account_id` and `state_container_name` are set, the identity gets the minimum access
this needs:

- A custom role, `Terraform state firewall (<identity>)`, with only
  `Microsoft.Storage/storageAccounts/read` and `/write`, assigned at the account. Opening and
  closing the firewall is a write to the account, and the built-in roles that allow it also give
  access to the account's keys. A custom role cannot be defined at a scope narrower than a resource
  group, so it is defined at the account's resource group and assigned only at the account.
- Storage Blob Data Contributor on the state container only, to read and write the state.

Without `state_storage_account_id` the identity gets neither, and you must give it access to the
state another way.

## Required permissions

A person signed in to the Azure CLI applies it, once per tenant, before the stack. They must be able
to:

- grant Microsoft Graph application permissions (a Privileged Role Administrator or a Global
  Administrator);
- create resources in the subscription;
- with `state_storage_account_id`, define and assign roles in that subscription. This needs Owner on
  the state account's resource group, because creating a custom role needs more than assigning one.

Do not apply it from a workflow. No workflow identity in this repository should have the right to
grant Graph permissions.

You also need Storage Blob Data Contributor on the state account, as you do for the stacks.

## Deployment

```sh
export TF_VAR_state_storage_account_id="/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.Storage/storageAccounts/<account>"
export TF_VAR_state_container_name="<container>"
just workspace=prd apply urbac-prerequisites
```

Add `TF_VAR_grant_group_creation=true` if the stack will create its groups. Set
`TF_VAR_github_repository` or `TF_VAR_github_environment` for a fork or a different environment
name.

| Variable | Default | What it does |
| --- | --- | --- |
| `github_repository` | `libre-devops/azure-soc-accelerator` | The repository, as `owner/name`, whose workflows can sign in as the identity. |
| `github_environment` | `urbac` | The GitHub environment those workflows must run in. |
| `existing_identity_principal_id` | `null` | The object id of an existing identity to grant the permissions to, instead of creating one. |
| `grant_group_creation` | `false` | Also grants `Group.Create`, for the stack's `create_groups`. |
| `state_storage_account_id` | `null` | The state account's resource id. Set it to grant the state roles described above. |
| `state_container_name` | `null` | The container that stores the state. Required with `state_storage_account_id`. |
| `resource_group_name`, `identity_name` | from the naming convention | Override the generated names. |
| `short`, `loc`, `location` | `ldo`, `uks`, `uksouth` | The naming convention's components, and the region. |

Outputs:

| Output | What it is |
| --- | --- |
| `client_id` | The identity's client id. Set it as `URBAC_CLIENT_ID` on the repository or the `urbac` environment. |
| `tenant_id` | The identity's tenant. `AZURE_TENANT_ID` already has this value for the other workflows. |
| `principal_id` | The identity's object id in Microsoft Entra ID, which the permissions are granted to. |
| `resource_id` | The identity's Azure resource id. |
| `federated_subject` | The subject a job must present to sign in as the identity. |
| `graph_permissions` | The Graph permissions the identity has. |

With an existing identity, `principal_id` is the id you supplied and `graph_permissions` lists what
it was granted. The other four outputs are null, because this folder created nothing for them to
describe.

After the apply, create the GitHub environment `urbac` with required reviewers, and set
`URBAC_CLIENT_ID`. `urbac.yml` reads the same state variables as `deploy.yml`.

The state for this folder is stored alongside the stacks' state, under its own key,
`azure-soc-accelerator-urbac-prerequisites.tfstate`.

## Teardown

After the stack has been destroyed, run:

```sh
just workspace=prd destroy urbac-prerequisites
```

This removes the identity, its federated credential, its Graph permissions and any state roles. The
unified RBAC roles the stack created remain until the stack is destroyed. Once the identity is gone,
they can be changed only by a person in the portal.

The destroy takes about eight minutes with the state roles, against about three for the apply. Most
of that time is Azure removing the custom role.
