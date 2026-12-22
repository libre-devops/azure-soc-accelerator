# Role matrix

Generated from `role-model.yaml` by `just matrix`. Do not edit it manually. A change to the model
updates these tables in the same pull request, so reviewers see the change as a table. The README
describes the access tiers.

## Roles, permissions and purpose

Each role's own permissions, as listed in the model, followed by the permissions it inherits. The
README has the same table.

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

`x` marks a permission assigned to the role directly, and `i` one it inherits.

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

| Set | Names | Resolves to |
| --- | --- | --- |
| `xdr_workloads` | endpoint, identity, office365, cloud_apps | endpoint, identity, office365, cloud_apps |
| `sentinel_prod` | log-ldo-uks-prd-001 | log-ldo-uks-prd-001 |
| `soc` | xdr_workloads, sentinel_prod | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 |
| `posture` | endpoint | endpoint |
| `appsec` | <confirm in tenant> | <confirm in tenant> |
| `email` | office365 | office365 |
| `all` | xdr_workloads, sentinel_prod | endpoint, identity, office365, cloud_apps, log-ldo-uks-prd-001 |
