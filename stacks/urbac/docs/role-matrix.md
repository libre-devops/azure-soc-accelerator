# Role matrix

Written from `role-model.yaml` by `just matrix`: do not edit it by hand. A change to the model
changes this table in the same pull request, so it can be reviewed as a table. `x` is a permission
the role is given itself, `i` one it inherits. The access tiers are described in the README.

## Roles

| Role | Tier | Inherits | Data sources | Covers | Description |
| --- | --- | --- | --- | --- | --- |
| `XDR-SOC-Reader` | A |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Read-only incidents, alerts and hunting across all security workloads and Sentinel. |
| `XDR-SOC-Analyst-T1` | B |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Triage. Classify, assign and close incidents; first containment. |
| `XDR-SOC-Analyst-T2` | C | XDR-SOC-Analyst-T1 | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Investigation and containment. |
| `XDR-SOC-Analyst-T3` | D | XDR-SOC-Analyst-T2 | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Incident lead and threat hunting. |
| `XDR-SOC-Lead` | B |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Approves soft and hard actions raised by analysts. Does not execute them. |
| `XDR-Detection-Engineer` | C |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Custom detections, alert tuning, IoCs, Sentinel analytics rules and data lake jobs. |
| `XDR-Automation-Engineer` | D |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Automation rules, playbooks and integrations. No hard actions. |
| `XDR-Platform-Engineer` | C |  | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Sentinel data lake tables, retention, tiering and jobs. Read-only settings. |
| `XDR-Platform-Admin` | D | XDR-Platform-Engineer | soc | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Core and system settings across the platform. Does not manage access. |
| `XDR-Workload-Admin-Endpoint` | D |  | endpoint | endpoint | Defender for Endpoint settings only. |
| `XDR-Workload-Admin-Identity` | D |  | identity | identity | Defender for Identity settings only. |
| `XDR-Workload-Admin-Email` | D |  | office365 | office365 | Defender for Office 365 settings only. |
| `XDR-Workload-Admin-CloudApps` | D |  | cloud_apps | cloud_apps | Defender for Cloud Apps settings only. |
| `XDR-Posture-Reader` | A |  | posture | endpoint | Vulnerability and exposure data for infrastructure and service owners. |
| `XDR-Posture-Remediator` | B | XDR-Posture-Reader | posture | endpoint | Raise and manage remediation activities. |
| `XDR-Posture-Manager` | C | XDR-Posture-Remediator | posture | endpoint | Exceptions, application blocking, baselines and exposure management. |
| `XDR-AppSec-Scanner` | A |  | appsec | <confirm in tenant> | Run AI code scans and manage their results. |
| `XDR-Email-Content-Investigator` | E |  | email | office365 | Read email content and attachments for an authorised investigation only. |
| `XDR-Access-Admin` | E |  | all | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Manage URBAC roles and device groups. Nothing else. |
| `XDR-Auditor` | A (90 days) |  | all | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 | Read-only across data, settings, roles and automation. Time-bound. |

## Permissions

| Role | Tier | `security_data_basics:read` | `alerts:manage` | `response:manage` | `basic_live_response:manage` | `advanced_live_response:manage` | `file_collection:manage` | `email_quarantine:manage` | `email_advanced_actions:manage` | `automation_rules:read` | `automation_rules:manage` | `playbooks:read` | `playbooks:manage` | `integrations:read` | `integrations:manage` | `execute_query_actions:manage` | `execute_soft_actions:manage` | `execute_hard_actions:manage` | `approve_soft_actions:manage` | `approve_hard_actions:manage` | `email_metadata:read` | `email_content:read` | `email_content_alert_linked:read` | `email_content_quarantine:read` | `vulnerability_management:read` | `exception_handling:manage` | `remediation_handling:manage` | `application_handling:manage` | `security_baseline_assessment:manage` | `exposure_management:read` | `exposure_management:manage` | `run_scan:manage` | `upload_results:manage` | `scan_results:read` | `scan_results:manage` | `authorization:read` | `authorization:manage` | `core_security_settings:read` | `core_security_settings:manage` | `detection_tuning:manage` | `system_settings:read` | `system_settings:manage` | `data:manage` | `analytics_jobs_schedule:read` | `analytics_jobs_schedule:manage` |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `XDR-SOC-Reader` | A | x |  |  |  |  |  |  |  | x |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-SOC-Analyst-T1` | B | x | x | x |  |  |  |  |  | x |  | x |  |  |  | x | x |  |  |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-SOC-Analyst-T2` | C | i | i | i | x |  | x | x | x | i |  | i |  |  |  | i | i | x |  |  | i |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-SOC-Analyst-T3` | D | i | i | i | i | x | i | i | i | i |  | i |  |  |  | i | i | i | x |  | i |  | i |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  |
| `XDR-SOC-Lead` | B | x |  |  |  |  |  |  |  | x |  | x |  |  |  |  |  |  |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-Detection-Engineer` | C | x |  |  |  |  |  |  |  | x |  |  |  |  |  |  |  |  |  |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  |  |  |  | x |
| `XDR-Automation-Engineer` | D | x |  |  |  |  |  |  |  |  | x |  | x |  | x | x | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-Platform-Engineer` | C | x |  |  |  |  |  |  |  | x |  | x |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  | x |  |  | x |  | x |  | x |
| `XDR-Platform-Admin` | D | i |  |  |  |  |  |  |  | i |  | i |  | i |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | i |  | i | x |  | i | x | i |  | i |
| `XDR-Workload-Admin-Endpoint` | D | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  | x |  |  |  |  |
| `XDR-Workload-Admin-Identity` | D | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  | x |  |  |  |  |
| `XDR-Workload-Admin-Email` | D | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  | x |  |  |  |  |
| `XDR-Workload-Admin-CloudApps` | D | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  | x |  |  |  |  |
| `XDR-Posture-Reader` | A |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x |  |  |  |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-Posture-Remediator` | B |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | i |  | x |  |  | i |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-Posture-Manager` | C |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | i | x | i | x | x | i | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-AppSec-Scanner` | A |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x | x | x | x |  |  |  |  |  |  |  |  |  |  |
| `XDR-Email-Content-Investigator` | E | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x | x |  | x |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| `XDR-Access-Admin` | E |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  | x | x |  |  |  |  |  |  |  |  |
| `XDR-Auditor` | A | x |  |  |  |  |  |  |  | x |  | x |  | x |  |  |  |  |  |  |  |  |  |  | x |  |  |  |  | x |  |  |  | x |  | x |  | x |  |  | x |  |  | x |  |

## Data source sets

| Set | Names | Comes down to |
| --- | --- | --- |
| `xdr_workloads` | endpoint, identity, office365, cloud_apps | endpoint, identity, office365, cloud_apps |
| `sentinel_prod` | log-ldo-uks-prd-001 | log-ldo-uks-prd-001 |
| `soc` | xdr_workloads, sentinel_prod | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 |
| `posture` | endpoint | endpoint |
| `appsec` | <confirm in tenant> | <confirm in tenant> |
| `email` | office365 | office365 |
| `all` | xdr_workloads, sentinel_prod | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 |
