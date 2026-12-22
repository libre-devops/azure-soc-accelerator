# soar-jira: prerequisites

Before its first apply, the SOAR stack needs an app registration in Microsoft Entra ID that
represents the Forge app on the Jira site. This folder creates it. It is Terraform, like the rest of
the repository, so what it creates and how it is configured are defined here. It is applied with the
same checks and the same state account as the stacks, and one destroy removes it.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| App registration | `Jira inbound (<environment>)` | The audience. The ticket identity requests a Microsoft Entra ID token for `api://<application id>`, and the Forge app answers a caller only if its token was issued for this application. |
| Service principal | the same | Without it, Microsoft Entra ID has nothing in the tenant to issue a token for. |

The app registration issues version 2 tokens, whose audience is the application id configured in the
Forge app. Nothing signs in as the application. It has no secret, certificate or federated
credential, requests no API permission, is granted no role, and has no consent granted. The person
who applies this folder owns the app registration, together with anyone listed in `owners`. Create
a dedicated app registration for Jira, because an audience must not be shared between ticket
systems.

It is created with the [service-principal module](https://registry.terraform.io/modules/libre-devops/service-principal/azuread/latest),
whose `identifier_uris` output returns the `api://` identifier the module generates.

## Required permissions

Someone signed in to the Azure CLI who is allowed to create app registrations in Microsoft Entra ID
applies it once for each environment, before the Forge app is deployed and before the SOAR stack.
The deploy workflow does not apply it, because the deploy identity does not need the right to create
app registrations. You also need Storage Blob Data Contributor on the state account, as you do for
the stacks.

## Deployment

```sh
just soar=jira apply prerequisites                  # dev
just soar=jira workspace=tst apply prerequisites    # another environment
```

Outputs:

| Output | What it is |
| --- | --- |
| `application_client_id` | The application id. Use it as the Forge app's `ENTRA_AUDIENCE`. |
| `jira_audience` | `api://<application id>`. Use it as the SOAR stack's `jira_audience`. |
| `service_principal_object_id` | The service principal's object id. |
| `display_name` | The app registration's name. |

Set the first on the Forge app and pass the second to the SOAR stack, as `TF_VAR_jira_audience` on
your own machine or as the deploy workflow's `JIRA_AUDIENCE` variable:

```sh
cd apps/jira && forge variables set -e production ENTRA_AUDIENCE "<application id>" && cd -

export TF_VAR_jira_audience="api://<application id>"
just soar=jira apply soar
```

[docs/jira.md](../../../docs/jira.md) covers the full sequence: this folder, the Forge app, the SOAR
stack, then configuring which callers the app accepts.

The state is stored alongside the stacks' state under its own key,
`azure-soc-accelerator-soar-jira-prerequisites.tfstate`, with one state for each workspace.

## Teardown

Destroy it after the SOAR stack:

```sh
just soar=jira destroy prerequisites
```

Microsoft Entra ID keeps a deleted app registration for 30 days under Deleted applications, where it
can be restored or permanently deleted. Applying this folder again creates a new app registration
with a new application id. Set the new `ENTRA_AUDIENCE` on the Forge app and deploy it again, and
pass the new `jira_audience` to the SOAR stack.

The Forge app stays installed on the site and accepts no caller. See
[docs/jira.md](../../../docs/jira.md#developing-the-app).
