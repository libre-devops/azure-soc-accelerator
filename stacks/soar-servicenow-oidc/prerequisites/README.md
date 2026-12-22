# soar-servicenow-oidc: prerequisites

Before its first apply, the SOAR stack needs an app registration in Microsoft Entra ID that
represents the ServiceNow instance. This folder creates it. It is Terraform, like the rest of the
repository, so what it creates and how it is configured are defined here. It is applied with the
same checks and the same state account as the stacks, and one destroy removes it.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| App registration | `ServiceNow inbound (<environment>)` | The audience. The ticket identity requests a Microsoft Entra ID token for `api://<application id>`, and ServiceNow accepts a token only if it was issued for this application. |
| Service principal | the same | Without it, Microsoft Entra ID has nothing in the tenant to issue a token for. |

The app registration issues version 2 tokens. Their issuer and audience are the two values
configured in ServiceNow. A version 1 token has different values, and ServiceNow rejects it. Nothing
signs in as the application. It has no secret, certificate or federated credential, requests no API
permission, is granted no role, and has no consent granted. The person who applies this folder owns
the app registration, together with anyone listed in `owners`.

It is created with the [service-principal module](https://registry.terraform.io/modules/libre-devops/service-principal/azuread/latest),
whose `identifier_uris` output returns the `api://` identifier the module generates.

## Required permissions

Someone signed in to the Azure CLI who is allowed to create app registrations in Microsoft Entra ID
applies it once for each environment, before the SOAR stack. The deploy workflow does not apply it,
because the deploy identity does not need the right to create app registrations. You also need
Storage Blob Data Contributor on the state account, as you do for the stacks.

## Deployment

```sh
just apply prerequisites                  # dev, for the default SOAR
just workspace=tst apply prerequisites    # another environment
```

Outputs:

| Output | What it is |
| --- | --- |
| `servicenow_audience` | `api://<application id>`. Use it as the SOAR stack's `servicenow_audience`. |
| `application_client_id` | The application id, which `just servicenow-setup` passes to ServiceNow. |
| `service_principal_object_id` | The service principal's object id. |
| `display_name` | The name `just servicenow-setup` uses to look the app registration up. |

Pass `servicenow_audience` to the SOAR stack, as `TF_VAR_servicenow_audience` on your own machine or
as the deploy workflow's `SERVICENOW_AUDIENCE` variable:

```sh
export TF_VAR_servicenow_audience="api://<application id>"
just apply soar
```

[docs/servicenow.md](../../../docs/servicenow.md) covers the full sequence: this folder, the SOAR
stack, then ServiceNow.

The state is stored alongside the stacks' state under its own key,
`azure-soc-accelerator-soar-servicenow-oidc-prerequisites.tfstate`, with one state for each
workspace.

## Teardown

Destroy it after the SOAR stack:

```sh
just destroy prerequisites
```

Microsoft Entra ID keeps a deleted app registration for 30 days under Deleted applications, where it
can be restored or permanently deleted. Applying this folder again creates a new app registration
with a new application id. Run `just servicenow-setup` again so that ServiceNow accepts it, and pass
the new `servicenow_audience` to the SOAR stack.

The destroy does not remove what `just servicenow-setup` wrote to the instance. See
[docs/servicenow.md](../../../docs/servicenow.md#teardown).
