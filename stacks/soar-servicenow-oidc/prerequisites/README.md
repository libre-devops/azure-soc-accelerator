# soar-servicenow-oidc: prerequisites

What the SOAR stack needs in Microsoft Entra ID before its first apply: the app registration that
stands for the ServiceNow instance. It is Terraform like everything else here, so what it is and
how it is set is written down in this folder. It is applied with the same checks and the same
state account as the stacks, and it goes again with one destroy.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| App registration | `ServiceNow inbound (<environment>)` | The audience. The ticket identity asks Microsoft Entra ID for a token for `api://<application id>`, and ServiceNow accepts a token only when it was issued for this application. |
| Service principal | the same | Without it, Microsoft Entra ID has nothing in the tenant to issue a token for. |

It issues version 2 tokens, whose issuer and audience are the two values ServiceNow is given; a
version 1 token carries others, and ServiceNow refuses it. Nothing signs in as the application: it
has no secret, certificate or federated credential, asks for no API permission, is granted no role,
and nothing is consented to. Whoever applies this folder owns it, with anyone named in `owners`.

It is made by the [service-principal module](https://registry.terraform.io/modules/libre-devops/service-principal/azuread/latest),
whose `identifier_uris` output gives back the `api://` identifier it mints.

## Who applies it

Someone signed in to the Azure CLI whom Microsoft Entra ID lets create app registrations, once for
each environment, before the SOAR stack. Not the deploy workflow: creating app registrations is a
right the deploy identity has no need of. You also need Storage Blob Data Contributor on the state
account, as for the stacks.

## Applying it

```sh
just apply prerequisites                  # dev, for the SOAR just takes by default
just workspace=tst apply prerequisites    # another environment
```

Its outputs:

| Output | What it is |
| --- | --- |
| `servicenow_audience` | `api://<application id>`: the SOAR stack's `servicenow_audience`. |
| `application_client_id` | The application id, which `just servicenow-setup` gives ServiceNow. |
| `service_principal_object_id` | The service principal's object id. |
| `display_name` | The name `just servicenow-setup` finds it by. |

Then hand `servicenow_audience` to the SOAR stack, as `TF_VAR_servicenow_audience` on your own
machine or as the `SERVICENOW_AUDIENCE` variable of the deploy workflow:

```sh
export TF_VAR_servicenow_audience="api://<application id>"
just apply soar
```

[docs/servicenow.md](../../../docs/servicenow.md) has the whole order: this folder, the SOAR stack,
then ServiceNow.

Its state is kept beside the stacks', under its own key:
`azure-soc-accelerator-soar-servicenow-oidc-prerequisites.tfstate`, with one state for each
workspace.

## Taking it away

After the SOAR stack is destroyed:

```sh
just destroy prerequisites
```

Microsoft Entra ID keeps a deleted app registration for 30 days under Deleted applications, where it
can be restored or deleted for good. Applying this folder again makes a new one, with a new
application id: run `just servicenow-setup` again so that ServiceNow accepts it, and give the SOAR
stack the new `servicenow_audience`.

What `just servicenow-setup` wrote to the instance stays there: see
[docs/servicenow.md](../../../docs/servicenow.md#taking-it-away).
