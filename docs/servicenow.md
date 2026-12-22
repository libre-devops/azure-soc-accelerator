# Connecting ServiceNow

`ticket-servicenow`, the only Logic App that knows about ServiceNow, calls the ServiceNow Table API
as a managed identity. ServiceNow validates the token Microsoft Entra ID signed and runs the call
as the ServiceNow user mapped to that identity. Neither side stores a password, client secret or
connection, so there is nothing to rotate or leak.

Setup needs one app registration in Microsoft Entra ID, which Terraform creates from the SOAR
stack's prerequisites folder, and two records, one user and one role in ServiceNow, which
`scripts/servicenow_setup.py` writes.

## Authentication flow

1. `ticket-servicenow` requests a token from Microsoft Entra ID for the audience, an app
   registration that represents the ServiceNow instance and has no other purpose.
2. It sends the token to the Table API as a bearer token.
3. ServiceNow fetches the tenant's signing keys and checks the token's signature, issuer and
   audience. It reads the token's `oid` claim (the identity's object id) and looks up the user
   whose user ID is that value.
4. The call runs as that user, with only that user's roles.

The identity is a user-assigned managed identity (`id-<short>-<loc>-<env>-001`), not the Logic
App's system-assigned identity. ServiceNow maps an object id to a user, and a system-assigned
identity gets a new object id whenever the Logic App is recreated. That would break the mapping,
and nobody would notice until a ticket failed. The identity has no Azure roles.

## Prerequisites

- A ServiceNow instance you administer. A Personal Developer Instance is enough for a trial. If it
  is hibernating, wake it in the developer portal first.
- For the default table, `sn_si_incident`, the Security Incident Response application installed on
  the instance. The table does not exist until then. Install it from System Definition > Plugins
  without the demo data, so that every record on the queue is one the Logic Apps raised. To raise
  ordinary incidents instead, set `servicenow_table = "incident"`, with close and reopen fields
  that table accepts ([The incident table](#the-incident-table)).
- The Azure CLI, signed in as someone who can create an app registration, and the tools the stacks
  are applied with: Terraform, PowerShell 7 and LibreDevOpsHelpers (`just tools` lists them).
- Python 3, for the setup script. It uses only the standard library.

## 1. Create the audience

The app registration has no secret, no redirect URI and no permissions. It exists so that a token
can be issued for it. Terraform creates it from
[stacks/soar-servicenow-oidc/prerequisites](../stacks/soar-servicenow-oidc/prerequisites/README.md),
with the same checks and the same state account as the stacks:

```sh
just apply prerequisites          # or: just workspace=tst apply prerequisites
```

It is named `ServiceNow inbound (<environment>)`, with one per environment. Step 2 needs its
`servicenow_audience` output, `api://<application id>`. If you create it manually, two settings are
the usual mistakes, and each one stops every call:

- It must issue version 2 tokens. Their issuer is
  `https://login.microsoftonline.com/<tenant id>/v2.0` and their audience is the application id.
  These are the two values ServiceNow is configured with below. A version 1 token has a different
  issuer and audience, and ServiceNow rejects it.
- It needs a service principal. Until one exists, Microsoft Entra ID has nothing in the tenant to
  issue a token for.

## 2. Apply the SOAR stack

`stacks/soar-servicenow-oidc` needs two values from you, in a `.tfvars` file (ignored by git) or as
`TF_VAR_` environment variables. The audience is the `servicenow_audience` output from step 1:

```hcl
servicenow_instance_url = "https://example.service-now.com"
servicenow_audience     = "api://<application id>"
```

Apply it after the numbered stacks, with `just apply soar` (this is the SOAR stack `just` uses by
default) or with the deploy workflow and `soar` set to `servicenow-oidc`. The apply creates the
ServiceNow ticket identity. ServiceNow maps that identity's object id to a user:

```sh
object_id=$(terraform -chdir=stacks/soar-servicenow-oidc output -raw ticket_identity_principal_id)
echo "$object_id"
```

## 3. Configure ServiceNow

```sh
export SERVICENOW_INSTANCE_URL="https://example.service-now.com"
just servicenow-setup --dry-run   # prints what it would write, without making any calls
just servicenow-setup
```

The recipe looks up the tenant, the audience from step 1 and the ticket identity from step 2 in
Azure, then runs `scripts/servicenow_setup.py` with them. To run the script directly, look up the
two ids first (the names below are the `dev` defaults):

```sh
app_id=$(az ad app list --display-name "ServiceNow inbound (dev)" --query "[?displayName=='ServiceNow inbound (dev)'].appId | [0]" --output tsv)
object_id=$(az identity show --resource-group rg-ldo-uks-dev-002 --name id-ldo-uks-dev-001 --query principalId --output tsv)

python3 scripts/servicenow_setup.py \
  --instance-url "https://example.service-now.com" \
  --tenant-id "$(az account show --query tenantId --output tsv)" \
  --audience-client-id "$app_id" \
  --identity-object-id "$object_id"
```

The script takes the instance from `--instance-url`, then `SERVICENOW_INSTANCE_URL`, then ldo's
`SNOW_INSTANCE_URL`. A bare instance name, such as `dev12345`, means
`https://dev12345.service-now.com`.

It signs in as `admin` (or `--username`, or `SERVICENOW_USERNAME`) with the password in
`SERVICENOW_PASSWORD`. If you already use ldo's ServiceNow commands, it uses ldo's
`SNOW_INSTANCE_USERNAME` and `SNOW_INSTANCE_PASSWORD` instead, but only for the instance in
`SNOW_INSTANCE_URL`, so a password stored for one instance is not sent to another. If neither
applies, it prompts for the password without echoing it.

The password is sent only to the instance, over HTTPS. The script rejects a URL that is not HTTPS
and does not follow redirects. You can run it again at any time, because each record is looked up
first and updated in place.

What the script writes, if you prefer to create the records manually:

| Record | Table | Settings that matter |
| --- | --- | --- |
| OIDC provider configuration | `oidc_provider_configuration` | `oidc_url`: `https://login.microsoftonline.com/<tenant id>/v2.0/.well-known/openid-configuration`. `issuer_uri`: the same address up to `/v2.0`. `user_claim`: `oid`. `user_field`: `user_name`. `enable_jti_verification`: `false`. `jti_claim`: `uti`. |
| OIDC entity | `oauth_oidc_entity` | `client_id`: the application id from step 1. `type`: `oauth_provider`. `token_format`: `jwt`. `oidc_provider_configuration`: the record above. |
| User | `sys_user` | `user_name`: the ticket identity's object id. `web_service_access_only`: `true`. |
| Role | `sys_user_has_role` | `sn_si.basic` for the user, or the roles you pass with `--role`. |

Three of these settings are easy to get wrong:

- `token_format` must be `jwt`. An entity created through the API defaults to `opaque`. An opaque
  entity does not try to read the token, so every call gets a 401 and the log has nothing about
  OIDC.
- JTI verification must be off. With it on, ServiceNow accepts each token once. A managed identity
  reuses its token until the token expires, so the first call works and the second is rejected as
  a replay. The protection is that the token is short-lived, signed and sent over TLS.
- The role is `sn_si.basic`. `sn_si.integration_user` looks like the right role, but it cannot
  create a record in `sn_si_incident` through the Table API. For the `incident` table, pass the
  role your instance uses for that table, such as `--role itil`.

Do not add the user to the assignment group. Group membership makes Security Incident Response
assign each new record to the user that created it. Set the group on the record instead:

```hcl
servicenow_field_defaults = {
  assignment_group = "<sys_id of the group>"
}
```

## 4. Check the field values

The numbers behind a state or a severity are set by the instance, not by ServiceNow, so check them
before the first ticket:

```sh
just servicenow-choices           # or: just servicenow-choices incident
```

It only reads the instance.

| Variable | Default | What it is |
| --- | --- | --- |
| `servicenow_severity_map` | High `1`, Medium `2`, Low `3`, Informational `3` | The value of the severity field for each Microsoft Sentinel severity. |
| `servicenow_close_fields` | `{ state = "3" }` | The fields set when the incident is closed. If the instance requires a close code, add it here as `close_code`. The plan fails on `3` with the `incident` table, where it is On Hold. |
| `servicenow_reopen_fields` | `{ state = "16" }` | The fields set when a closed incident is reopened. The default is Analysis, on a stock Security Incident Response. |
| `servicenow_field_defaults` | `{}` | Set on every ticket that is created. A value for a choice field must be one the instance has. Otherwise ServiceNow leaves the field blank and reports no error. |
| `servicenow_note_field`, `servicenow_close_note_field` | `work_notes`, `close_notes` | The fields an update and the closing note are written to. |

`ticket-servicenow` closes a ticket with one update, which ServiceNow can reject in two ways:

- With an error, a 403 and its own message. A business rule that aborts the update does this, such
  as the stock rule that keeps a security incident open while it has open response tasks, or a
  rule that blocks a move straight to closed from some states.
- Silently, with a 200 and the record unchanged. A write rule on a field drops the change, or a
  business rule reverts the field. For this reason `ticket-servicenow` reads the ticket's state in
  the response. It counts a ticket as closed when it is no longer active or is in the state
  `servicenow_close_fields` sets, because a resolved ticket in the incident table is still active.

Neither case is a fault. ServiceNow is waiting for a person. `ticket-servicenow` therefore returns
the same response as for any other close, a 200, with the ticket still `open` and, in `refused`,
ServiceNow's message or the state the ticket was kept in. No run fails and no alert fires. `sync`
decides what happens next:

- It adds one work note to the ticket. The note says the incident was closed in Microsoft Sentinel
  and gives ServiceNow's response and the resolution the ticket would have been closed with.
- It writes a `held` row to `SocIncidents_CL` with the same reason. The ledger records when the
  close was first held, so the work note is added once, however many times the close is retried.
- The sweep retries the close after twenty minutes, then at increasing intervals of up to four
  hours, for a week (`sweep` in the module's variables). The ticket therefore closes within a few
  hours of the blocking condition being cleared, and sooner if the incident changes or someone runs
  the dispatcher on it manually. After the week, the ticket is left to whoever is handling it.

Any other failure of the close, such as a 401 or a 500, is a fault. `ticket-servicenow` returns
502, the run fails, and the failure is recorded like any other.

The severity field is set when a ticket is raised and is not written again. When the incident's
severity changes in Microsoft Sentinel, the ticket gets a work note recording the change. The field
keeps the value that ServiceNow, or the person handling the ticket, has given it.

A ticket raised for an Azure Monitor alert has no incident, and `intake` does not close it. When
the alert resolves, `intake` adds a note saying so and leaves the ticket open. The person handling
the ticket closes it once the cause is dealt with and nothing else is keeping it open.

A closed security incident is final. Its write rules reject every change to a Closed or Cancelled
record, including an admin's, although a work note is still added. A table can also be configured
to reject the write explicitly, with a 403. In both cases a closed ticket cannot follow its
incident. An incident needs an open ticket again in two situations:

- The incident is reopened in Microsoft Sentinel after its ticket closed.
- Someone closes the ticket in ServiceNow while the incident is still open. This is detected the
  next time the incident changes, when `sync` has a note for the ticket and finds it closed.

In both situations `ticket-servicenow` asks ServiceNow to reopen the ticket. If ServiceNow keeps it
closed, it continues the incident in a new ticket instead:

- The new ticket has the closed ticket's title and severity. Its description begins "Continues
  SIR0010042", with a link and the reason the closed ticket was not reopened, followed by the
  closed ticket's description. The note sent with the request becomes its first work note.
- It is created in the same table, with the fields every new ticket gets and the same correlation
  id.
- The closed ticket gets a work note that identifies the new ticket, with a link.
- The incident gets a comment that identifies the new ticket and the ticket it continues.
- The ledger is updated to the new ticket, and the `noted` row records which case applied:
  "Reopened. SIR0010050 continues SIR0010042, which could not be reopened." for an incident that
  was reopened, and "The ticket was closed while the incident was still open. SIR0010050 continues
  SIR0010042, which could not be reopened." for a ticket someone closed.

On a table where a closed ticket can be reopened, such as the ordinary `incident` table, it is
reopened with `servicenow_reopen_fields`, and the row records that. A ticket is continued only for
an open incident. If the incident is closed, its closed ticket stays closed, and a note for it is
added as a work note.

Before creating a new ticket, `ticket-servicenow` looks for an open ticket with the correlation id,
so a repeated request does not create a second one. A lookup for the incident's ticket returns an
open ticket before a closed one.

### Checks before a ticket is updated

ServiceNow interprets more in a query than a value. Observed on a developer instance in December
2026:

- `^` starts another condition, so an id ending `^ORcorrelation_idISNOTEMPTY` matched every ticket
  that has a correlation id.
- A value that starts with `javascript:` is run as a script, and the search uses its result.
- `correlation_id=NULL` matches the tickets that have no correlation id.
- The search is case-insensitive.

`ticket-servicenow` therefore validates every id before sending it to ServiceNow, and does not
trust a query result on its own:

- A correlation id may contain only letters, digits, full stops, underscores, colons and hyphens.
  It is at most 100 characters, does not start with `javascript:` and is not the word `null`. A
  ticket id is the 32 characters of a record id, digits and the letters a to f. Anything else gets
  a 400, `CorrelationIdRefused` or `TicketIdRefused`, and nothing is sent to ServiceNow. Intake
  applies the correlation id check as well, to an alert's id as much as to a caller's.
- Before a note, a close or a reopen, the ticket is read by its id and the correlation id
  together, and both are compared in the response. If the ticket does not have the request's
  correlation id, the request gets a 409, `TicketMismatch`, and nothing is changed. This also
  covers a deleted ticket and one the ticket identity can no longer read. A caller can therefore
  change only the tickets with its own correlation id, regardless of the ticket id it sends. The
  correlation id comparison is case-insensitive, to match ServiceNow's own search. ServiceNow
  treats `CHG-1` and `chg-1` as one id, so `ticket-servicenow` does too.
- A lookup result is accepted only if the ticket it returns has the correlation id asked for. Some
  instances silently drop a part of a query they cannot use, and would then return whichever
  ticket comes first.
- A ticket that is already closed is not closed again. The response reports it as closed, and the
  notes of whoever closed it are kept as written, because a second close would overwrite them.
- In a note that contains ServiceNow's `[code]` tag, the square brackets are replaced with round
  ones. By default ServiceNow renders the text between those tags as HTML, and a note includes the
  names of alerts and entities, which an attacker can choose.

### The incident table

A destination can raise tickets in the ordinary `incident` table. Observed on the same instance:

- State 3 is On Hold there, not Closed, so the plan fails for a destination in `incident` that
  would close with the default.
- A data policy rejects a move to Resolved, 6, with no resolution code (a 403), so `close_fields`
  needs a `close_code` the instance has, such as `Solution provided`.
- A resolved ticket is still active, which is why a ticket counts as closed when it is in the
  state that `close_fields` sets.

`just servicenow-choices incident` lists the states and close codes your instance has.

## 5. Test it

`just e2e` runs the whole test. It raises a test incident, waits for its ticket, closes the
incident, waits for the ticket to close, and waits for the rows that record both. See
[Testing a deployment](../README.md#testing-a-deployment). Afterwards, `just servicenow-ticket <number>`
reads the ticket from the instance without changing it, and reports whether the ticket identity
raised it.

To test manually, let an analytics rule raise an incident, or create one in Microsoft Sentinel.
Within a minute or two:

- the incident has a comment with the ticket's number and a link to it;
- the ticket's `correlation_id` is the incident's resource name, its description links back to the
  incident, and `sys_created_by` is the ticket identity's object id;
- `SocIncidents_CL` has rows for the incident ending in `opened`, with the ticket's number.

`just incident-trace <number>` shows all of this for one incident: every Logic App run with its
correlation id, its comments and its rows.

A first ticket does not exercise the duplicate check. `ticket-servicenow` looks for a ticket with
the incident's correlation id before it creates one, which stops a run that resumes a half-finished
attempt from raising a second ticket. The lookup is a query on `correlation_id`. If access controls
hide that field from the user, the query returns nothing, without an error. Check that the user's
roles can read `correlation_id` on the table and filter on it. When the lookup does find a ticket,
the detail of the `opened` row begins "The ticket already existed for this correlation id".

## Teardown

Remove things in the reverse order of setup:

1. `just destroy soar` removes the Logic Apps and the ticket identity, so nothing can call the
   instance as that identity again.
2. `just destroy prerequisites` deletes the app registration.
3. `just servicenow-teardown` deactivates, or deletes, the user that `just servicenow-setup`
   created for the identity.
4. In the instance, delete the OIDC entity "Microsoft Sentinel ticket automation" and the OIDC
   provider configuration "Microsoft Entra ID (ticket automation)" (the setup script's names for
   them, unless you gave it others). Other environments that raise tickets in the same instance
   use them too, so keep them while any does. A Personal Developer Instance can be reset instead.

The ticket identity is created and destroyed with the SOAR stack, so every build has a new one and
every destroy leaves behind the user created for the last one. That user cannot sign anyone in,
because its identity no longer exists, but it is clutter and it still has a role.
`just servicenow-teardown` finds the users that setup created, by the names setup gives them, asks
Microsoft Entra ID which of their identities still exist, and deactivates those whose identity is
gone:

```sh
just servicenow-teardown --dry-run   # prints what it would change, without changing anything
just servicenow-teardown             # deactivate them
just servicenow-teardown --delete    # or delete them, with their roles
```

It keeps any user whose identity still exists, such as another environment's, and always keeps the
user for this environment's ticket identity while that identity exists. If Microsoft Entra ID does
not give a clear answer for an identity, it stops before changing that user. A deactivated user
still appears on the tickets it raised, as their opener. A deleted user does not, which is why
deactivation is the default. Running `just servicenow-setup` again reactivates a deactivated user.
Teardown needs the same ServiceNow sign-in as setup, and an Azure CLI sign-in that can read the
tenant's service principals, which any member of the tenant can.

## Troubleshooting

A rejected call fails the run. ServiceNow's reason is in the `failed` row in `SocIncidents_CL` and
in a comment on the incident. A 401 from ServiceNow gives no reason, so check ServiceNow's own log
(System Logs > System Log > All).

| What you see | Why |
| --- | --- |
| 401, and nothing in the log about OIDC | The entity's `token_format` is not `jwt`. |
| 401, and the log says the `jti` claim is required, or that a duplicate JTI was found | JTI verification is on. |
| 401, and the log mentions the issuer or the audience | The app registration issues version 1 tokens, or the entity's `client_id` is not its application id. |
| 401, and the token is accepted but no user is found | No user has the ticket identity's object id as its user ID. If the identity was recreated, run the setup script again with the new object id. |
| A log line that mentions `kaa_wrapper_required` | A second validator that runs alongside the OIDC entity. It is not the cause. Once the entity accepts the token, the call succeeds. |
| 403 | ServiceNow accepted the token and found the user, but the user's roles do not allow the call. |
| 409, `TicketMismatch` | The ticket recorded in the ledger does not have the incident's correlation id, as far as the ticket identity can read. It was deleted, its correlation id was changed manually, or a rule now hides it from the identity. |
| 502, and the message says the lookup answered with a ticket that does not carry the correlation id | The table has no `correlation_id` field that the ticket identity can read, so every lookup would return the same unrelated ticket. Nothing is created until this is fixed. |
| Microsoft Entra ID refuses to issue the token | The app registration has no service principal in this tenant, or `servicenow_audience` is not its `api://<application id>`. |
| You cannot open a security incident as `admin` | Security Incident Response hides its records from platform administrators. Grant your own account `sn_si.admin`, then sign out and back in. |

## Hardening

- By default, any identity in the tenant can request a token for the audience, and ServiceNow
  accepts only the object ids it has a user for. To restrict token requests as well, require
  assignment on the app registration's service principal and assign the ticket identity an app
  role on it.
- Use one app registration and one ServiceNow user for each environment, so that a test instance
  does not trust production's identity.
