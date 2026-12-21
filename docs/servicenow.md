# Connecting ServiceNow

`ticket-servicenow`, the one Logic App that knows ServiceNow, calls the ServiceNow Table API as a
managed identity. ServiceNow checks the token Microsoft Entra ID signed and runs the call as the
ServiceNow user that identity is mapped to. No password, client secret or connection is stored on
either side, so there is nothing to rotate and nothing to leak.

Setting that up takes one app registration in Microsoft Entra ID, which Terraform makes from the SOAR
stack's prerequisites folder, and two records, one user and one role in ServiceNow, which
`scripts/servicenow_setup.py` writes.

## How the sign-in works

1. `ticket-servicenow` asks Microsoft Entra ID for a token for the audience: an app registration
   that stands for the ServiceNow instance and does nothing else.
2. It sends the token to the Table API as a bearer token.
3. ServiceNow fetches the tenant's signing keys, checks the token's signature, issuer and audience,
   reads its `oid` claim (the identity's object id), and finds the user whose user ID is that value.
4. The call runs as that user, with that user's roles and nothing more.

The identity is a user-assigned managed identity (`id-<short>-<loc>-<env>-001`), not the Logic App's
own. ServiceNow maps an object id to a user, and a Logic App's own identity gets a new object id
whenever the Logic App is recreated, which would break the mapping without anyone noticing until a
ticket failed. It holds no Azure role at all.

## What you need

- A ServiceNow instance you administer. A Personal Developer Instance is enough to try it; one that
  has gone to sleep has to be woken in the developer portal first.
- If tickets go to `sn_si_incident`, the default: the Security Incident Response application
  installed on the instance. The table does not exist until it is. Install it from System
  Definition > Plugins, and leave the demo data out, so that every record on the queue is one the
  Logic Apps raised. To raise ordinary incidents instead, set `servicenow_table = "incident"`,
  with the close and reopen fields that table takes ([The incident table](#the-incident-table)).
- The Azure CLI, signed in as someone who may create an app registration, and what the stacks are
  applied with: Terraform, PowerShell 7 and LibreDevOpsHelpers (`just tools` lists them).
- Python 3, for the setup script. It uses the standard library only.

## 1. Create the audience

The app registration has no secret, no redirect address and no permissions. It exists so that a
token can be issued for it. Terraform makes it, from
[stacks/soar-servicenow-oidc/prerequisites](../stacks/soar-servicenow-oidc/prerequisites/README.md),
with the same checks and the same state account as the stacks:

```sh
just apply prerequisites          # or: just workspace=tst apply prerequisites
```

It is named `ServiceNow inbound (<environment>)`, one per environment. Its `servicenow_audience`
output, `api://<application id>`, is the value step 2 needs. Two of its settings are what most
often goes wrong by hand, and each one stops every call:

- **Version 2 tokens.** Their issuer is `https://login.microsoftonline.com/<tenant id>/v2.0` and
  their audience is the application id, the two values ServiceNow is given below. A version 1 token
  carries a different issuer and audience, and ServiceNow refuses it.
- **The service principal.** Until it exists, Microsoft Entra ID has nothing in the tenant to issue
  a token for.

## 2. Apply the SOAR stack

`stacks/soar-servicenow-oidc` needs two values from you, in a `.tfvars` file (git ignores those)
or as `TF_VAR_` environment variables. The audience is step 1's `servicenow_audience` output:

```hcl
servicenow_instance_url = "https://example.service-now.com"
servicenow_audience     = "api://<application id>"
```

Apply it after the numbered stacks, with `just apply soar` (the SOAR `just` takes by default is this
one) or the deploy workflow with `soar` set to `servicenow-oidc`. Applying it creates ServiceNow's
ticket identity. Its object id is the value ServiceNow maps to a user:

```sh
object_id=$(terraform -chdir=stacks/soar-servicenow-oidc output -raw ticket_identity_principal_id)
echo "$object_id"
```

## 3. Set ServiceNow up

```sh
export SERVICENOW_INSTANCE_URL="https://example.service-now.com"
just servicenow-setup --dry-run   # what it would write, calling nothing
just servicenow-setup
```

The recipe finds the tenant, the audience from step 1 and the ticket identity from step 2 in Azure,
then runs `scripts/servicenow_setup.py` with them. By hand, it is:

```sh
python3 scripts/servicenow_setup.py \
  --instance-url "https://example.service-now.com" \
  --tenant-id "$(az account show --query tenantId --output tsv)" \
  --audience-client-id "$app_id" \
  --identity-object-id "$object_id"
```

The instance is `--instance-url`, else `SERVICENOW_INSTANCE_URL`, else ldo's `SNOW_INSTANCE_URL`; an
instance's name alone, such as `dev12345`, means `https://dev12345.service-now.com`. It signs in as
`admin` (or `--username`, or `SERVICENOW_USERNAME`) with the password in `SERVICENOW_PASSWORD`. If
you already use ldo's ServiceNow commands, its `SNOW_INSTANCE_USERNAME` and `SNOW_INSTANCE_PASSWORD`
are used instead, but only for the instance its `SNOW_INSTANCE_URL` names, so a password kept for
one instance is never sent to another. Failing those, it asks for the password without showing it.
The password goes to the instance over HTTPS and nowhere else: the script refuses an address that
is not HTTPS, and refuses to follow a redirect. It can be run again at any time: each record is
looked up first and updated in place.

What it writes, should you prefer to make the records by hand:

| Record | Table | Settings that matter |
| --- | --- | --- |
| OIDC provider configuration | `oidc_provider_configuration` | `oidc_url`: `https://login.microsoftonline.com/<tenant id>/v2.0/.well-known/openid-configuration`. `issuer_uri`: the same address up to `/v2.0`. `user_claim`: `oid`. `user_field`: `user_name`. `enable_jti_verification`: `false`. `jti_claim`: `uti`. |
| OIDC entity | `oauth_oidc_entity` | `client_id`: the application id from step 1. `type`: `oauth_provider`. `token_format`: `jwt`. `oidc_provider_configuration`: the record above. |
| User | `sys_user` | `user_name`: the ticket identity's object id. `web_service_access_only`: `true`. |
| Role | `sys_user_has_role` | `sn_si.basic` for the user, or the roles you name with `--role`. |

Three of those settings are not the ones you would guess:

- **`token_format` is `jwt`.** An entity created through the API defaults to `opaque`, and an opaque
  entity never tries to read the token: every call is answered 401, with nothing in the log about
  OIDC.
- **JTI verification is off.** It accepts each token once. A managed identity reuses its token
  until the token expires, so with verification on the first call works and the second is refused
  as a replay. The token is short-lived, signed and sent over TLS, and that is the protection.
- **The role is `sn_si.basic`.** `sn_si.integration_user` reads like the right one and cannot create
  a record in `sn_si_incident` through the Table API. For the `incident` table, pass the role your
  instance uses for that, such as `--role itil`.

Do not add the user to the assignment group. Membership makes Security Incident Response assign
each new record to the user that created it. The group is set on the record instead:

```hcl
servicenow_field_defaults = {
  assignment_group = "<sys_id of the group>"
}
```

## 4. Check the field values

The numbers behind a state or a severity belong to the instance, not to ServiceNow, so check them
before the first ticket:

```sh
just servicenow-choices           # or: just servicenow-choices incident
```

It reads the instance and changes nothing.

| Variable | Default | What it is |
| --- | --- | --- |
| `servicenow_severity_map` | High `1`, Medium `2`, Low `3`, Informational `3` | The value of the severity field for each Microsoft Sentinel severity. |
| `servicenow_close_fields` | `{ state = "3" }` | What is set when the incident is closed. An instance that insists on a close code takes it here, as `close_code`. The plan stops on `3` with the `incident` table, where it is On Hold. |
| `servicenow_reopen_fields` | `{ state = "16" }` | What is set when a closed incident is opened again: Analysis, on a stock Security Incident Response. |
| `servicenow_field_defaults` | `{}` | Set on every ticket that is created. A value for a choice field must be one the instance has, or ServiceNow leaves the field blank and says nothing. |
| `servicenow_note_field`, `servicenow_close_note_field` | `work_notes`, `close_notes` | Where an update, and the closing note, are written. |

`ticket-servicenow` closes a ticket with one update, and ServiceNow can refuse it in two ways:

- out loud, with a 403 and its own message: a business rule that stops the update does this, such
  as the stock one that keeps a security incident open while it has open response tasks, or one
  that refuses a move straight to closed from some states;
- without a word, with a 200 and the record as it was: a write rule on a field drops the change,
  or a business rule puts the field back. So `ticket-servicenow` reads the ticket's state in the
  answer, and counts a ticket as closed when it is no longer active or is in the state
  `servicenow_close_fields` sets, since a resolved ticket in the incident table is still active.

Either way nothing is broken: ServiceNow is waiting for a person. So the close is answered as any
other, a 200 with the ticket still `open`, and ServiceNow's message or the state the ticket was
kept in as `refused`. No run fails and no alert fires. What follows is `sync`'s to decide:

- it adds one work note to the ticket: the incident was closed in Microsoft Sentinel, what
  ServiceNow said, and the resolution the ticket would have been closed with;
- it writes a `held` row to `SocIncidents_CL` with the same reason, and the ledger keeps when the
  close was first held, so the ticket is told once however often the close is tried;
- the sweep asks again: after twenty minutes, then after longer and longer waits, up to four
  hours, for a week (`sweep` in the module's variables). So the ticket closes within a few hours
  of whatever held it open being done, and sooner if the incident changes or the dispatcher is
  run on it by hand. After the week it is left to whoever works the ticket.

Any other failure of the close, such as a 401 or a 500, is a fault: it is answered 502, the run
fails, and it is recorded like any other failure.

The severity field is set when a ticket is raised and never written again. When the incident's
severity changes in Microsoft Sentinel the ticket is given a work note that says so, and the field
stays as ServiceNow, or whoever works the ticket, has it.

The ticket of an Azure Monitor alert has no incident, and `intake` never closes it. When the alert
resolves, `intake` adds a note saying so and leaves the ticket open, and whoever works the ticket
closes it, once its cause is dealt with and whatever else holds it open is done.

A closed security incident is final. Its write rules refuse every change to a Closed or Cancelled
record, admin included, though a work note still lands. A table can also be set up to refuse the
write out loud, with a 403. Either way a closed ticket cannot follow its incident, and there are
two ways an incident comes to need it to: the incident is reopened in Microsoft Sentinel after its
ticket closed, or someone closes the ticket in ServiceNow while the incident is still open. The
second is found the next time the incident changes, when `sync` has a note for the ticket and the
ticket turns out to be closed. In both, `ticket-servicenow` asks ServiceNow to reopen the ticket,
and where ServiceNow keeps it closed, carries the incident on in a new ticket instead:

- the new ticket takes the closed one's title and severity, and its description begins "Continues
  SIR0010042", with a link and why the closed ticket was not reopened, before repeating what the
  closed one said; the note the request carried is its first work note;
- it is made in the same table with the fields every new ticket gets, and the same correlation id;
- the closed ticket is given a work note naming the new one, with a link;
- the incident is given a comment naming the new ticket and the one it carries on from;
- the ledger takes the new ticket, and the `noted` row says which happened: "Reopened. SIR0010050
  continues SIR0010042, which could not be reopened." for an incident that was reopened, and
  "The ticket was closed while the incident was still open. SIR0010050 continues SIR0010042,
  which could not be reopened." for a ticket someone closed.

On a table where a closed ticket can be reopened, such as the ordinary `incident` table, it is
reopened with `servicenow_reopen_fields`, and the row says so. A ticket is only ever carried on
for an incident that is open: a closed incident's closed ticket is left closed, and a note for it
is added as a work note.

Before it makes one, it looks for an open ticket with the correlation id, so a run asked twice
never makes two, and a lookup for the incident's ticket finds an open ticket before a closed one.

### What is checked before a ticket is changed

ServiceNow reads more in a query than a value. Tried against a developer instance in December
2026:

- `^` starts another condition, so an id ending `^ORcorrelation_idISNOTEMPTY` found every ticket
  that has a correlation id;
- a value that starts `javascript:` is run as a script, and its answer is what is searched for;
- `correlation_id=NULL` finds the tickets that have no correlation id;
- the search does not tell capital letters from small ones.

So `ticket-servicenow` never sends ServiceNow an id it has not checked, and never trusts a query
alone:

- A correlation id holds only letters, digits, full stops, underscores, colons and hyphens, is at
  most 100 characters, does not start `javascript:` and is not the word `null`. A ticket id is the
  32 characters of a record id, digits and the letters a to f. Anything else is answered 400,
  `CorrelationIdRefused` or `TicketIdRefused`, and nothing is sent. Intake makes the first check
  too, for an alert's id as much as a caller's.
- Before a note, a close or a reopen, the ticket is read by its id and the correlation id
  together, and both are compared in the answer. A ticket that does not carry the request's
  correlation id is answered 409, `TicketMismatch`, and nothing is changed. That covers a ticket
  that was deleted, and one the ticket identity can no longer read. So a caller can only ever
  change the tickets of its own correlation id, whatever ticket id it sends. The correlation id
  is compared without regard to capital letters, as ServiceNow's own search compares it: to
  ServiceNow `CHG-1` and `chg-1` are one id, so they are one id here.
- A lookup's answer is taken only when the ticket it names carries the correlation id asked for.
  Some instances leave out a part of a query they cannot use, without a word, and would answer
  with whatever ticket comes first.
- A ticket that is closed already is not closed again. The answer says closed, and the notes of
  whoever closed it stay as they wrote them: a second close would write over them.
- A note that holds ServiceNow's `[code]` tag has its square brackets made round. By default
  ServiceNow shows what sits between those tags as HTML, and a note names alerts and entities
  whose names an attacker can choose.

### The incident table

A destination can raise tickets in the ordinary `incident` table. Tried against the same instance:

- state 3 is On Hold there, not Closed, so the plan stops on a destination in `incident` that
  would close with the default;
- a move to Resolved, 6, with no resolution code is refused with a 403 by a data policy, so
  `close_fields` takes a `close_code` the instance has, such as `Solution provided`;
- a resolved ticket is still active, which is why a ticket counts as closed when it is in the
  state `close_fields` sets.

`just servicenow-choices incident` lists the states and close codes your instance has.

## 5. Prove it

`just e2e` does it for you: it raises a test incident, waits for its ticket, closes the incident,
waits for the ticket to close, and waits for the rows that record both. See
[Proving it works](../README.md#proving-it-works). `just servicenow-ticket <number>` then reads the
ticket from the instance, changing nothing, and says whether the ticket identity raised it.

By hand, let an analytics rule raise an incident, or create one in Microsoft Sentinel. Within a
minute or two:

- the incident has a comment with the ticket's number and a link to it;
- the ticket's `correlation_id` is the incident's resource name, its description links back to the
  incident, and `sys_created_by` is the ticket identity's object id;
- `SocIncidents_CL` has rows for the incident ending in `opened`, with the ticket's number.

`just incident-trace <number>` shows all of that for one incident: every Logic App run that carried
its correlation id, its comments and its rows.

One thing a first ticket does not show. `ticket-servicenow` looks for a ticket with the incident's
correlation id before it creates one, which is what stops a run that picks up a half-finished
attempt from raising a second ticket. That lookup is a query on `correlation_id`, and access
controls that hide the field from the user make it come back empty, without an error. Check that
the user's roles can read `correlation_id` on the table and filter on it. When the lookup does find
a ticket, the `opened` row says so: its detail begins "The ticket already existed for this
correlation id".

## Taking it away

The other way round from setting it up:

1. `just destroy soar` removes the Logic Apps and the ticket identity, so nothing can call the
   instance as that identity again.
2. `just destroy prerequisites` deletes the app registration.
3. `just servicenow-teardown` deals with the user `just servicenow-setup` made for the identity.
4. In the instance, delete the OIDC entity "Microsoft Sentinel ticket automation" and the OIDC
   provider configuration "Microsoft Entra ID (ticket automation)" (the names the setup script gives
   them unless told others). Other environments that raise tickets in the same instance use them
   too, so leave them while any does. A Personal Developer Instance can be reset instead.

The ticket identity is made with the SOAR stack and goes with it, so every build has a new one, and
every destroy leaves the user made for the last one behind. Such a user can sign nobody in, since
its identity is gone, but it is clutter, and it holds a role. `just servicenow-teardown` finds the
users setup made, by the names it gives them, asks Microsoft Entra ID which of their identities
still exist, and deactivates the users whose identity is gone:

```sh
just servicenow-teardown --dry-run   # what it would change, changing nothing
just servicenow-teardown             # deactivate them
just servicenow-teardown --delete    # or delete them, with their roles
```

It keeps a user whose identity still exists, such as another environment's, and always keeps this
environment's ticket identity while it exists. If Microsoft Entra ID gives anything but a clear
answer for an identity, it stops before touching that user. A deactivated user still shows on the
tickets it raised, as their opener; a deleted one no longer does, which is why deactivating is the
default. Running
`just servicenow-setup` again makes a deactivated user active again. It needs the same ServiceNow
sign-in as setup, and an Azure CLI sign-in that can read the tenant's service principals, which
any member of the tenant can.

## When it does not work

A refused call fails the run. The reason ServiceNow gave is in the `failed` row in `SocIncidents_CL`
and in a comment on the incident. ServiceNow's 401 says nothing about why, so the place to look is
its own log (System Logs > System Log > All).

| What you see | Why |
| --- | --- |
| 401, and nothing in the log about OIDC | The entity's `token_format` is not `jwt`. |
| 401, and the log says the `jti` claim is required, or that a duplicate JTI was found | JTI verification is on. |
| 401, and the log names the issuer or the audience | The app registration issues version 1 tokens, or the entity's `client_id` is not its application id. |
| 401, and the token is accepted but no user is found | No user has the ticket identity's object id as its user ID. If the identity was recreated, run the setup script again with the new object id. |
| A log line that names `kaa_wrapper_required` | A second validator that runs alongside the OIDC entity. It is not the cause: once the entity accepts the token, the call succeeds. |
| 403 | ServiceNow accepted the token and found the user, and the user's roles do not allow the call. |
| 409, `TicketMismatch` | The ticket the ledger names does not carry the incident's correlation id, as far as the ticket identity can read: it was deleted, its correlation id was changed by hand, or a rule now keeps it from the identity. |
| 502, and the message says the lookup answered with a ticket that does not carry the correlation id | The table has no `correlation_id` field the ticket identity can read, so every lookup would find the same stranger's ticket. Nothing is created until that is put right. |
| Microsoft Entra ID refuses to issue the token | The app registration has no service principal in this tenant, or `servicenow_audience` is not its `api://<application id>`. |
| You cannot open a security incident as `admin` | Security Incident Response keeps its records from platform administrators. Give your own account `sn_si.admin`, then sign out and in again. |

## Hardening

- By default any identity in the tenant can ask for a token for the audience, and ServiceNow admits
  only the object ids it has a user for. To close the first door as well, require assignment on the
  app registration's service principal and assign the ticket identity an app role on it.
- Use one app registration, and one ServiceNow user, for each environment, so a test instance never
  trusts production's identity.
