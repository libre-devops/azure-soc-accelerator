# Closing intake's address with a secure webhook

By default, the first action group in `03-observability` calls the SOAR's `intake` Logic App at the
signed URL of its trigger, and the signature is the only key. The action group API does not treat a
receiver's URL as a secret, so anyone who can read the action group (Reader on the platform resource
group, for example) can read the URL too. With it they could raise tickets through intake, post a
made-up alert, or post a made-up resolution that adds a note to a real alert's ticket. They could
never reach a Microsoft Sentinel incident's ticket, because intake refuses an incident's correlation
id.

For most estates it is enough to keep Reader on the platform resource group, and on the state
account, to the people who run the SOC, and that is what this repository does. Once the action
group's managed identity is generally available, intake can take its token instead (see
[03-observability](../stacks/03-observability/README.md)). This page is for an estate that wants
the URL to open nothing on its own now. It swaps the signed URL for a secure webhook: the action
group signs in to Microsoft Entra ID, and intake's trigger accepts only that sign-in. Microsoft's
documentation does not mark secure webhooks as preview.

None of this has been run in this repository's own dev environment yet. Each step says what
Microsoft documents and what follows from it, and step 4 proves the whole chain before the signed
URL is switched off.

## How it works

1. An app registration stands for intake. It publishes one app role, `ActionGroupsSecureWebhook`,
   granted to the service principal that Azure Monitor's action groups sign in as,
   `AzNS AAD Webhook`.
2. The action group calls intake's trigger with a token for that app registration, at a URL with no
   signature.
3. An authorization policy on intake's trigger accepts only a token your tenant issued, for that
   app registration, to Azure Monitor's action groups.
4. Once a test gets through, shared access signatures are switched off on intake's trigger. Every
   signed URL issued for it then stops working, including any copy read from the action group.

## What you need

- A Microsoft Entra ID Application Administrator, for the role grant in step 1: Microsoft's script
  requires that role.
- The tenant id, and the application (client) id and object id of the app registration step 1
  makes.
- Whoever applies `03-observability` must own the app registration: your own account when you apply
  locally, or the deployment's service principal in CI. Microsoft: "The service principal must be
  assigned an owner role of the Microsoft Entra application to be able to create, modify, or test
  the secure webhook action in the action group." An owner can point any action group's secure
  webhook at the app registration, so keep its owners to those identities.

## 1. The app registration and its role

Make the app registration in a `prerequisites` folder inside `stacks/03-observability`, as
[soar-servicenow-oidc](../stacks/soar-servicenow-oidc/prerequisites/README.md) makes its own, with
the same module and the same `owners` variable:

```hcl
data "azuread_client_config" "current" {}

module "intake_webhook" {
  source  = "libre-devops/service-principal/azuread"
  version = "~> 4.2"

  service_principals = {
    intake_webhook = {
      display_name = "SOC intake (${local.env})"
      description  = "Stands for the SOAR's intake Logic App. Azure Monitor's action groups ask for tokens for it, and intake's trigger accepts no others."

      # Version 2 tokens, as Microsoft advises for a protected API: they carry the issuer and the
      # audience intake's authorization policy checks in step 2.
      requested_access_token_version = 2

      # api://<application id>: the identifier URI the action group asks for a token for, in step 3.
      default_identifier_uri = true

      # The one role Microsoft's script grants. Give the app no other: the script grants its first.
      app_roles = {
        action_groups = {
          allowed_member_types = ["Application"]
          display_name         = "ActionGroupsSecureWebhook"
          value                = "ActionGroupsSecureWebhook"
          description          = "This is a role for Action Group to join"
        }
      }

      # Microsoft Entra ID issues a token for the app only to an identity granted its role.
      app_role_assignment_required = true

      # Whoever applies this folder, and var.owners: name whoever applies 03-observability there.
      owners = setunion([data.azuread_client_config.current.object_id], var.owners)
    }
  }
}
```

Then grant the role to Azure Monitor's action groups. The service-principal module grants a role
only to its own service principals, so until it can grant one to another application's, this step
is Microsoft's script: the "Secure webhook PowerShell script" on
[Microsoft's action groups page](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/action-groups).
Set `$myTenantId` to your tenant id and `$myMicrosoftEntraAppRegistrationObjectId` to the app
registration's object id (not its application id). The script finds the role already there,
creates the `AzNS AAD Webhook` service principal (application id
`461e8683-5575-4561-ac7f-899cc907d62a`) in your tenant if it is missing, and grants it the app
registration's first role, which is why the app has only the one.

## 2. intake's trigger: accept the action group's token

In `modules/soar/workflows/main.tf`, intake's entry sets `access_control` only for
`intake_allowed_caller_ips`. Give it an authorization policy as well. Leave shared access signatures
on for now: until step 3, the action group still calls at the signed URL.

```hcl
access_control = {
  trigger = {
    allowed_ips = length(var.intake_allowed_caller_ips) > 0 ? var.intake_allowed_caller_ips : null

    open_authentication_policies = {
      azure_monitor_action_groups = {
        claims = {
          iss = "https://login.microsoftonline.com/<tenant id>/v2.0"
          aud = "<application id>"
          azp = "461e8683-5575-4561-ac7f-899cc907d62a"
        }
      }
    }
  }
}
```

A token is accepted when it carries every claim in one policy. In a version 2 token, `iss` is your
tenant's version 2 issuer, `aud` is the app registration's application id, and `azp` is the
application that asked for the token, here Azure Monitor's action groups, so a token another
application got for the same app registration does not match. Microsoft does not document the
claims an action group's token carries: these follow from version 2 tokens, and step 4 proves them.
Apply the SOAR stack.

A call may carry the signature or a token, never both. Microsoft: "if you use both schemes at the
same time, Azure Logic Apps generates an error because the service doesn't know which scheme to
choose." That is why the URL in step 3 has no signature.

## 3. The action group: a secure webhook in place of the Logic App receiver

`listCallbackUrl` answers with the whole signed URL (`value`), its address without the query
string (`basePath`), and the query string's parts (`queries`: `api-version`, `sp`, `sv` and `sig`).
In `stacks/03-observability/upstream.tf`, export only the address, so the signature is never read:

```hcl
data "azapi_resource_action" "intake_callback" {
  count = local.intake == null ? 0 : 1

  type        = "Microsoft.Logic/workflows/triggers@${var.logic_app_api_version}"
  resource_id = "${local.intake.id}/triggers/${local.intake_trigger_name}"
  action      = "listCallbackUrl"
  method      = "POST"

  response_export_values = ["basePath"]
}
```

In `main.tf`, make `intake_receivers` a webhook that signs in. The signed URL carries the
api-version it was read with, so the address takes `logic_app_api_version` too. The module fills
in the tenant you apply in.

```hcl
intake_receivers = [
  for intake in(local.intake == null ? [] : [local.intake]) : {
    name                    = "soc-intake"
    service_uri             = "${data.azapi_resource_action.intake_callback[0].output.basePath}?api-version=${var.logic_app_api_version}"
    use_common_alert_schema = true

    aad_auth = {
      object_id      = "<object id of the app registration>"
      identifier_uri = "api://<application id>"
    }
  }
]
```

In the first action group, pass it as `webhook_receivers = local.intake_receivers` in place of
`logic_app_receivers`. Keep the common alert schema: it is the only shape intake reads, and its
trigger refuses any other. The stack's tests pin the Logic App receiver and its sensitive URL, so
change `tests/plan.tftest.hcl` with it. Apply `03-observability`.

## 4. Test, then switch the signature off

1. In the portal, open the first action group, choose Test, pick a log search alert as the sample
   and select the `soc-intake` action. A ticket should open in the SOAR's ticket system, with a
   correlation id starting `alert-`: close it. If the test reports the webhook as unauthorised, the
   token did not match the policy: check the tenant id and the application id, that the app
   registration issues version 2 tokens, and that the role was granted.
2. Once the test has raised its ticket, switch shared access signatures off on intake's trigger, in
   the same `access_control.trigger`:

   ```hcl
   sas_authentication_enabled = false
   ```

   Apply the SOAR stack. Microsoft: this "disables SAS authentication for incoming requests and
   blocks existing SAS keys or signatures from working."
3. Test again. A new, successful run in intake's run history shows the action group gets through
   with its token alone.

## Other callers

With the signature off, every caller of intake must sign in for a token for the app registration.
Grant each caller's identity the app role (without it, Microsoft Entra ID issues it no token), and
add a policy beside the action groups' one, with that identity's application id as `azp`. Logic
Apps limits how many policies a workflow may have and how many claims each may hold: see
"Authentication limits" on
[its limits page](https://learn.microsoft.com/en-us/azure/logic-apps/logic-apps-limits-and-config).

## Undoing it

1. Set `sas_authentication_enabled` back to `true`, or remove it, and apply the SOAR stack. Leave
   the policy in place, so the action group's calls still get through.
2. Put back the Logic App receiver and its sensitive callback URL, and apply `03-observability`.
3. Remove the policy, apply the SOAR stack again, and remove the `prerequisites` folder's app
   registration.

Switching signatures back on brings back every signed URL issued before. If one may have been read
by someone who should not have it, regenerate intake's access keys as well (the Logic App's Access
keys, in the portal). Microsoft: "All previously generated URIs or URLs that use the old key are
invalidated". The next apply of `03-observability` then reads a fresh one.
