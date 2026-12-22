# soar-jira: prerequisites

What the SOAR stack needs in Microsoft Entra ID before its first apply: the app registration that
stands for the Forge app on the Jira site. It is Terraform like everything else here, so what it is
and how it is set is written down in this folder. It is applied with the same checks and the same
state account as the stacks, and it goes again with one destroy.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| App registration | `Jira inbound (<environment>)` | The audience. The ticket identity asks Microsoft Entra ID for a token for `api://<application id>`, and the Forge app answers a caller only when its token was issued for this application. |
| Service principal | the same | Without it, Microsoft Entra ID has nothing in the tenant to issue a token for. |

It issues version 2 tokens, whose audience is the application id the app is given. Nothing signs in
as the application: it has no secret, certificate or federated credential, asks for no API
permission, is granted no role, and nothing is consented to. Whoever applies this folder owns it,
with anyone named in `owners`. Make one for Jira alone: an audience is never shared between ticket
systems.

It is made by the [service-principal module](https://registry.terraform.io/modules/libre-devops/service-principal/azuread/latest),
whose `identifier_uris` output gives back the `api://` identifier it mints.

## Who applies it

Someone signed in to the Azure CLI whom Microsoft Entra ID lets create app registrations, once for
each environment, before the Forge app is deployed and before the SOAR stack. Not the deploy
workflow: creating app registrations is a right the deploy identity has no need of. You also need
Storage Blob Data Contributor on the state account, as for the stacks.

## Applying it

```sh
just soar=jira apply prerequisites                  # dev
just soar=jira workspace=tst apply prerequisites    # another environment
```

Its outputs:

| Output | What it is |
| --- | --- |
| `application_client_id` | The application id: the Forge app's `ENTRA_AUDIENCE`. |
| `jira_audience` | `api://<application id>`: the SOAR stack's `jira_audience`. |
| `service_principal_object_id` | The service principal's object id. |
| `display_name` | The app registration's name. |

Give the first to the Forge app and the second to the SOAR stack, as `TF_VAR_jira_audience` on your
own machine or as the `JIRA_AUDIENCE` variable of the deploy workflow:

```sh
cd apps/jira && forge variables set -e production ENTRA_AUDIENCE "<application id>" && cd -

export TF_VAR_jira_audience="api://<application id>"
just soar=jira apply soar
```

[docs/jira.md](../../../docs/jira.md) has the whole order: this folder, the Forge app, the SOAR
stack, then telling the app who may call.

Its state is kept beside the stacks', under its own key:
`azure-soc-accelerator-soar-jira-prerequisites.tfstate`, with one state for each workspace.

## Taking it away

After the SOAR stack is destroyed:

```sh
just soar=jira destroy prerequisites
```

Microsoft Entra ID keeps a deleted app registration for 30 days under Deleted applications, where it
can be restored or deleted for good. Applying this folder again makes a new one, with a new
application id: give the Forge app the new `ENTRA_AUDIENCE` and deploy it again, and give the SOAR
stack the new `jira_audience`.

The Forge app stays installed on the site, answering nobody: see
[docs/jira.md](../../../docs/jira.md#changing-the-app).
