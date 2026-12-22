# Security Policy

## Supported Versions

Only `main` receives security fixes. The repository is a reference implementation, not a released
product. Fixes land on `main`, and a deployment built from an older commit gets them by updating to
it.

## Scope

The repository contains Terraform, Logic App definitions, GitHub Actions workflows and one small
app for Jira Cloud. It does not run anything itself. What it builds runs in your Azure subscription
and, for the app, on your Jira site, under your own identities.

In scope:

- Access: a role assignment, identity or permission the stacks create that is broader than its
  purpose needs, or a resource that is reachable from a network it should not be.
- The Logic App definitions: any way for a run to log, return or forward an access token, a
  credential, or the contents of an incident or ticket to anywhere other than the services it is
  meant to reach. Also any way for incident or ticket content to change what a run does beyond the
  data it writes.
- The Jira app in `apps/jira`: any way to make it act for a caller it should reject (a token it
  should not accept, or a check that can be skipped), to reach an issue that does not have the
  request's correlation id, or to log or return a token.
- Secrets: any secret, key or real id committed to the repository, or any case where the stacks
  store one when a managed identity could be used instead.
- The workflows in `.github/workflows/`: their permissions, any way for a pull request to run code
  with more than read access or to reach Azure, and the deploy and destroy workflows' sign-in.

Out of scope:

- Vulnerabilities in Azure, Microsoft Sentinel, Logic Apps, ServiceNow, Jira, Forge or any other
  service the estate uses. Report those to their owners. For Microsoft, use the
  [Microsoft Security Response Center](https://msrc.microsoft.com/report).
- Vulnerabilities in a Libre DevOps module or tool. Report those in that module's or tool's own
  repository, through its security policy.
- Documented design choices, such as the roles the deploy identity is granted in your own
  subscription.

## Reporting a Vulnerability

Report privately using GitHub's private vulnerability reporting:

**https://github.com/libre-devops/azure-soc-accelerator/security/advisories/new**

Do **not** open a public issue for an undisclosed vulnerability, and do not include a real access
token, tenant id, subscription id or host name in a report. Use placeholders.

Please include the affected stack, workflow or definition and the commit, reproduction steps, the
impact you believe it has, and any suggested remediation.

## What to Expect

- Acknowledgement of receipt within **3 business days**.
- An initial triage decision within **7 business days**.

If the report is accepted, we will develop a fix and coordinate disclosure timing with you once it
is on `main`. If it is declined, we will tell you why. This is a volunteer-maintained project, so
please be reasonable about timelines.
