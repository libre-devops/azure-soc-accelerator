# Securing intake with a secure webhook

By default, the first action group in `03-observability` calls the SOAR's `intake` Logic App at its
trigger's signed URL, and the signature is the only credential. The action group API does not treat
a receiver's URL as a secret, so anyone who can read the action group (for example, with Reader on
the platform resource group) can also read the URL. With it they could raise tickets through intake,
post a fake alert, or post a fake resolution that adds a note to a real alert's ticket. They could
not reach a Microsoft Sentinel incident's ticket, because intake rejects an incident's correlation
id.

For most estates it is enough to restrict Reader on the platform resource group, and on the state
account, to the people who run the SOC. That is what this repository does. Once the action group's
managed identity is generally available, intake can accept its token instead (see
[03-observability](../stacks/03-observability/README.md)). This page is for an estate that wants
the signed URL to be useless on its own now. It replaces the signed URL with a secure webhook, where
the action group signs in to Microsoft Entra ID and intake's trigger accepts only that sign-in.
Microsoft's documentation does not mark secure webhooks as preview.

None of this has been run in this repository's own dev environment yet. Each step states what
Microsoft documents and what is inferred from it, and step 4 tests the whole chain before the signed
URL is switched off.

## How it works

1. An app registration represents intake. It publishes one app role, `ActionGroupsSecureWebhook`,
   which is granted to `AzNS AAD Webhook`, the service principal that Azure Monitor's action groups
   sign in as.
2. The action group calls intake's trigger with a token for that app registration, at a URL with no
   signature.
3. An authorization policy on intake's trigger accepts only a token that your tenant issued for that
   app registration to Azure Monitor's action groups.
4. Once a test succeeds, shared access signatures are switched off on intake's trigger. Every signed
   URL issued for it then stops working, including any copy read from the action group.

## Prerequisites

- A Microsoft Entra ID Application Administrator, for the role grant in step 1. Microsoft's script
  requires that role.
- The tenant id, and the application (client) id and object id of the app registration that step 1
  creates.
- Whoever applies `03-observability` must be an owner of the app registration. That is your own
  account when you apply locally, or the deployment's service principal in CI. Microsoft states:
  "The service principal must be assigned an owner role of the Microsoft Entra application to be
  able to create, modify, or test the secure webhook action in the action group." An owner can point
  any action group's secure webhook at the app registration, so limit its owners to those
  identities.

## 1. The app registration and its role

Create the app registration in a `prerequisites` folder inside `stacks/03-observability`, in the
same way [soar-servicenow-oidc](../stacks/soar-servicenow-oidc/prerequisites/README.md) creates its
own, with the same module and the same `owners` variable:

```hcl
data "azuread_client_config" "current" {}

module "intake_webhook" {
  source  = "libre-devops/service-principal/azuread"
  version = "~> 4.2"

  service_principals = {
    intake_webhook = {
      display_name = "SOC intake (${local.env})"
      description  = "Stands for the SOAR's intake Logic App. Azure Monitor's action groups ask for tokens for it, and intake's trigger accepts no others."

      # Version 2 tokens, as Microsoft advises for a protected API. They include the issuer and
      # the audience that intake's authorization policy checks in step 2.
      requested_access_token_version = 2

      # api://<application id> is the identifier URI the action group requests a token for in
      # step 3.
      default_identifier_uri = true

      # The only role Microsoft's script grants. Do not add another, because the script grants the
      # app's first role.
      app_roles = {
        action_groups = {
          allowed_member_types = ["Application"]
          display_name         = "ActionGroupsSecureWebhook"
          value                = "ActionGroupsSecureWebhook"
          description          = "This is a role for Action Group to join"
        }
      }

      # Microsoft Entra ID issues a token for the app only to an identity that has its role.
      app_role_assignment_required = true

      # Whoever applies this folder, plus var.owners. Add whoever applies 03-observability to
      # var.owners.
      owners = setunion([data.azuread_client_config.current.object_id], var.owners)
    }
  }
}
```

Then grant the role to Azure Monitor's action groups. The service-principal module can grant a role
only to its own service principals. Until it can grant one to another application's service
principal, use Microsoft's script for this step, the "Secure webhook PowerShell script" on
[Microsoft's action groups page](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/action-groups).
Set `$myTenantId` to your tenant id and `$myMicrosoftEntraAppRegistrationObjectId` to the app
registration's object id (not its application id). The script finds the existing role, creates the
`AzNS AAD Webhook` service principal (application id `461e8683-5575-4561-ac7f-899cc907d62a`) in your
tenant if it is missing, and grants it the app registration's first role. That is why the app has
only one role.

## 2. intake's trigger: accept the action group's token

In `modules/soar/workflows/main.tf`, intake's entry sets `access_control` only for
`intake_allowed_caller_ips`. Add an authorization policy as well. Leave shared access signatures on
for now, because the action group still calls the signed URL until step 3.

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

A token is accepted when it has every claim in one policy. In a version 2 token, `iss` is your
tenant's version 2 issuer, `aud` is the app registration's application id, and `azp` is the
application that requested the token, which here is Azure Monitor's action groups. A token that
another application obtained for the same app registration therefore does not match. Microsoft does
not document the claims in an action group's token. These are inferred from how version 2 tokens
work, and step 4 tests them. Apply the SOAR stack.

A call can use the signature or a token, but not both. Microsoft states: "if you use both schemes at
the same time, Azure Logic Apps generates an error because the service doesn't know which scheme to
choose." That is why the URL in step 3 has no signature.

## 3. The action group: a secure webhook in place of the Logic App receiver

`listCallbackUrl` returns the whole signed URL (`value`), its address without the query string
(`basePath`), and the query string's parts (`queries`, which are `api-version`, `sp`, `sv` and
`sig`). In `stacks/03-observability/upstream.tf`, export only the address, so that the signature is
not read:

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

In `main.tf`, change `intake_receivers` to a webhook that signs in. The signed URL includes the
api-version it was read with, so the address needs `logic_app_api_version` as well. The module fills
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
`logic_app_receivers`. Keep the common alert schema. It is the only format intake reads, and its
trigger rejects any other. The stack's tests assert the Logic App receiver and its sensitive URL, so
update `tests/plan.tftest.hcl` in the same change. Apply `03-observability`.

## 4. Test, then switch the signature off

1. In the portal, open the first action group, choose Test, pick a log search alert as the sample
   and select the `soc-intake` action. A ticket should open in the SOAR's ticket system, with a
   correlation id starting `alert-`. Close it. If the test reports the webhook as unauthorised, the
   token did not match the policy. Check the tenant id and the application id, that the app
   registration issues version 2 tokens, and that the role was granted.
2. Once the test has raised its ticket, switch shared access signatures off on intake's trigger, in
   the same `access_control.trigger`:

   ```hcl
   sas_authentication_enabled = false
   ```

   Apply the SOAR stack. Microsoft states that this "disables SAS authentication for incoming
   requests and blocks existing SAS keys or signatures from working."
3. Test again. A new, successful run in intake's run history shows that the action group's token is
   enough to get through.

## Other callers

With the signature off, every caller of intake must sign in and get a token for the app
registration. Grant each caller's identity the app role (without it, Microsoft Entra ID does not
issue it a token), and add a policy alongside the one for action groups, with that identity's
application id as `azp`. Logic Apps limits how many policies a workflow can have and how many claims
each can contain. See "Authentication limits" on
[its limits page](https://learn.microsoft.com/en-us/azure/logic-apps/logic-apps-limits-and-config).

## Rolling back

1. Set `sas_authentication_enabled` back to `true`, or remove it, and apply the SOAR stack. Leave
   the policy in place so that the action group's calls still succeed.
2. Restore the Logic App receiver and its sensitive callback URL, and apply `03-observability`.
3. Remove the policy, apply the SOAR stack again, and remove the `prerequisites` folder's app
   registration.

Switching signatures back on makes every previously issued signed URL valid again. If one may have
been read by someone who should not have it, also regenerate intake's access keys (the Logic App's
Access keys, in the portal). Microsoft states: "All previously generated URIs or URLs that use the
old key are invalidated". The next apply of `03-observability` then reads a new URL.
