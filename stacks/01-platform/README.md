# 01-platform

The platform every other stack builds on, applied first in each environment: the Microsoft Sentinel
workspace and its custom table, the ingestion path the Logic Apps write that table through, and the
ledger, one row per incident, behind a firewall of its own. Every log and metric goes to the one
Sentinel workspace. The other stacks find what it made by name, in their own `upstream.tf`, and read
nothing from its state.

What the platform builds in its resource group, and what the stacks after it take from it:

![Libre DevOps - SOC Platform Diagram](docs/diagrams/export/01-platform-Overview.svg)

## What it deploys

| What | Module | Notes |
| --- | --- | --- |
| Resource group `rg-<short>-<loc>-<env>-001` | `libre-devops/rg/azurerm` | Everything below. `02-content` adds its workbooks to it, and `03-observability` its dashboard, alerts and action group. |
| Microsoft Sentinel workspace `log-<short>-<loc>-<env>-001` | `libre-devops/log-analytics-workspace/azurerm` | 90 days (`workspace_retention_days`), no daily cap unless `workspace_daily_quota_gb` sets one, local authentication off. It holds the custom table `SocIncidents_CL`, whose 19 columns are listed once, in `locals.tf`. |
| Microsoft Sentinel | `libre-devops/sentinel/azurerm` | The onboarding on the workspace. |
| SentinelHealth | `libre-devops/diagnostic-settings/azurerm` | `diag-sentinel-health`: Sentinel's own record of each automation rule run and each playbook it triggers. |
| Data collection endpoint and rule | `libre-devops/data-collection/azurerm` | `dce-<short>-<loc>-<env>-001` and `dcr-<short>-<loc>-<env>-001`: the stream `Custom-SocIncidents_CL` into the table. |
| The ledger | `libre-devops/storage-account/azurerm` | `sa<short><loc><env>001` and its table, `ledger` (`ledger_table_name`): shared keys off, behind its firewall. |
| Diagnostics | `libre-devops/diagnostic-settings/azurerm` | The ledger's account (metrics), its table service (`StorageRead`, `StorageWrite`, `StorageDelete` and metrics), the workspace and the rule (every log and metric), all to the workspace. |

## Who may reach the ledger

The ledger's storage account turns every network away (default action `Deny`, bypass `None`) and
lets in each Logic App named in `ledger_logic_apps`, by its own managed identity, through a
resource instance rule that names its full resource id, never a wildcard. The default names the
dispatcher, skipped, sync and the seven responders: ten rules. The sweep and the ticket Logic Apps
are not named, because they never call the ledger. People get in only from an address in
`ledger_allowed_address_prefixes`, and the Terraform runner only with `allow_runner_ip`; both are off
by default. Shared keys are off, so whoever passes the firewall still signs in with Microsoft Entra
ID and needs a data role on the table. The SOAR stack gives each named Logic App Storage Table Data
Contributor on the one table.

A SOAR stack reads the firewall's rules when it plans, and stops while one of its ledger Logic Apps
is missing from them, so a new responder is added to `ledger_logic_apps`, and this stack applied,
first.

Who gets through the ledger's firewall, and what is refused:

![Libre DevOps - SOC Platform Ledger Firewall Diagram](docs/diagrams/export/01-platform-Ledger-firewall.svg)

## How a row reaches SocIncidents_CL

Every Logic App but the ticket ones writes rows. It takes a Microsoft Entra ID token for its own
identity and posts the rows to the logs ingestion URI (the `logs_ingestion_uri` output), which names
the data collection endpoint, the rule and its stream. There is no key: the caller needs Monitoring
Metrics Publisher on the rule, which the SOAR stack gives each of them. The rule maps the stream onto
the table as it is. Its own errors (`DCRLogErrors`) and metrics go to the workspace.

A row's way from a Logic App to the table, and where the rule's own errors go:

![Libre DevOps - SOC Platform Ingestion Diagram](docs/diagrams/export/01-platform-Ingestion.svg)

## Diagrams

The pages are draw.io's, in [docs/diagrams/01-platform.drawio](docs/diagrams/01-platform.drawio).
Edit the file in draw.io, then `just diagrams` exports each page to `docs/diagrams/export` as an SVG
with the diagram embedded, which GitHub shows and draw.io still opens.

| Page | What it shows |
| --- | --- |
| [Overview](docs/diagrams/export/01-platform-Overview.svg) | What the platform builds in its resource group, and what `02-content`, `03-observability` and the SOAR stack take from it. |
| [Ledger firewall](docs/diagrams/export/01-platform-Ledger-firewall.svg) | Who may reach the ledger: the Logic Apps named in `ledger_logic_apps`, the addresses that are off by default, and what is refused. |
| [Ingestion](docs/diagrams/export/01-platform-Ingestion.svg) | How a row reaches `SocIncidents_CL`: the token, the data collection endpoint and rule, the role a writer needs, and where the rule's own errors and metrics go. |
