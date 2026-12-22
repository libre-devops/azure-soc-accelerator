# urbac: prerequisites

The identity the unified RBAC stack runs as, and the Microsoft Graph permissions it needs. It is
Terraform like everything else here, so what the identity may do is written down in this folder, and
it goes again with one destroy.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| Resource group | `rg-<short>-<loc>-<env>-003` | Holds the identity and nothing else, so whoever may change the SOC's resources cannot change it. |
| User-assigned managed identity | `id-<short>-<loc>-<env>-002` | What `urbac.yml` signs in as. |
| Federated credential | `github-<environment>` | Lets a GitHub Actions job sign in as the identity with the token GitHub gives it, so no secret exists. Only a job in `github_repository`, running in the GitHub environment `github_environment`, presents the subject it names: `repo:libre-devops/azure-soc-accelerator:environment:urbac` by default. |
| Graph application permissions | `RoleManagement.ReadWrite.Defender`, `Directory.Read.All` | The first creates and changes the unified RBAC roles and their assignments, and nothing else. The second lets the stack read the groups it is given and check that each assignment goes to a group. |
| Graph application permission, only with `grant_group_creation` | `Group.Create` | For the stack's `create_groups`: it lets the identity create groups, and manage only the groups it owns. The stack makes its identity an owner of every group it creates, which is what lets this stand in for `Group.ReadWrite.All`, a permission over every group in the tenant. |
| Azure roles on the state account, only with `state_storage_account_id` | see below | So `urbac.yml` can keep the stack's state beside the others'. |

The names follow the repository's naming convention, at the next free numbers, and
`resource_group_name` and `identity_name` replace them.

Each Graph permission is tenant-wide admin consent, and the identity is given nothing else in
Microsoft Entra ID and no Azure role but those on the state account. It cannot be signed in as from
anywhere but that one repository and environment: guard the environment with required reviewers, as
it is what stands between a workflow run and the tenant's Defender roles.

### An identity you already have

Give `existing_identity_principal_id`, the object id of an identity that already exists, and none is
made: no resource group, no identity and no federated credential. The Graph permissions, and the
state roles when asked for, go to that identity. It is for runners of your own that already run as a
managed identity: grant that identity the permissions here, name your runners in `URBAC_RUNS_ON`, set
`URBAC_SIGN_IN` to `managed-identity` and `URBAC_CLIENT_ID` to the identity's client id
([the stack's README](../README.md#running-it) has the two ways side by side).

Weigh it first. Whatever else runs on those runners can then change the tenant's Defender roles, so
an identity kept for this stack alone, which is the default here, is the narrower choice. Give the
object id (the principal id), not the client id or the resource id.

### The state account

`urbac.yml` keeps the stack's state in the same storage account as the other stacks, under its own
key, and opens the account's firewall to its runner for the run, as `deploy.yml` does. Given
`state_storage_account_id` and `state_container_name`, the identity gets the least that needs:

- a custom role, `Terraform state firewall (<identity>)`, with
  `Microsoft.Storage/storageAccounts/read` and `/write` and nothing else, assigned at the account.
  Opening and shutting the firewall is a write to the account; the built-in roles that give it also
  give the account's keys. A custom role can be defined no narrower than a resource group, so it is
  defined at the account's resource group and assigned at the account alone;
- Storage Blob Data Contributor on the state container alone, to read and write the state.

Without `state_storage_account_id` it gets neither, and you give it access to the state another way.

## Who applies it

Someone signed in to the Azure CLI who may grant Microsoft Graph application permissions (a
Privileged Role Administrator or a Global Administrator), create resources in the subscription and,
with `state_storage_account_id`, define and assign roles there (Owner of the state account's
resource group: creating a custom role needs more than assigning one). Once per tenant, before the
stack. Never a workflow:
granting Graph permissions is a right no workflow identity here should hold.

You also need Storage Blob Data Contributor on the state account, as for the stacks.

## Applying it

```sh
export TF_VAR_state_storage_account_id="/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.Storage/storageAccounts/<account>"
export TF_VAR_state_container_name="<container>"
just workspace=prd apply urbac-prerequisites
```

Add `TF_VAR_grant_group_creation=true` when the stack is to create its groups, and
`TF_VAR_github_repository` or `TF_VAR_github_environment` for a fork or another environment name.

| Variable | Default | What it does |
| --- | --- | --- |
| `github_repository` | `libre-devops/azure-soc-accelerator` | The repository, as `owner/name`, whose workflows may sign in as the identity. |
| `github_environment` | `urbac` | The GitHub environment they must run in. |
| `existing_identity_principal_id` | `null` | The object id of an identity that already exists, to grant the permissions to in place of making one. |
| `grant_group_creation` | `false` | Also grant `Group.Create`, for the stack's `create_groups`. |
| `state_storage_account_id` | `null` | The state account's resource id: give it to grant the state roles above. |
| `state_container_name` | `null` | The container that holds the state. Needed with `state_storage_account_id`. |
| `resource_group_name`, `identity_name` | by the convention | Other names. |
| `short`, `loc`, `location` | `ldo`, `uks`, `uksouth` | The naming convention's parts, and the region. |

Its outputs:

| Output | What it is |
| --- | --- |
| `client_id` | The identity's client id: set it as `URBAC_CLIENT_ID` on the repository or the `urbac` environment. |
| `tenant_id` | Its tenant, which `AZURE_TENANT_ID` already holds for the other workflows. |
| `principal_id` | Its object id in Microsoft Entra ID, which the permissions are granted to. |
| `resource_id` | Its Azure resource id. |
| `federated_subject` | The subject a job must present to sign in as it. |
| `graph_permissions` | The Graph permissions it holds. |

Given an identity that already exists, `principal_id` is the one given and `graph_permissions` what
it was granted; the other four are null, as this folder made nothing to describe.

Then create the GitHub environment `urbac`, with required reviewers, and set `URBAC_CLIENT_ID`. The
state variables `urbac.yml` reads are the ones `deploy.yml` reads.

Its state is kept beside the stacks', under its own key,
`azure-soc-accelerator-urbac-prerequisites.tfstate`.

## Taking it away

After the stack is destroyed:

```sh
just workspace=prd destroy urbac-prerequisites
```

The identity, its federated credential, its Graph permissions and any state roles go with it. The
unified RBAC roles the stack made stay until the stack is destroyed, and once the identity is gone,
only a person in the portal can change them.
