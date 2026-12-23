# soar-servicenow-oidc-ase: prerequisites

With `app_call_authentication = "entra_id"`, each of the stack's apps accepts a call from another
app only with a Microsoft Entra ID token. That token is issued for an app registration, and this
folder creates it. It is Terraform, like the rest of the repository, applied with the same checks
and the same state account as the stacks, and one destroy removes it.

It is not needed with `app_call_authentication = "signed_url"`, the default. The ServiceNow
instance has an app registration of its own, from
[soar-servicenow-oidc's prerequisites](../../soar-servicenow-oidc/prerequisites/README.md), which
this stack needs either way.

## What it creates

| What | Name | Why |
| --- | --- | --- |
| App registration | `SOAR app calls (<environment>)` | The audience. A calling app requests a Microsoft Entra ID token for `api://<application id>`, and the app it calls accepts a token only if it was issued for this application. |
| Service principal | the same | Without it, Microsoft Entra ID has nothing in the tenant to issue a token for. |

The app registration issues version 2 tokens. Their issuer and audience are the two values each
app's App Service authentication is configured with. A version 1 token has different values and is
refused.

Nothing is stored and nothing signs in as the application:

| | |
| --- | --- |
| Secret, certificate or federated credential | None |
| API permissions, roles or consent | None |
| The token a calling app sends | Issued by Microsoft Entra ID to that app's managed identity for each call, and short-lived. It is never written to state, settings or a workflow |
| What a called app needs to check a token | Microsoft's public signing keys |

Microsoft Entra ID gives any identity in the tenant a token for an audience. What keeps other
identities out is each called app's list of the identities it accepts, which the stack builds from
the calls the workflows make. One app registration can therefore serve more than one SOAR in a
tenant.

The person who applies this folder owns the app registration, together with anyone listed in
`owners`. It is created with the
[service-principal module](https://registry.terraform.io/modules/libre-devops/service-principal/azuread/latest).

## Required permissions

Someone signed in to the Azure CLI who is allowed to create app registrations in Microsoft Entra ID
applies it once for each environment, before the SOAR stack. The deploy workflow does not apply it,
because the deploy identity does not need the right to create app registrations. You also need
Storage Blob Data Contributor on the state account, as you do for the stacks.

## Deployment

```sh
just soar=servicenow-oidc-ase apply prerequisites                  # dev
just soar=servicenow-oidc-ase workspace=tst apply prerequisites    # another environment
```

Outputs:

| Output | What it is |
| --- | --- |
| `app_call_audience` | `api://<application id>`. Use it as the SOAR stack's `app_call_audience`. |
| `application_client_id` | The application id. |
| `service_principal_object_id` | The service principal's object id. |
| `display_name` | The app registration's name. |

Pass `app_call_audience` to the SOAR stack with the choice of authentication, as `TF_VAR_` values on
your own machine or as variables of the deploy workflow:

```sh
export TF_VAR_app_call_authentication="entra_id"
export TF_VAR_app_call_audience="api://<application id>"
just soar=servicenow-oidc-ase apply soar
```

The state is stored alongside the stacks' state under its own key,
`azure-soc-accelerator-soar-servicenow-oidc-ase-prerequisites.tfstate`, with one state for each
workspace.

## Teardown

Destroy it after the SOAR stack, or after the stack has gone back to `signed_url`:

```sh
just soar=servicenow-oidc-ase destroy prerequisites
```

Microsoft Entra ID keeps a deleted app registration for 30 days under Deleted applications, where it
can be restored or permanently deleted. Applying this folder again creates a new app registration
with a new application id. Pass the new `app_call_audience` to the SOAR stack and apply it, or every
call between its apps is refused.
