# urbac

Microsoft Defender XDR unified role-based access control (unified RBAC) as code. The SOC's roles are
defined once, in `role-model.yaml`, which records what each role may do, what it inherits, and which
data sources it covers. This stack deploys them as unified RBAC custom roles and assigns each one to
a single Microsoft Entra ID security group, scoped to the role's own data sources and no others.
People get access by joining a group. Nobody is added to a role directly.

The stack is independent. It has no dependency on the other stacks and they have none on it, so
`all` does not include it. Plan, apply and destroy it by name. From GitHub, only `urbac.yml` runs
it.

The stack has not yet been applied to a real tenant. Everything below has been planned against
mocked providers and tested offline. Its [prerequisites](prerequisites/README.md) have been applied
to a tenant and destroyed again. The first real run is the procedure in
[First run in a tenant](#first-run-in-a-tenant).

![Libre DevOps - Defender Unified RBAC Diagram](docs/diagrams/export/urbac-Overview.svg)

## Opt-in deployment

Nothing is deployed unless you opt in, and creating groups is a second opt-in:

- `roles` is empty by default, and an empty `roles` produces an empty plan. A role is deployed only
  when it is listed there.
- `create_groups` is off by default. When it is off, a role is assigned only to a group you supply
  in `group_object_ids`. A role with no group gets its role definition and no assignment, so nobody
  has it (the `roles_without_group` output lists these roles). When it is on, each listed role
  without a group gets an empty security group, `SG-<role>`.

A group you supply must be dedicated to its role. It must be a security group named `SG-` followed
by the role's name, such as `SG-XDR-SOC-Reader`, and must not be given to any other role. Otherwise
the plan fails. Twenty role names against twenty object ids is an easy list to get wrong, and an id
against the wrong role would give that role to another role's members. The name check catches this
before anything is assigned.

A listed role is also rejected, before anything is planned, while anything it needs is unconfirmed
in `permission-catalogue.yaml` (a permission, a data source, a Sentinel workspace, or a placeholder
in the model). The error gives the role, the keys and what to do:

```text
These roles use permissions the catalogue has not confirmed, so they are refused: XDR-SOC-Reader
(security_data_basics:read, automation_rules:read, playbooks:read). Confirm each key's action
strings in a tenant and record them in permission-catalogue.yaml ...
```

Today no entry in the catalogue is confirmed, so every role is rejected. See
[Permission catalogue](#permission-catalogue).

## Folder contents

| Path | What it is |
| --- | --- |
| `role-model.yaml` | The roles: what each is used for, its permission keys, what it inherits, its data sources and its access tier. This file is the source of truth. |
| `permission-catalogue.yaml` | The Microsoft Graph strings behind each permission key, and the identifiers behind each data source and Sentinel workspace, each marked confirmed or not. |
| `docs/role-matrix.md` | The model as tables: each role's permissions and what it is used for, then roles as rows and permissions as columns. `just matrix` generates it, so do not edit it manually. A test fails when it is out of date. |
| `docs/diagrams/` | The stack's [diagrams](#diagrams), as a draw.io file and each page exported as an SVG. |
| `*.tf` | The stack. It reads the two YAML files and calls the [xdr-urbac-role-assignment module](https://registry.terraform.io/modules/libre-devops/xdr-urbac-role-assignment/msgraph/latest), and the [group module](https://registry.terraform.io/modules/libre-devops/group/azuread/latest) when it creates groups. |
| `tests/` | `terraform test` with both providers mocked. The catalogues and models in `tests/fixtures/` are invented. Their action strings (`microsoft.xdr/test/...`) and identifiers are placeholders that were not read from a tenant. |
| `tool/` | `urbac-model`, the Python tool that checks the model, writes the matrix, and reads a tenant to compare or to discover. |
| `justfile` | The tool's recipes. Run `just` here to list them. |
| `prerequisites/` | The managed identity the stack runs as. An administrator applies it once per tenant. See [its README](prerequisites/README.md). |

## Role model

The model has twenty roles, named `XDR-<function>-<level>`. Roles follow what people do (triage,
investigate, engineer, administer) rather than which product they work on, so an analyst has one
role across every workload instead of five product roles. The exception is administering a product's
own settings, which has one `XDR-Workload-Admin-<workload>` role per workload, scoped to that
workload only.

The table below lists each role, its permissions and what it is used for. `just matrix` generates it
from `role-model.yaml` and a test fails when the two differ, so do not edit it manually:

<!-- role-table:start (written by `just matrix` from role-model.yaml; do not edit by hand) -->
| Role | Permissions | Used for |
| --- | --- | --- |
| `XDR-SOC-Reader` | `security_data_basics:read`, `automation_rules:read`, `playbooks:read` | Stakeholders and people shadowing the SOC who need read-only access to incidents, alerts and hunting. |
| `XDR-SOC-Analyst-T1` | `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read` | First-line analysts on shift, for triage: classifying, assigning and closing incidents, and initial containment. |
| `XDR-SOC-Analyst-T2` | `basic_live_response:manage`, `file_collection:manage`, `email_quarantine:manage`, `email_advanced_actions:manage`, `email_content_alert_linked:read`, `execute_hard_actions:manage`<br>Inherited from `XDR-SOC-Analyst-T1`: `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read` | Second-line analysts investigating an incident, who need live response, file collection, email actions and hard containment. |
| `XDR-SOC-Analyst-T3` | `advanced_live_response:manage`, `approve_soft_actions:manage`, `analytics_jobs_schedule:read`<br>Inherited from `XDR-SOC-Analyst-T2`: `security_data_basics:read`, `alerts:manage`, `response:manage`, `email_metadata:read`, `execute_query_actions:manage`, `execute_soft_actions:manage`, `automation_rules:read`, `playbooks:read`, `basic_live_response:manage`, `file_collection:manage`, `email_quarantine:manage`, `email_advanced_actions:manage`, `email_content_alert_linked:read`, `execute_hard_actions:manage` | Incident leads and threat hunters, who run scripts on devices through advanced live response and approve soft actions. |
| `XDR-SOC-Lead` | `security_data_basics:read`, `approve_hard_actions:manage`, `automation_rules:read`, `playbooks:read` | SOC and shift leads who approve the soft and hard actions analysts request. Approval stays separate from execution. |
| `XDR-Detection-Engineer` | `security_data_basics:read`, `email_metadata:read`, `detection_tuning:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read` | Detection engineers who write and tune custom detections, alert tuning rules, indicators of compromise and Sentinel analytics rules. |
| `XDR-Automation-Engineer` | `security_data_basics:read`, `automation_rules:manage`, `playbooks:manage`, `integrations:manage`, `execute_query_actions:manage`, `execute_soft_actions:manage` | Engineers who build, run and test automation rules, playbooks and integrations. |
| `XDR-Platform-Engineer` | `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `data:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read`, `playbooks:read`, `integrations:read` | Platform engineers who manage the Sentinel data lake (tables, retention, tiering and jobs), with read-only access to settings. |
| `XDR-Platform-Admin` | `core_security_settings:manage`, `system_settings:manage`<br>Inherited from `XDR-Platform-Engineer`: `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `data:manage`, `analytics_jobs_schedule:manage`, `automation_rules:read`, `playbooks:read`, `integrations:read` | Platform owners who change core and system settings across Defender XDR. The role cannot grant access. |
| `XDR-Workload-Admin-Endpoint` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Endpoint. Covers that product's settings only. |
| `XDR-Workload-Admin-Identity` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Identity. Covers that product's settings only. |
| `XDR-Workload-Admin-Email` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Office 365. Covers that product's settings only. |
| `XDR-Workload-Admin-CloudApps` | `security_data_basics:read`, `core_security_settings:manage`, `system_settings:read` | The team that administers Defender for Cloud Apps. Covers that product's settings only. |
| `XDR-Posture-Reader` | `vulnerability_management:read`, `exposure_management:read` | Infrastructure and service owners who need to see the vulnerabilities and exposure of what they run. |
| `XDR-Posture-Remediator` | `remediation_handling:manage`<br>Inherited from `XDR-Posture-Reader`: `vulnerability_management:read`, `exposure_management:read` | Service owners' teams who raise and track remediation work for those vulnerabilities. |
| `XDR-Posture-Manager` | `exception_handling:manage`, `application_handling:manage`, `security_baseline_assessment:manage`, `exposure_management:manage`<br>Inherited from `XDR-Posture-Remediator`: `vulnerability_management:read`, `exposure_management:read`, `remediation_handling:manage` | Vulnerability management leads who handle exceptions, application blocking, security baselines and exposure management. |
| `XDR-AppSec-Scanner` | `run_scan:manage`, `upload_results:manage`, `scan_results:read`, `scan_results:manage` | Application security engineers who run AI code scans and manage the results. |
| `XDR-Email-Content-Investigator` | `security_data_basics:read`, `email_metadata:read`, `email_content:read`, `email_content_quarantine:read` | A named investigator who reads email content and attachments for one authorised investigation. It is the only role with full access to email content. |
| `XDR-Access-Admin` | `authorization:read`, `authorization:manage` | The access or identity team that manages unified RBAC roles and device groups. The role has no other permissions. |
| `XDR-Auditor` | `security_data_basics:read`, `authorization:read`, `core_security_settings:read`, `system_settings:read`, `vulnerability_management:read`, `exposure_management:read`, `automation_rules:read`, `playbooks:read`, `integrations:read`, `analytics_jobs_schedule:read`, `scan_results:read` | Internal and external auditors, for the duration of an audit. Read-only across data, settings, roles and automation. |
<!-- role-table:end -->

The model has no break-glass role and no role with every permission. Global Administrator and
Security Administrator bypass unified RBAC, so break glass is those Microsoft Entra ID accounts,
which are kept outside this model (see [Out of scope](#out-of-scope)). Within the model,
`XDR-Access-Admin` manages access and nothing else, and no other role can grant access to anyone.

[docs/role-matrix.md](docs/role-matrix.md) has the same table, followed by each role's tier and data
sources, and a matrix of every role against every permission.

A role's `used_for` states who has the role and why. It is for readers of the model and appears in
the table above. It is not sent to the tenant. A role's `description` is the text on its role
definition in the tenant.

A role lists permission keys such as `alerts:manage`. `permission_catalogue`, at the top of the
model, groups the keys in the same way as the Defender portal. A key describes the permission, and
the catalogue records which Graph strings it maps to.

A role can inherit one other role, and then has that role's permissions as well as its own. For
example, `XDR-SOC-Analyst-T3` inherits T2, which inherits T1. Unified RBAC itself has no
inheritance, so the stack writes each role out in full, with every key listed once. A chain can be
up to four roles deep. A deeper chain, a cycle, or a parent that is not in the model fails the plan.

A role refers to a data source set, such as `soc`. A set lists workloads, Sentinel workspaces or
other sets, nested up to four levels deep. Every data source is listed explicitly. No assignment
covers "every data source", now or in future, so a new workspace or workload cannot give anyone
access by accident. A set whose name starts with `sentinel_` lists Sentinel workspaces by name. The
`sentinel_workspace_names` variable replaces every such set, so the model can be used in another
tenant without editing it. By default the set contains `log-ldo-uks-prd-001`, the production
workspace under this repository's naming convention.

Each role has an access tier, which defines how membership of its group should be controlled. The
stack records the tier and does not enforce it. Group membership is governed in Microsoft Entra ID,
outside this stack, with PIM for Groups for the eligible tiers and access packages for standing and
time-bound access.

| Tier | Membership | To activate | For at most | Approval | Review |
| --- | --- | --- | --- | --- | --- |
| A | Standing, or a time-bound access package | Nothing | The package's expiry, where set | The manager, on request | Quarterly |
| B | Eligible | Self-activated, with a reason | 9 hours (one shift) | None | Quarterly |
| C | Eligible | A reason and a ticket reference | 8 hours | None | Quarterly |
| D | Eligible | A reason and a ticket reference | 4 hours | One approver from the owning team | Monthly |
| E | Eligible | A reason and a ticket reference | 2 hours | A named approver outside the requester's team | Monthly, and an alert on every activation |

For tiers D and E, nobody approves their own activation. A SOC that runs T1 as standing access for
round-the-clock shifts can set `XDR-SOC-Analyst-T1` to tier A, and should record the reason.

## Permission catalogue

Microsoft has not published a complete list of the Graph strings (the `allowedResourceActions` in
the `microsoft.xdr` namespace) behind each permission in the Defender portal. The identifiers a role
assignment uses for each workload and each Sentinel workspace also have to be read from a tenant.
For both reasons, `permission-catalogue.yaml` starts with no confirmed entries:

- each permission key has an empty `actions` list and `confirmed: false`;
- a few keys have a `hint`, a string seen in Microsoft's own examples. A hint is a starting point
  for discovery and is never deployed. Two hints are held under the name Microsoft Graph stores
  them by (`.../configuration/security/core/read` and `.../core/manage`), which differs from the
  examples. The module's README lists what the beta API refuses, renames and drops
  ([What the beta API does](https://github.com/libre-devops/terraform-msgraph-xdr-urbac-role-assignment#what-the-beta-api-does));
- each data source (`endpoint`, `identity`, `office365`, `cloud_apps`) has a hint (`Mde`, `Mdi`,
  `Mdo`, `Mda`), and each Sentinel workspace has an empty `app_scope_id`.

An entry is used only once it has `confirmed: true`, its value and the date it was read
(`confirmed_on`). `just discover --write` sets all three, only for the entries it read. The stack
uses confirmed entries only, so a role can be deployed only after everything it needs has been read
from a tenant.

## First run in a tenant

Do this in a lab or non-production tenant first. Follow the steps in order. Their numbers match the
diagram.

![Libre DevOps - Defender Unified RBAC Model to Tenant Diagram](docs/diagrams/export/urbac-Model-to-tenant.svg)

1. Fit the model to the estate. List your Sentinel workspaces in the `sentinel_` sets, or pass them
   as `sentinel_workspace_names`, and fill in the `appsec` placeholder once the data source for code
   scanning is known (until then `XDR-AppSec-Scanner` is rejected). `just lint` checks the result.
2. Create the identity. An administrator applies [prerequisites/](prerequisites/README.md), which
   creates the managed identity the stack runs as and grants its Graph permissions, then sets
   `URBAC_CLIENT_ID` for `urbac.yml`.
3. Discover the catalogue. In the Defender portal (Permissions, Microsoft Defender XDR, Roles),
   create temporary roles, each assigned to an empty test group:
   - one custom role per permission, with only that permission ticked, named `urbac-discover <key>`,
     such as `urbac-discover alerts:manage`;
   - one assignment per data source, scoped to only that workload or Sentinel workspace, named
     `urbac-discover <name>`, such as `urbac-discover endpoint` or
     `urbac-discover log-ldo-uks-prd-001`.

   Then run `just discover`. It reads the roles back and shows what each one contains, with a
   warning for anything that looks wrong (a permission that came out as several strings, or one
   string proposed for two keys). When the output is correct, `just discover --write` records it in
   the catalogue, marked as confirmed today. Review the change to `permission-catalogue.yaml` like
   any other change, then delete the temporary roles in the portal. The tool does not create or
   delete anything there.
4. Lint. `just lint` checks the model and the catalogue against the twelve rules below and against
   each other, and reports what is still unconfirmed.
5. Deploy the roles, with no members. List the roles in `roles`, and either supply existing, empty
   groups in `group_object_ids` or turn on `create_groups`. Plan, review the plan, then apply.
6. Review the matrix. [docs/role-matrix.md](docs/role-matrix.md) is the model as a table, and the
   tests keep it current. `just matrix --xlsx role-matrix.xlsx` also writes a workbook to circulate.
   `just diff --roles <names>` compares what the tenant now has with the model.
7. Add members. Map the people who have access today to the new groups, using their current role
   assignments as the input. Anyone who does not map is reviewed, not carried over. Set up PIM for
   Groups and access packages for the tiers.
8. Turn unified RBAC on. Do it manually in the Defender portal, under change control, one workload
   at a time, with Sentinel workspaces last. Until a workload is turned on, its own permissions
   model still controls access there and the new roles have no effect. Once it is turned on, the new
   roles control access, which is why members are added first. Turning a workload on cannot be done
   through the API, and neither can removing the roles Microsoft imports when it is turned on.
9. Retire the old access after a settling period. That means the product roles and the Azure role
   assignments people had for Sentinel.

## The twelve rules

`just lint` fails if any of these rules fails. CI runs it on every pull request and on main.

1. Every permission key a role uses is listed in `permission_catalogue`.
2. Every role name is `XDR-` followed by words of letters and digits joined by hyphens, and each
   role has exactly one group, named `SG-` followed by the role's name.
3. Every role has a description, its data sources and an access tier from A to E.
4. Nothing in the model asks for every data source, or future data sources, and Sentinel workspaces
   are given by name, not as an id or a wildcard.
5. A role that manages access (`authorization:manage`) manages nothing else.
6. No role may both carry out hard actions and approve them.
7. Only `XDR-Email-Content-Investigator`, which is tier E, can read email content and attachments
   (`email_content:read`, `email_content_quarantine:read`).
8. Advanced live response, which runs scripts on devices, is allowed only in tier D or E roles.
9. Only `XDR-Platform-Engineer` and `XDR-Platform-Admin` may manage data (`data:manage`).
10. A workload admin role covers exactly one data source, and it is not a Sentinel workspace.
11. A role that covers Sentinel has both `alerts:manage` and `response:manage`, or neither, so that
    it matches Microsoft's mapping of the Sentinel Responder role exactly.
12. After inheritance is resolved, no role lists a permission twice.

The tool also checks the model's structure (versions, unknown fields, duplicate keys, a `used_for`
on every role) and that inheritance and data source sets resolve. It checks that the catalogue
matches the model key for key, with a value and a date on each confirmed entry.

## Out of scope

Unified RBAC does not cover everything Sentinel needs. These remain Azure role assignments, made
wherever the rest of the estate's Azure roles are made, and are not drift:

| Who | Azure role | Scope | Why |
| --- | --- | --- | --- |
| SOC T1 to T3 groups | Microsoft Sentinel Playbook Operator, or a custom equivalent | The playbooks' resource group | Running a Logic App playbook manually is not in unified RBAC |
| Detection and platform engineer groups | Workbook Contributor, or a custom equivalent | The Sentinel resource group | Editing workbooks is not in unified RBAC |
| The Azure Security Insights service principal | Microsoft Sentinel Automation Contributor | The playbooks' resource group | Allows automation rules to run playbooks. Not for people |
| Logic App and automation managed identities | A custom least-privilege role (read and update Sentinel incidents) | The Sentinel workspace | Unified RBAC cannot grant Sentinel permissions to a service principal |
| The identity that deploys the infrastructure | Custom contributor and role assignment roles | The Sentinel subscription or resource groups | Deploys Sentinel itself |
| This stack's identity | The Graph application permission `RoleManagement.ReadWrite.Defender` | The tenant | Deploys this model. No other identity should have it |

When a Sentinel workspace is moved to unified RBAC, Microsoft grants its own unified RBAC
application User Access Administrator on the workspace and copies unified RBAC assignments into
Azure role assignments there. Microsoft manages those assignments. Exclude them from drift checks
and from any alert on new role assignments, and do not edit them in Azure.

Also outside this stack:

| What | Where it is handled |
| --- | --- |
| Group membership | PIM for Groups and access packages, which enforce the access tiers, are set up in Microsoft Entra ID. The stack creates empty groups when asked, and never adds or removes a member. |
| Microsoft Entra ID directory roles | Global Administrator and Security Administrator bypass unified RBAC, so restrict them to the break-glass accounts and the identity team. |
| Turning unified RBAC on for a workload or a Sentinel workspace, and removing the roles Microsoft imports when it is turned on | Done manually, in the portal. |

## One deployment per tenant

Unified RBAC is tenant-wide. There is one set of roles for the whole tenant, and role names are
unique within it. Apply the stack in one Terraform workspace per tenant, and always use the same
one. Do not apply it in a second workspace against the same tenant, because each state would then
treat the same roles as its own. For this reason `urbac.yml` does not ask for a workspace on each
run. It uses the `URBAC_WORKSPACE` variable, or `prd` when that is unset.

## Licensing

Unified RBAC is part of Microsoft Defender XDR, so the tenant needs licences for the Defender
workloads it covers (Microsoft 365 E5 or E5 Security, or the products on their own), and Microsoft
Sentinel in the Defender portal for the workspaces. PIM for Groups and access packages need
Microsoft Entra ID P2 or Microsoft Entra ID Governance.

## Usage

Run the checks from this folder. The repository's justfile runs the same checks as `just urbac-lint`
and `just urbac-test`.

```sh
just lint       # ruff, then the twelve rules and the catalogue
just test       # the tool's tests
just matrix     # write docs/role-matrix.md and this README's role table after changing the model
just resolve    # every role fully resolved, as JSON
```

`terraform test` in this folder runs the plan tests. `just test` at the repository root does the
same for every stack.

The stack is applied from GitHub by `urbac.yml`, which is started manually and runs as the identity
that `prerequisites/` creates. The workflow runs `just lint` first, then plans or applies only
`urbac`. A person's Azure CLI sign-in cannot be granted the Defender role management permission, so
`just plan urbac` on your own machine produces a plan only while `roles` is empty.

![Libre DevOps - Defender Unified RBAC Sign-in Diagram](docs/diagrams/export/urbac-Sign-in-and-permissions.svg)

`urbac.yml` runs in one of two ways:

| | By default | On your own runners |
| --- | --- | --- |
| Runner | GitHub-hosted, `ubuntu-latest` | Set by the repository variable `URBAC_RUNS_ON`, as JSON: a label, or a list such as `["self-hosted", "linux"]` |
| Sign-in | OIDC. The federated credential that `prerequisites/` creates allows a job in the `urbac` environment to sign in as the identity | The same, or the managed identity attached to the runner when `URBAC_SIGN_IN` is set to `managed-identity`, which needs no federated credential |
| Identity | The identity that `prerequisites/` creates | That identity, or the runner's own. Pass the runner's identity to `prerequisites/` as `existing_identity_principal_id` so that it is granted the same permissions |

In both cases `URBAC_CLIENT_ID` identifies the identity, the job runs in the `urbac` GitHub
environment, and no secret is stored. A runner of your own needs what the
[terraform-azure action](https://github.com/libre-devops/terraform-azure) needs, including
PowerShell 7 and the Azure CLI. Its address is still added to the state account's firewall for the
run, as a GitHub-hosted runner's is, even if it can already reach the account. The workflow runs
only when someone with write access starts it, not for pull requests, so a fork cannot reach your
runner through it. Neither option has been run against a real tenant yet.

`just diff` and `just discover` read the tenant through Microsoft Graph and are read-only. They need
a Graph token with `RoleManagement.Read.Defender` (or ReadWrite). Put the token in
`URBAC_GRAPH_TOKEN`, or sign the Azure CLI in as an identity that has the permission. `diff` exits 0
when the tenant matches the model, 1 when it differs, and 2 when it could not compare (no token,
Graph rejected the request, or the entries it would compare are not confirmed yet).

## Inputs

| Variable | Default | What it does |
| --- | --- | --- |
| `roles` | `[]` | The roles to deploy, by name. An empty list deploys nothing. |
| `create_groups` | `false` | Creates an empty `SG-<role>` security group for each role in `roles` without one in `group_object_ids`, owned by the identity that applies the stack and by `group_owner_object_ids`. Needs `grant_group_creation` in `prerequisites/`. |
| `group_object_ids` | `{}` | Existing security groups, by role name. Each must be named `SG-` followed by the role's name and be used for that role only. A group given here always takes precedence over `create_groups`. |
| `group_owner_object_ids` | `[]` | People or service principals to add as owners of each group the stack creates. |
| `sentinel_workspace_names` | `null` | The Sentinel workspaces, by name, that replace every `sentinel_` set in the model. `null` keeps the model's own. |
| `check_principals` | `true` | Looks up each group before assigning it, so that a wrong id fails the plan by name and the module can check that privileged roles go only to groups. |
| `role_model_file` | `null` | An alternative role model. `null` uses `role-model.yaml` in this folder. |
| `permission_catalogue_file` | `null` | An alternative catalogue. `null` uses `permission-catalogue.yaml` in this folder. |

In `urbac.yml` these inputs come from repository or environment variables: `URBAC_ROLES` (a JSON
list), `URBAC_CREATE_GROUPS`, `URBAC_GROUP_OBJECT_IDS` and `URBAC_GROUP_OWNER_OBJECT_IDS` (JSON),
and `URBAC_SENTINEL_WORKSPACE_NAMES` (a JSON list). The workflow also has its own variables:

| Variable | If unset | What it does |
| --- | --- | --- |
| `URBAC_CLIENT_ID` | the run fails to sign in | The client id of the identity the workflow signs in as. |
| `URBAC_WORKSPACE` | `prd` | The Terraform workspace that stores the state. Set it once for a tenant and do not change it. |
| `URBAC_RUNS_ON` | `"ubuntu-latest"` | The runner, as JSON. Set it as a variable on the repository or the organisation, not on the `urbac` environment, because the runner is chosen before the environment's variables are read. |
| `URBAC_SIGN_IN` | OIDC | `managed-identity` signs in as the managed identity attached to the runner. |

## Outputs

| Output | What it is |
| --- | --- |
| `role_definition_ids` | Graph's id for each role definition, by role name. |
| `role_assignment_ids` | Graph's id for each assignment, by role name. |
| `group_object_ids` | The group each assigned role was assigned to, by role name. |
| `roles_without_group` | The roles that are defined but not assigned, because they have no group. |
| `permission_keys` | Each deployed role's permission keys after inheritance. |

The stack's state is stored alongside the other stacks' state, under
`azure-soc-accelerator-stacks-urbac.tfstate`.

## Teardown

Running `urbac.yml` with `destroy`, or `just destroy urbac`, removes the assignments, the role
definitions and any groups the stack created. People lose the access those roles gave them as soon
as the roles are removed, in every workload already moved to unified RBAC. For that reason the
workflow does not destroy anything until `urbac` is typed in its confirm box.

## Diagrams

The diagrams are draw.io pages in [docs/diagrams/urbac.drawio](docs/diagrams/urbac.drawio). Edit the
file in draw.io, then run `just diagrams` to export each page to `docs/diagrams/export` as an SVG
with the diagram embedded. GitHub renders the SVG and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/urbac-Overview.svg) | What the stack reads, the two opt-ins, and what it creates: custom role definitions and their assignments in Defender XDR, each to one security group in Microsoft Entra ID, scoped to the role's workloads and Sentinel workspaces. |
| [Sign-in and permissions](docs/diagrams/export/urbac-Sign-in-and-permissions.svg) | How `urbac.yml` signs in as the stack's identity without a secret, from a GitHub-hosted runner or your own, what blocks any other job, and each permission the identity has and what it is for. |
| [Model to tenant](docs/diagrams/export/urbac-Model-to-tenant.svg) | The nine steps of the first run in a tenant, in order: which steps read the tenant, which change it, and which are done manually outside the tool. |
