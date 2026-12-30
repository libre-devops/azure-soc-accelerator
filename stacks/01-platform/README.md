# 01-platform

The platform is applied first in each environment, and every other stack builds on it. It creates
the Microsoft Sentinel workspace and its custom table, the ingestion path the Logic Apps use to
write to that table, and the ledger, a storage table with one row per incident behind its own
firewall. All logs and metrics go to the Sentinel workspace. The other stacks look up its resources
by name, in their own `upstream.tf`, and do not read its state.

What the platform creates in its resource group, and what the later stacks use from it:

![Libre DevOps - SOC Platform Diagram](docs/diagrams/export/01-platform-Overview.svg)

## What it deploys

| What | Module | Notes |
| --- | --- | --- |
| Resource group `rg-<short>-<loc>-<env>-001` | `libre-devops/rg/azurerm` | Contains everything below. `02-content` adds its workbooks to it, and `03-observability` adds its dashboard, alerts and action groups. |
| Microsoft Sentinel workspace `log-<short>-<loc>-<env>-001` | `libre-devops/log-analytics-workspace/azurerm` | 90 days of retention (`workspace_retention_days`), no daily cap unless `workspace_daily_quota_gb` is set, and local authentication disabled. It has the custom table `SocIncidents_CL`, whose 19 columns are defined in one place, `locals.tf`. |
| Microsoft Sentinel | `libre-devops/sentinel/azurerm` | Onboards the workspace to Microsoft Sentinel. |
| SentinelHealth | `libre-devops/diagnostic-settings/azurerm` | `diag-sentinel-health`, which sends Sentinel's own log of each automation rule run and each playbook it triggers. |
| Data collection endpoint and rule | `libre-devops/data-collection/azurerm` | `dce-<short>-<loc>-<env>-001` and `dcr-<short>-<loc>-<env>-001`. The rule sends the stream `Custom-SocIncidents_CL` to the table. |
| The ledger | `libre-devops/storage-account/azurerm` | `sa<short><loc><env>001` and its table, `ledger` (`ledger_table_name`). Shared key access is disabled, and the account is behind its firewall. |
| Diagnostics | `libre-devops/diagnostic-settings/azurerm` | All sent to the workspace: metrics from the ledger's account; `StorageRead`, `StorageWrite`, `StorageDelete` and metrics from its table service; every log and metric from the workspace and the rule. |

## Ledger access

The ledger's storage account denies all network access by default (default action `Deny`, bypass
`None`). Each Logic App listed in `ledger_logic_apps` is allowed through a resource instance rule
scoped to its full resource id, with no wildcards, and authenticates with its own managed identity.
By default the list is the dispatcher, skipped, sync and the seven responders (ten rules). The
sweep, watch, intake and the ticket Logic Apps are not listed, because they do not call the ledger.

People can reach the ledger only from an address in `ledger_allowed_address_prefixes`, and the
Terraform runner only when `allow_runner_ip` is set. Both are off by default. Shared key access is
disabled, so a caller that passes the firewall must still sign in with Microsoft Entra ID and needs
a data role on the table. The SOAR stack grants each listed Logic App Storage Table Data Contributor
on that table only.

A SOAR stack checks the firewall rules at plan time and fails if one of its ledger Logic Apps is
missing. When you add a responder, add it to `ledger_logic_apps` and apply this stack before the
SOAR stack.

The account keeps its public endpoint by default (`ledger_public_network_access_enabled = true`).
The firewall's rules apply to that endpoint, and a Consumption Logic App has no other way to reach
the ledger. Set it to `false` only where the SOAR reaches the ledger through a private endpoint, as
[the enterprise tier](../../docs/enterprise-tier.md#data) does. With the endpoint off:

- the firewall's rules allow nobody, so `allow_runner_ip` and `ledger_allowed_address_prefixes` are
  rejected alongside it, and the ledger can be read only from inside the network;
- a Consumption SOAR stack fails at plan time;
- the resource instance rules are still created, so turning the endpoint back on restores the
  access described above.

![Libre DevOps - SOC Platform Ledger Firewall Diagram](docs/diagrams/export/01-platform-Ledger-firewall.svg)

## Ingestion

The dispatcher, the responders, skipped, sync and the sweep write rows. Watch, intake and the ticket
Logic Apps do not. A writer gets a Microsoft Entra ID token for its own identity and posts the rows
to the logs ingestion URI (the `logs_ingestion_uri` output), which identifies the data collection
endpoint, the rule and its stream. No key is involved. The caller needs Monitoring Metrics Publisher
on the rule, which the SOAR stack grants. The rule writes the stream to the table unchanged. The
rule's own errors (`DCRLogErrors`) and metrics go to the workspace.

![Libre DevOps - SOC Platform Ingestion Diagram](docs/diagrams/export/01-platform-Ingestion.svg)

## Diagrams

The diagrams are draw.io pages in
[docs/diagrams/01-platform.drawio](docs/diagrams/01-platform.drawio). Edit the file in draw.io, then
run `just diagrams` to export each page to `docs/diagrams/export` as an SVG with the diagram
embedded. GitHub renders the SVG, and draw.io can still open it.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/01-platform-Overview.svg) | The resources the platform creates in its resource group, and what `02-content`, `03-observability` and the SOAR stack use from it. |
| [Ledger firewall](docs/diagrams/export/01-platform-Ledger-firewall.svg) | Access to the ledger: the Logic Apps listed in `ledger_logic_apps`, the address rules that are off by default, and what is denied. |
| [Ingestion](docs/diagrams/export/01-platform-Ingestion.svg) | How a row reaches `SocIncidents_CL`: the token, the data collection endpoint and rule, the role a writer needs, and where the rule's own errors and metrics go. |
