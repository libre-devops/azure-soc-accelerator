# urbac

Microsoft Defender XDR unified role-based access control (unified RBAC) as code. The SOC's roles are
written down once, in `role-model.yaml`: what each role may do, what it inherits, and which data
sources it covers. This stack deploys them as unified RBAC custom roles and assigns each one to a
single Microsoft Entra ID security group, over the data sources it names and no others. People are
given access by joining a group, never by being added to a role.

It stands alone. It needs nothing from the other stacks and they need nothing from it, so `all` never
takes it: it is planned, applied and destroyed by name, and from GitHub only by `urbac.yml`.

It has not yet been applied to a real tenant. Everything below has been planned against mocked
providers and tested offline; the first real run is the one [The first run in a tenant](#the-first-run-in-a-tenant)
describes.

![Libre DevOps - Defender Unified RBAC Diagram](docs/diagrams/export/urbac-Overview.svg)

## Opt-in, and opt-in again for groups

Nothing is deployed unless you ask for it, and no group is made unless you ask for that as well:

- `roles` is empty by default, and an empty `roles` plans nothing at all. A role is deployed only
  once it is named there.
- `create_groups` is off by default. Without it, a role is assigned only to a group you name in
  `group_object_ids`, and a role with neither gets its role definition and no assignment, so nobody
  holds it (the `roles_without_group` output lists them). With it, each named role without a group
  gets an empty security group, `SG-<role>`.

A group you name has to be that role's own: a security group called `SG-` and the role's name, such
as `SG-XDR-SOC-Reader`, given to no other role. The plan fails otherwise. Twenty role names against
twenty object ids is an easy list to get wrong, and an id beside the wrong role would hand that role
to another role's people; the name is what catches it before anything is assigned.

And a named role is refused, before anything is planned, while anything it needs is unconfirmed in
`permission-catalogue.yaml`: a permission, a data source, a Sentinel workspace, or a placeholder in
the model. The message names the role, the keys and what to do:

```text
These roles use permissions the catalogue has not confirmed, so they are refused: XDR-SOC-Reader
(security_data_basics:read, automation_rules:read, playbooks:read). Confirm each key's action
strings in a tenant and record them in permission-catalogue.yaml ...
```

Today the catalogue confirms nothing, so every role is refused: see [The permission catalogue](#the-permission-catalogue).

## What is in this folder

| Path | What it is |
| --- | --- |
| `role-model.yaml` | The roles: what each is used for, its permission keys, what it inherits, its data sources and its access tier. The source of truth. |
| `permission-catalogue.yaml` | The Microsoft Graph strings behind each permission key, and the identifiers behind each data source and Sentinel workspace, each marked confirmed or not. |
| `docs/role-matrix.md` | The model as tables: each role's permissions and what it is used for, then roles as rows and permissions as columns. Written by `just matrix`, never by hand, and a test fails when it is out of date. |
| `docs/diagrams/` | The stack's [diagrams](#diagrams), as a draw.io file and each page exported as an SVG. |
| `*.tf` | The stack. It reads the two YAML files and calls the [xdr-urbac-role-assignment module](https://registry.terraform.io/modules/libre-devops/xdr-urbac-role-assignment/msgraph/latest), and the [group module](https://registry.terraform.io/modules/libre-devops/group/azuread/latest) when it creates groups. |
| `tests/` | `terraform test` with both providers mocked. The catalogues and models in `tests/fixtures/` are made up: their action strings (`microsoft.xdr/test/...`) and identifiers are stand-ins, never read from a tenant. |
| `tool/` | `urbac-model`, the Python tool that checks the model, writes the matrix, and reads a tenant to compare or to discover. |
| `justfile` | The tool's recipes. Run `just` here to list them. |
| `prerequisites/` | The managed identity the stack runs as, applied once per tenant by an administrator: see [its README](prerequisites/README.md). |

## The role model

Twenty roles, named `XDR-<function>-<level>`, are given for what people do (triage, investigate,
engineer, administer) rather than for which product they touch: an analyst has one role over every
workload, not five product roles. Administering a product's own settings is the exception, through
one `XDR-Workload-Admin-<workload>` role per workload, scoped to that workload alone.

Each role, the permissions it holds and what it is used for. `just matrix` writes this table from
`role-model.yaml`, and a test fails when the two differ, so it is never edited by hand:

<!-- role-table:start (written by `just matrix` from role-model.yaml; do not edit by hand) -->
| Role | Permissions | Used for |
| --- | --- | --- |
| `XDR-SOC-Reader` | `security_data_basics:read`, `automation_rules:read`, `playbooks:read` | Stakeholders, and people shadowing the SOC, who need to see incidents, alerts and hunting and change nothing. |
| `XDR-SOC-Analyst-T1` | `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read` | First-line analysts on shift, for triage: classifying, assigning and closing incidents, and first containment. |
| `XDR-SOC-Analyst-T2` | `basic_live_response:manage`, `file_collection:manage`, `email_quarantine:manage`, `email_advanced_actions:manage`, `email_content_alert_linked:read`, `execute_hard_actions:manage`<br>Inherited from `XDR-SOC-Analyst-T1`: `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read` | Second-line analysts investigating an incident: live response, collecting files, email actions and hard containment. |
| `XDR-SOC-Analyst-T3` | `advanced_live_response:manage`, `approve_soft_actions:manage`, `analytics_jobs_schedule:read`<br>Inherited from `XDR-SOC-Analyst-T2`: `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read`, `basic_live_response:manage`, `file_collection:manage`, `email_quarantine:manage`, `email_advanced_actions:manage`, `email_content_alert_linked:read`, `execute_hard_actions:manage` | Incident leads and threat hunters: scripts on devices through advanced live response, and approving soft actions. |
| `XDR-SOC-Lead` | `security_data_basics:read`, `approve_hard_actions:manage`, `automation_rules:read`, `playbooks:read` | SOC and shift leads approving the soft and hard actions analysts raise, so nobody approves an action they carry out. |
| `XDR-Detection-Engineer` | `security_data_basics:read`, `email_metadata:read`, `detection_tuning:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read` | Detection engineers writing and tuning custom detections, alert tuning, indicators of compromise and Sentinel analytics rules. |
| `XDR-Automation-Engineer` | `security_data_basics:read`, `automation_rules:manage`, `playbooks:manage`, `integrations:manage`, `execute_query_actions:manage`, `execute_soft_actions:manage` | Engineers who build and run automation rules, playbooks and integrations, test runs included. |
| `XDR-Platform-Engineer` | `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `data:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read`, `playbooks:read`, `integrations:read` | Platform engineers looking after the Sentinel data lake: tables, retention, tiering and jobs, with settings read-only. |
| `XDR-Platform-Admin` | `core_security_settings:manage`, `system_settings:manage`<br>Inherited from `XDR-Platform-Engineer`: `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `data:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read`, `playbooks:read`, `integrations:read` | Platform owners changing core and system settings across Defender XDR. It cannot give anyone access. |
| `XDR-Workload-Admin-Endpoint` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Endpoint, for that product's settings and no other's. |
| `XDR-Workload-Admin-Identity` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Identity, for that product's settings and no other's. |
| `XDR-Workload-Admin-Email` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Office 365, for that product's settings and no other's. |
| `XDR-Workload-Admin-CloudApps` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Cloud Apps, for that product's settings and no other's. |
| `XDR-Posture-Reader` | `vulnerability_management:read`, `exposure_management:read` | Infrastructure and service owners who need to see the vulnerabilities and exposure of what they run. |
| `XDR-Posture-Remediator` | `remediation_handling:manage`<br>Inherited from `XDR-Posture-Reader`: `vulnerability_management:read`, `exposure_management:read` | Service owners' teams raising and tracking the remediation work for those vulnerabilities. |
| `XDR-Posture-Manager` | `exception_handling:manage`, `application_handling:manage`, `security_baseline_assessment:manage`, `exposure_management:manage`<br>Inherited from `XDR-Posture-Remediator`: `vulnerability_management:read`, `exposure_management:read`, `remediation_handling:manage` | Vulnerability management leads: exceptions, blocking applications, security baselines and exposure management. |
| `XDR-AppSec-Scanner` | `run_scan:manage`, `upload_results:manage`, `scan_results:read`, `scan_results:manage` | Application security engineers running AI code scans and managing their results. |
| `XDR-Email-Content-Investigator` | `security_data_basics:read`, `email_metadata:read`, `email_content:read`, `email_content_quarantine:read` | A named investigator reading email content and attachments for one authorised investigation. No other role may read mail. |
| `XDR-Access-Admin` | `authorization:read`, `authorization:manage` | The access or identity team changing unified RBAC roles and device groups. It can do nothing else. |
| `XDR-Auditor` | `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `vulnerability_management:read`, `exposure_management:read`, `automation_rules:read`, `playbooks:read`, `integrations:read`, `analytics_jobs_schedule:read`, `scan_results:read` | Internal and external auditors, for the length of an audit: read-only across data, settings, roles and automation. |
<!-- role-table:end -->

No role here is for break glass, and none holds everything. Global Administrator and Security
Administrator pass over unified RBAC, so break glass is those Microsoft Entra ID accounts, kept
outside this model: see [What stays outside](#what-stays-outside). Within it, the role that manages
access, `XDR-Access-Admin`, manages nothing else, and no other role can give anyone access.

[docs/role-matrix.md](docs/role-matrix.md) has the same table, then each role's tier and data
sources, and every role against every permission.

**Used for.** Each role says, in `used_for`, who holds it and why. It is written for the people
reading the model and is in the table above; the tenant never sees it. A role's `description` is what
its role definition carries in the tenant.

**Permission keys.** A role lists keys such as `alerts:manage`, which `permission_catalogue` at the
top of the model groups as the Defender portal does. A key says what is meant; the catalogue says
which Graph strings it stands for.

**Inheritance.** A role may inherit one other role, and holds its permissions as well as its own:
`XDR-SOC-Analyst-T3` inherits T2, which inherits T1. Unified RBAC has no inheritance of its own, so
the stack writes each role out in full, every key once. A chain may be four roles deep; a deeper
one, a cycle, or a parent the model does not have stops the plan.

**Data source sets.** A role names a set, such as `soc`, which names workloads, Sentinel workspaces,
or other sets, up to four levels deep. Every data source is named: nothing is ever assigned over
"every data source", now or in future, so a new workspace or workload never gives anyone access by
accident. A set whose name starts `sentinel_` holds Sentinel workspaces by name; the
`sentinel_workspace_names` variable replaces every such set, for another tenant, without editing the
model. Out of the box it names `log-ldo-uks-prd-001`, the production workspace by this repository's
naming convention.

**Access tiers.** Each role has a tier, which says how membership of its group should be controlled.
The stack records it and does not enforce it: group membership is governed in Microsoft Entra ID
(PIM for Groups for the eligible tiers, access packages for standing and time-bound access), outside
this stack.

| Tier | Membership | To activate | For at most | Approval | Review |
| --- | --- | --- | --- | --- | --- |
| A | Standing, or a time-bound access package | Nothing | The package's expiry, where set | The manager, on request | Quarterly |
| B | Eligible | Self-activated, with a reason | 9 hours (one shift) | None | Quarterly |
| C | Eligible | A reason and a ticket reference | 8 hours | None | Quarterly |
| D | Eligible | A reason and a ticket reference | 4 hours | One approver from the owning team | Monthly |
| E | Eligible | A reason and a ticket reference | 2 hours | A named approver outside the requester's team | Monthly, and an alert on every activation |

No one approves their own activation for tiers D and E. A SOC that runs T1 as standing access for
round-the-clock shifts can make `XDR-SOC-Analyst-T1` tier A, and should record why.

## The permission catalogue

Microsoft has not published a complete list of the Graph strings (the `allowedResourceActions` in
the `microsoft.xdr` namespace) behind each permission in the Defender portal, and the identifiers a
role assignment uses for each workload and each Sentinel workspace are read from a tenant. So
`permission-catalogue.yaml` starts with nothing confirmed:

- each permission key has an empty `actions` list and `confirmed: false`;
- a few keys carry a `hint`, a string seen in Microsoft's own examples. A hint is where to start
  looking, and is never deployed;
- each data source (`endpoint`, `identity`, `office365`, `cloud_apps`) has a hint (`Mde`, `Mdi`,
  `Mdo`, `Mda`), and each Sentinel workspace an empty `app_scope_id`.

An entry counts once it is `confirmed: true`, with its value and the date it was read
(`confirmed_on`). `just discover --write` sets all three for exactly what it read, and nothing else.
The stack uses confirmed entries only, so a role deploys once everything it needs has been read from
a tenant, and not before.

## The first run in a tenant

Do it in a lab or non-production tenant first. In order, with each step's number as the page shows it:

![Libre DevOps - Defender Unified RBAC Model to Tenant Diagram](docs/diagrams/export/urbac-Model-to-tenant.svg)

1. **Fit the model to the estate.** Name your Sentinel workspaces in the `sentinel_` sets, or give
   them as `sentinel_workspace_names`, and fill in the `appsec` placeholder once the data source for
   code scanning is known (until then `XDR-AppSec-Scanner` is refused). `just lint` checks the result.
2. **Create the identity.** An administrator applies [prerequisites/](prerequisites/README.md), which
   makes the managed identity the stack runs as and grants its Graph permissions, then sets
   `URBAC_CLIENT_ID` for `urbac.yml`.
3. **Discover the catalogue.** In the Defender portal (Permissions, Microsoft Defender XDR, Roles),
   make temporary roles, each assigned to an empty test group:
   - one custom role per permission, with only that permission ticked, named
     `urbac-discover <key>`, such as `urbac-discover alerts:manage`;
   - one assignment per data source, over only that workload or Sentinel workspace, named
     `urbac-discover <name>`, such as `urbac-discover endpoint` or `urbac-discover log-ldo-uks-prd-001`.

   Then `just discover` reads them back and says what each one shows, with a warning for anything
   that looks wrong (a permission that came out as several strings, or one string proposed for two
   keys). When it reads right, `just discover --write` records it in the catalogue, confirmed today.
   Review the change to `permission-catalogue.yaml` like any other, then delete the temporary roles
   in the portal: the tool never creates or deletes anything there.
4. **Lint.** `just lint` checks the model and the catalogue against the twelve rules below and
   against each other, and says what is still unconfirmed.
5. **Deploy the roles, with no members.** Name the roles in `roles`, and either name existing,
   empty groups in `group_object_ids` or turn on `create_groups`. Plan, read the plan, apply.
6. **Review the matrix.** [docs/role-matrix.md](docs/role-matrix.md) is the model as a table, kept
   current by the tests; `just matrix --xlsx role-matrix.xlsx` also writes a workbook to pass round.
   `just diff --roles <names>` compares what the tenant now has with the model.
7. **Add members.** Map the people who hold access today to the new groups, using their current role
   assignments as the input; anyone who does not map is reviewed, not carried over. Set up PIM for
   Groups and access packages for the tiers.
8. **Turn unified RBAC on**, by hand in the Defender portal and under change control, workload by
   workload, Sentinel workspaces last. Until a workload is turned on, its own permissions model
   still decides who may do what there, and the new roles change nothing; once it is on, the new
   roles decide. That is why members come first. Turning a workload on cannot be done through the
   API, and neither can removing the roles Microsoft imports when it is turned on.
9. **Retire the old access** after a settling period: the product roles and the Azure role
   assignments people held for Sentinel.

## The twelve rules

`just lint` fails when any of these fails, and CI runs it on every pull request and on main.

1. Every permission key a role names is listed in `permission_catalogue`.
2. Every role name is `XDR-` followed by words of letters and digits joined by hyphens, and each role
   has exactly one group, `SG-` and the role's name.
3. Every role has a description, its data sources and an access tier from A to E.
4. Nothing asks for every data source, or future data sources, and Sentinel workspaces are named,
   never given as an id or a wildcard.
5. A role that manages access (`authorization:manage`) manages nothing else.
6. No role may both carry out hard actions and approve them.
7. Reading email content and attachments (`email_content:read`, `email_content_quarantine:read`)
   belongs to `XDR-Email-Content-Investigator` alone, which is tier E.
8. Advanced live response, which runs scripts on devices, is only in tier D or E roles.
9. Only `XDR-Platform-Engineer` and `XDR-Platform-Admin` may manage data (`data:manage`).
10. A workload admin role covers exactly one data source, and it is not a Sentinel workspace.
11. A role covering Sentinel holds `alerts:manage` and `response:manage` together or neither, so it
    matches Microsoft's mapping of the Sentinel Responder role exactly.
12. Once inheritance is worked out, no role lists a permission twice.

The tool also checks the model's shape (versions, unknown fields, duplicate keys, a `used_for` on
every role), that inheritance and data source sets resolve, and that the catalogue matches the model
key for key, with each confirmed entry carrying a value and a date.

## What stays outside

Unified RBAC cannot hold everything Sentinel needs. These are Azure role assignments, made where the
rest of the estate's Azure roles are made, and are not drift:

| Who | Azure role | Scope | Why |
| --- | --- | --- | --- |
| SOC T1 to T3 groups | Microsoft Sentinel Playbook Operator, or a custom equivalent | The playbooks' resource group | Running a Logic App playbook by hand is not in unified RBAC |
| Detection and platform engineer groups | Workbook Contributor, or a custom equivalent | The Sentinel resource group | Editing workbooks is not in unified RBAC |
| The Azure Security Insights service principal | Microsoft Sentinel Automation Contributor | The playbooks' resource group | Lets automation rules run playbooks; not for people |
| Logic App and automation managed identities | A custom least-privilege role (read and update Sentinel incidents) | The Sentinel workspace | Unified RBAC cannot give a service principal Sentinel permissions |
| The identity that deploys the infrastructure | Custom contributor and role assignment roles | The Sentinel subscription or resource groups | Deploys Sentinel itself |
| This stack's identity | The Graph application permission `RoleManagement.ReadWrite.Defender` | The tenant | Deploys this model; nothing else should hold it |

When a Sentinel workspace is turned over to unified RBAC, Microsoft gives its own unified RBAC
application User Access Administrator on the workspace, and copies unified RBAC assignments into
Azure role assignments there. Microsoft manages those: leave them out of drift checks and of any
alert on new role assignments, and never edit them in Azure.

Also outside this stack:

- **Group membership.** PIM for Groups and access packages, which enforce the access tiers, are set
  up in Microsoft Entra ID. The stack creates groups empty, when asked, and never adds or removes a
  member.
- **Microsoft Entra ID directory roles.** Global Administrator and Security Administrator pass over
  unified RBAC, so keep them to the break-glass accounts and the identity team.
- **Turning unified RBAC on** for a workload or a Sentinel workspace, and removing the roles
  Microsoft imports when it does: by hand, in the portal.

## One deployment per tenant

Unified RBAC is tenant-wide: there is one set of roles for the whole tenant, and role names are
unique in it. Apply the stack in one Terraform workspace per tenant, always the same one, and never
in a second workspace against the same tenant: the two states would each think they own the same
roles. So `urbac.yml` does not ask for a workspace on each run: it takes the `URBAC_WORKSPACE`
variable, and `prd` when that is unset.

## Licences

Unified RBAC comes with Microsoft Defender XDR, so the tenant needs licences for the Defender
workloads it covers (Microsoft 365 E5 or E5 Security, or the products on their own), and Microsoft
Sentinel in the Defender portal for the workspaces. PIM for Groups and access packages need
Microsoft Entra ID P2 or Microsoft Entra ID Governance.

## Running it

The checks, from this folder (the repository's justfile runs the same as `just urbac-lint` and
`just urbac-test`):

```sh
just lint       # ruff, then the twelve rules and the catalogue
just test       # the tool's tests
just matrix     # write docs/role-matrix.md and this README's role table after changing the model
just resolve    # every role worked out, as JSON
```

`terraform test` in this folder runs the plan tests, as `just test` at the root does for every stack.

The stack is applied from GitHub by `urbac.yml`, by hand, as the identity `prerequisites/` makes. It
runs `just lint` first and plans or applies only `urbac`. A person's Azure CLI sign-in cannot be
given the Defender role management permission, so `just plan urbac` on your own machine plans only
while `roles` is empty.

![Libre DevOps - Defender Unified RBAC Sign-in Diagram](docs/diagrams/export/urbac-Sign-in-and-permissions.svg)

`urbac.yml` runs in one of two ways:

| | By default | On your own runners |
| --- | --- | --- |
| Runner | GitHub-hosted, `ubuntu-latest` | The repository variable `URBAC_RUNS_ON`, as JSON: a label, or a list such as `["self-hosted", "linux"]` |
| Sign-in | OIDC: the federated credential `prerequisites/` makes lets a job in the `urbac` environment sign in as the identity | The same, or with `URBAC_SIGN_IN` set to `managed-identity`, the managed identity attached to the runner, which needs no federated credential |
| Identity | The one `prerequisites/` makes | That one, or the runner's own, given to `prerequisites/` as `existing_identity_principal_id` so it is granted the same permissions |

Either way `URBAC_CLIENT_ID` names the identity, the job runs in the `urbac` GitHub environment, and
no secret is stored. A runner of your own needs what the
[terraform-azure action](https://github.com/libre-devops/terraform-azure) needs (PowerShell 7 and the
Azure CLI among them), and a runner that can already reach the state account still has its address
added to the account's firewall for the run, as a GitHub-hosted one does. The workflow runs only
when someone with write access starts it, never for a pull request, so a fork cannot reach your
runner through it. Neither way has run against a real tenant yet.

`just diff` and `just discover` read the tenant through Microsoft Graph and change nothing. They
need a Graph token that carries `RoleManagement.Read.Defender` (or ReadWrite): put it in
`URBAC_GRAPH_TOKEN`, or sign the Azure CLI in as an identity that holds it. `diff` exits 0 when the
tenant matches the model, 1 when it differs, and 2 when it could not compare (no token, Graph
refused, or what it would compare is not confirmed yet).

## Inputs

| Variable | Default | What it does |
| --- | --- | --- |
| `roles` | `[]` | The roles to deploy, by name. Empty deploys nothing. |
| `create_groups` | `false` | Create an empty `SG-<role>` security group for each role in `roles` without one in `group_object_ids`, owned by the identity that applies the stack and by `group_owner_object_ids`. Needs `grant_group_creation` in `prerequisites/`. |
| `group_object_ids` | `{}` | Existing security groups, by role name: each named `SG-` and the role's name, and given to that role alone. A group given here always wins over `create_groups`. |
| `group_owner_object_ids` | `[]` | People or service principals to own each group the stack creates. |
| `sentinel_workspace_names` | `null` | The Sentinel workspaces, by name, that replace every `sentinel_` set in the model. `null` keeps the model's. |
| `check_principals` | `true` | Look each group up before assigning it, so a wrong id fails the plan by name, and the module can see that privileged roles go only to groups. |
| `role_model_file` | `null` | Another role model. `null` is `role-model.yaml` here. |
| `permission_catalogue_file` | `null` | Another catalogue. `null` is `permission-catalogue.yaml` here. |

In `urbac.yml` they come from the repository or environment variables `URBAC_ROLES` (a JSON list),
`URBAC_CREATE_GROUPS`, `URBAC_GROUP_OBJECT_IDS` and `URBAC_GROUP_OWNER_OBJECT_IDS` (JSON) and
`URBAC_SENTINEL_WORKSPACE_NAMES` (a JSON list). The workflow's own variables are these:

| Variable | Unset | What it does |
| --- | --- | --- |
| `URBAC_CLIENT_ID` | the run fails to sign in | The client id of the identity the workflow signs in as. |
| `URBAC_WORKSPACE` | `prd` | The Terraform workspace the state is kept in. Set it once for a tenant and leave it. |
| `URBAC_RUNS_ON` | `"ubuntu-latest"` | The runner, as JSON. A variable on the repository or the organisation, never on the `urbac` environment: the runner is chosen before the environment's variables are read. |
| `URBAC_SIGN_IN` | OIDC | `managed-identity` signs in as the managed identity attached to the runner. |

## Outputs

| Output | What it is |
| --- | --- |
| `role_definition_ids` | Graph's id for each role definition, by role name. |
| `role_assignment_ids` | Graph's id for each assignment, by role name. |
| `group_object_ids` | The group each assigned role went to, by role name. |
| `roles_without_group` | The roles defined but not assigned, for want of a group. |
| `permission_keys` | Each deployed role's permission keys after inheritance. |

Its state is kept beside the other stacks', under `azure-soc-accelerator-stacks-urbac.tfstate`.

## Taking it away

`urbac.yml` with `destroy`, or `just destroy urbac`, removes the assignments, the role definitions
and any groups the stack created. People lose what those roles gave them as soon as the roles go,
in every workload already turned over to unified RBAC, so the workflow destroys nothing until
`urbac` is typed in its confirm box.

## Diagrams

The pages are draw.io's, in [docs/diagrams/urbac.drawio](docs/diagrams/urbac.drawio). Edit the file
in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG with the
diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/urbac-Overview.svg) | What the stack reads, the two things you ask for, and what it makes: custom role definitions and their assignments in Defender XDR, each to one security group in Microsoft Entra ID, over the workloads and Sentinel workspaces the role names. |
| [Sign-in and permissions](docs/diagrams/export/urbac-Sign-in-and-permissions.svg) | How `urbac.yml` signs in as the stack's identity with no secret, from a GitHub-hosted runner or your own, what refuses any other job, and each permission the identity holds and what it is for. |
| [Model to tenant](docs/diagrams/export/urbac-Model-to-tenant.svg) | The nine steps of the first run in a tenant, in order: which read the tenant, which change it, and which are done by hand outside the tool. |
