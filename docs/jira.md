# Connecting Jira

`ticket-jira`, the only Logic App that knows about Jira, calls a small Forge app on your Jira Cloud
site as a managed identity. The app validates the token Microsoft Entra ID signed before it opens,
comments on, closes or reopens an issue. Neither side stores a password, API token or shared key,
so there is nothing to rotate or leak.

Setup needs one app registration in Microsoft Entra ID, which Terraform creates from the stack's
prerequisites folder, and one Forge app. The app is in `apps/jira` in this repository. You deploy
it under your own Atlassian account and install it on your site.

## Authentication flow

Jira Cloud's own REST API authenticates with an API token or an OAuth client's secret, and either
would have to be stored in Azure and rotated. A Forge app runs inside Atlassian's platform and
acts in Jira as itself, so the only thing left to control is who can call the app. A managed
identity does that:

1. `ticket-jira` requests a token from Microsoft Entra ID for the audience, an app registration
   that represents the Forge app and has no other purpose.
2. It posts the request to the app's web trigger, with the token as a bearer token.
3. The app fetches the tenant's published signing keys and checks the token's signature, then its
   issuer, tenant, audience and lifetime, then that the caller's object id (the `oid` claim) is one
   it is configured to accept.
4. Only after those checks does it read the request. It performs the request in Jira as the app
   itself, with only the scopes `read:jira-work` and `write:jira-work`.

The identity is a user-assigned managed identity (`id-<short>-<loc>-<env>-001`), not the Logic
App's system-assigned identity, and each ticket system has its own. The app is configured with the
object id it accepts, and a system-assigned identity gets a new object id whenever the Logic App is
recreated. That would lock the Logic App out, and nobody would notice until a ticket failed. The
identity has no Azure roles.

By default, Forge does not authenticate callers of a web trigger. It offers a shared secret (HMAC)
check, which this app does not use, because a shared secret would have to be stored on both sides
and rotated, and this design stores no secrets. The web trigger's URL is therefore not a
credential, although there is no reason to publish it. A caller without a token the app accepts
gets only a rejection.

The app can reach one host outside Atlassian, `login.microsoftonline.com`, for the signing keys.
It caches the keys for an hour, and fetches them again when a token refers to a key it has not
seen, at most once a minute.

## Prerequisites

- A Jira Cloud site you administer, with a project to raise issues in. Team-managed and
  company-managed projects both work.
- An Atlassian account that can create a Forge app, and an API token for it, which `forge login`
  asks for.
- A Forge Developer Space for the app. Create one in the Atlassian developer console, or with
  `forge developer-spaces create <name>`. Creating it makes you its admin and its billing admin, and
  accepts the Atlassian Developer Terms. Forge bills only for usage above its free allowance, and
  the app deploys without payment details on the space.
- Node.js and the Forge CLI (`npm install --global @forge/cli`). The CLI needs Node.js 22.23.4 or
  later on 22, 24.22.1 or later on 24, or 26.12.1 or later.
- The Azure CLI, signed in as someone who can create an app registration, and the tools the stacks
  are applied with: Terraform, PowerShell 7 and LibreDevOpsHelpers (`just tools` lists them).

The order of the steps matters. The app needs the identity's object id, which exists only after the
stack is applied, and the stack needs the web trigger's URL, which exists only after the app is
installed. The app is therefore installed first and configured with its allowed caller last.

## 1. Create the audience

The app registration has no secret, no redirect URI and no permissions. It exists so that a token
can be issued for it. Terraform creates it from
[stacks/soar-jira/prerequisites](../stacks/soar-jira/prerequisites/README.md), with the same checks
and the same state account as the stacks:

```sh
just soar=jira apply prerequisites     # or: just soar=jira workspace=tst apply prerequisites

app_id=$(terraform -chdir=stacks/soar-jira/prerequisites output -raw application_client_id)
```

It is named `Jira inbound (<environment>)`, with one per environment, and is used for Jira only.
An audience is not shared between ticket systems and is never one of Microsoft's own. If you create
it manually, two settings are the usual mistakes:

- It needs a service principal. Until one exists, Microsoft Entra ID has nothing in the tenant to
  issue a token for, and every call fails.
- It should issue version 2 tokens. Their audience is the application id and their issuer is
  `https://login.microsoftonline.com/<tenant id>/v2.0`. The app also accepts a version 1 token for
  the same app registration, so this setting only keeps the audience configured the same way as
  any other.

Keep the application id, because it is the audience. The folder's `jira_audience` output is the
same id as `api://<application id>`, which is the form step 3 uses.

## 2. Deploy and install the app

Forge has three environments for an app: development (the default), staging and production.
Variables, deployments, installations and web trigger URLs each belong to one environment, so use
the same environment in every command. Use production for a site people work in, as the commands
here do.

```sh
cd apps/jira
npm ci
forge login
forge register soc-tickets
```

`npm ci` installs `@forge/api`, which is the only package the app runs with, and the development
packages a deploy needs to type-check the app. `forge register` asks which Developer Space the app
belongs to and asks you to accept the Atlassian Developer Terms. It then registers the app and
writes its id into `manifest.yml`, replacing the placeholder. The id is not a secret.

Set the tenant and the audience the app accepts, then deploy it:

```sh
tenant_id=$(az account show --query tenantId --output tsv)

forge variables set -e production ENTRA_TENANT_ID "$tenant_id"
forge variables set -e production ENTRA_AUDIENCE "$app_id"
forge lint
forge deploy -e production
```

`forge deploy` ends by reporting that the app is not eligible for
[Runs on Atlassian](https://developer.atlassian.com/platform/forge/runs-on-atlassian/). This is
expected. Runs on Atlassian is a badge for apps that keep data inside Atlassian, and this app has a
web trigger and reads signing keys from `login.microsoftonline.com`. The app deploys and runs
without it, and `forge eligibility -e production` lists the same two reasons.

Install it on your site, and create the web trigger's URL:

```sh
forge install -s example.atlassian.net -p Jira -e production
forge webtrigger create -f ticket -s example.atlassian.net -p Jira -e production
```

`forge install` shows the app's scopes and asks you to confirm them. `forge webtrigger create`
prints the URL, and `forge webtrigger list` shows it again. Keep it for the next step.

In a pipeline, the CLI signs in with `FORGE_EMAIL` and `FORGE_API_TOKEN`, and every command
accepts `--non-interactive`. Three commands then need their answers as options:

| Command | Option |
| --- | --- |
| Any command, once | `forge settings set usage-analytics false` (or `true`) first. Until it is set, a non-interactive command fails with `MISSING_INPUT`. |
| `forge register` | `--developer-space-id <id>`, with the id from `forge developer-spaces list`, and `--accept-terms`. |
| `forge install` | `--confirm-scopes`. |

The app now returns 503 `NotConfigured` to every caller, because no allowed caller is configured.
Step 4 does that.

## 3. Apply the SOAR stack

`stacks/soar-jira` needs three values from you, in a `.tfvars` file (ignored by git) or as
`TF_VAR_` environment variables. The audience is the `jira_audience` output from step 1:

```hcl
jira_web_trigger_url = "<the web trigger's URL>"
jira_audience        = "api://<application id>"
jira_project         = "SOC"
```

Apply it after the numbered stacks, with `just soar=jira apply soar` or with the deploy workflow and
`soar` set to `jira`. An environment has one SOAR stack at a time, because the SOAR stacks use the
same resource names. The apply creates the Jira ticket identity. Its object id is the value the app
is configured to accept:

```sh
terraform -chdir=stacks/soar-jira output -raw ticket_identity_principal_id
```

## 4. Set the allowed caller

```sh
object_id=$(terraform -chdir=stacks/soar-jira output -raw ticket_identity_principal_id)

cd apps/jira
forge variables set -e production ENTRA_ALLOWED_OBJECT_IDS "$object_id"
forge deploy -e production
```

A change to a variable has no effect until the app is deployed again, so the final `forge deploy`
is required.

Do this immediately after step 3. An incident raised in between fails to get its ticket, is recorded
as failed, and is picked up again once the app responds (see [Limitations](#limitations)).

## 5. Test it

First, call the app without a token. It should reject the call and say why:

```sh
curl --silent --include --request POST "<the web trigger's URL>"
```

The response is a 401 with the code `MissingToken`. A 503 with `NotConfigured` means one of the
three settings is missing, or the app has not been deployed since it was set.

Then run `just e2e`. It raises a test incident, waits for its issue, closes the incident, waits for
the issue to close, and waits for the rows that record both. See
[Testing a deployment](../README.md#testing-a-deployment).

To test manually, let an analytics rule raise an incident, or create one in Microsoft Sentinel.
Within a minute or two:

- the incident has a comment with the issue's key and a link to it;
- the issue's summary contains the incident's number and title, its description links back to the
  incident, and it has the label `sentinel-incident`;
- searching Jira for `socCorrelationId = "<the incident's resource name>"` finds it;
- `SocIncidents_CL` has rows for the incident ending in `opened`, with the issue's key.

`just incident-trace <number>` shows all of this for one incident: every Logic App run with its
correlation id, its comments and its rows.

A first ticket does not exercise the duplicate check. The app looks for an issue that already has
the incident's correlation id before it creates one, which stops a run that resumes a half-finished
attempt from raising a second issue. When the lookup does find one, the detail of the `opened` row
begins "The ticket already existed for this correlation id".

## Request handling

In this guide, "the Jira workflow" is the project's own workflow in Jira: the statuses an issue can
have and the transitions between them, which a Jira administrator sets in the project's settings.
It is not a Logic App.

| Asked to | What happens in Jira |
| --- | --- |
| `open` | The app searches the project for issues whose `socIncident` property has the correlation id. If it finds any, it creates nothing and returns the oldest that is still open or, if none is open, the oldest. Otherwise it creates an issue with the ticket's title as the summary (one line, 255 characters at most), a description built from the ticket, the priority mapped from the severity, the labels, and the correlation id, set as an issue property in the same request. If Jira does not accept that priority, the issue is raised without one (see [Limitations](#limitations)). |
| `note` | The note is added as a comment, regardless of the issue's status. With `carryOnIfClosed`, which `sync` sends while the incident is open, an issue that someone has closed is first handled as a `reopen` would handle it. |
| `close` | The issue is moved with one transition of the Jira workflow, then the resolution is added as a comment. An issue that is already closed is left unchanged, with no comment. If Jira does not allow the transition, the issue stays open and the response says why. |
| `reopen` | A closed issue is moved back with one transition of the Jira workflow, then the note is added as a comment. An issue that is already open is left unchanged, with no comment. If Jira does not allow the transition, the incident is continued in a new issue. |

- The correlation id is stored on the issue, as the issue property `socIncident` with one value,
  `correlationId`. The app's manifest asks Jira to index it, so the app can find the issue again
  and a person can search for it with `socCorrelationId = "<correlation id>"`.
- An issue that is not the incident's is not changed. `note`, `close` and `reopen` read the issue
  first and continue only if it has the request's correlation id, regardless of the issue id that
  was sent.
- An issue counts as closed when its status is in the Done category, regardless of what the status
  is called. To close, the app uses the first transition the Jira workflow offers into a status in
  that category, or the transition into `jira_close_status` when that is set. To reopen, it uses
  the first transition into the In Progress category or, if there is none, the To Do category, or
  the transition into `jira_reopen_status` when that is set.
- The transition comes first and the comment second. If the workflow rejects the transition, the
  issue is not left with a comment saying it was closed.
- A close Jira does not allow is a normal response, not a failure. The workflow may offer no
  transition to a closed status from the issue's current status, or Jira may reject the transition
  because of a validator, a field its screen requires, or a permission the app lacks (a 400, 403
  or 422 from Jira). The app returns 200 with the issue still `open` and the reason in `refused`,
  including the statuses the workflow does offer. `sync` adds one comment to the issue, saying the
  incident is closed and why the issue could not be, and writes a `held` row. The sweep retries
  later. No run fails and no alert fires. Set a status in `jira_close_status`, give the close a
  resolution with `jira_close_resolution`, or add the transition to the workflow, and the next
  retry closes the issue.
- A closed issue that the incident still needs is continued. An incident reopened in Microsoft
  Sentinel, or an issue someone closed in Jira while its incident was open, needs an open issue
  again. The app moves the closed issue back and comments why. If the workflow offers no
  transition back, or Jira rejects it, the app raises a new issue in the same project. The new
  issue has the closed issue's summary and priority, the same labels and the same correlation id.
  Its description identifies the closed issue, links to it, gives the reason it was not reopened
  and repeats the closed issue's description. The closed issue gets a comment pointing to the new
  one, the note is added to the new one, and the response identifies the issue it continues
  (`continues`). Before creating a new issue, the app looks for an open issue that already has the
  correlation id, so a repeated request does not create a second one. From a description, the app
  copies the text, headings, lists, links and plain emphasis. Anything else, such as an attachment
  or a mention, is copied as its text only. A copy Jira does not accept is left out, so the new
  issue is raised either way.
- Descriptions and comments are in Atlassian Document Format. A description contains the summary,
  the facts that have a value, each section under its own heading, and a link to its source (the
  incident or the alert). It is truncated at 30,000 characters, below Jira's limit, with a line
  that says so. The link is never truncated.

## Settings

In `stacks/soar-jira`:

| Variable | Default | What it is |
| --- | --- | --- |
| `jira_web_trigger_url` | None, required | The web trigger's URL. |
| `jira_audience` | None, required | The audience `ticket-jira` requests a token for from Microsoft Entra ID: `api://<application id>`. |
| `jira_project` | None, required | The key of the project issues are raised in. |
| `jira_issue_type` | `Task` | The issue type, by name. |
| `jira_priority_map` | High `High`, Medium `Medium`, Low `Low`, Informational `Lowest` | The priority, by name, for each Microsoft Sentinel severity. A severity that is not listed sets no priority, and Jira gives the issue its default. |
| `jira_labels` | `["sentinel-incident"]` | Labels set on every issue. A Jira label cannot contain a space. |
| `jira_close_status` | `""` | The status an issue is moved to when its incident is closed. Empty means the first transition the Jira workflow offers into a status in the Done category. |
| `jira_reopen_status` | `""` | The status a closed issue is moved to when its incident is reopened. Empty means the first transition into a status in the In Progress category or, if there is none, a To Do one. |
| `jira_close_resolution` | `""` | A resolution, by name, sent with the close. Set it only for a Jira workflow whose close transition requires one. |

The project, issue type, priorities, labels, statuses and resolution are sent to the app with each
request, so changing one is a Terraform change, not a new version of the app.

In the app, set with `forge variables set` and then `forge deploy`:

| Variable | What it is |
| --- | --- |
| `ENTRA_TENANT_ID` | The tenant whose tokens are accepted, as a tenant id. |
| `ENTRA_AUDIENCE` | The audience a token must be issued for, which is the application id from step 1. `api://<application id>` identifies the same app registration, and setting either form accepts both. Separate several audiences with commas. |
| `ENTRA_ALLOWED_OBJECT_IDS` | The object id of each managed identity allowed to call the app, separated by commas. A valid token from any other identity is rejected. |
| `JIRA_ALLOWED_PROJECTS` | Optional. Project keys separated by commas. When it is set, the app works only in those projects. |

None of them is a secret, so none needs `--encrypt`. Until the first three are set, the app returns
503 `NotConfigured` to every caller.

## Troubleshooting

A rejected call fails the run. `ticket-jira` returns 502 `TicketFailed` to its caller. The message
starts with the action that failed and the status it received, such as
`HTTP_-_Ask_once failed (403):`, followed by the app's response. The reason is therefore in the run
history, in the `failed` row in `SocIncidents_CL` and in a comment on the incident.

The app's own log has a line for every request. The line has the operation, the correlation id, the
issue and the caller's object id, and whether the issue was reopened, continued or kept open by
Jira, or it has the rejection and its reason. The log never contains a token.

```sh
forge logs -e production
```

| What the app answers | Why, and what to do |
| --- | --- |
| 503 `NotConfigured` | `ENTRA_TENANT_ID`, `ENTRA_AUDIENCE` or `ENTRA_ALLOWED_OBJECT_IDS` is missing or malformed, or `JIRA_ALLOWED_PROJECTS` is not a list of project keys. The caller gets no more detail than that, and the app's log identifies the setting. Set it and deploy again. |
| 503 `KeysUnavailable` | The app could not read the tenant's signing keys from `login.microsoftonline.com`, so it cannot check any token. It tries again after a minute. |
| 401 `MissingToken` | The request had no bearer token. The caller is not `ticket-jira`. |
| 401 `InvalidToken` | The message says which check failed. "Issued for a different audience": `jira_audience` and `ENTRA_AUDIENCE` do not refer to the same app registration. "Not issued by this tenant", or "signed with a key this tenant does not have": `ENTRA_TENANT_ID` is not the tenant the Logic App is in. |
| 403 `CallerNotAllowed` | The token is valid, but the identity's object id is not in `ENTRA_ALLOWED_OBJECT_IDS`. Step 4 was missed, or the identity was recreated and has a new object id. Set it and deploy again. |
| 403 `ProjectNotAllowed` | `JIRA_ALLOWED_PROJECTS` is set and does not include `jira_project`, or the issue has since been moved to a project outside the list. |
| 400 `InvalidRequest` | The request is invalid, and the message says which part: `jira_project` is not a project key, or a note, close or reopen was sent without the issue's id. |
| 404 `TicketNotFound` | Jira has no such issue, or the app cannot see it. It was deleted, or its project or security level hides it from the app. |
| 409 `TicketMismatch` | The issue does not have this incident's correlation id, so the app left it unchanged. The ledger's ticket id points at an issue the app did not open for this incident. |
| 502 `JiraFailed` | Jira rejected any other call, or could not be reached. The message includes Jira's status and its reason, such as a field that is not on the issue type's create screen or an issue type the project does not have. |
| 500 `Unexpected` | A fault in the app. The caller is told only that, and the app's log has the detail. |
| 405 `MethodNotAllowed` | The request was not a POST. |

`ticket-jira` passes three of these to its caller unchanged, with the app's code and message: 400
`InvalidRequest`, 404 `TicketNotFound` and 409 `TicketMismatch`. Each is an error in the caller's
request, so that run of `ticket-jira` ends Succeeded. Everything else in the table is a fault in
the deployment or an outage. For those, `ticket-jira` returns 502 `TicketFailed` to its caller,
with the app's status and message in its own message, and its run fails.

A transition that Jira does not allow is none of these. A close returns the issue open and the
reason, and a reopen returns the issue that continues the incident. An app older than 1.1.0 returns
a 409 for them instead (`NoTransition`, `TicketNotClosed` or `TicketNotReopened`), which this
`ticket-jira` treats as a fault and returns as 502. An app older than 1.1.1 raises no issue in a
project that does not accept a priority. When you update the SOAR, deploy the app again as well,
with `forge deploy -e production` from `apps/jira`, as in step 2.

One failure does not reach the app:

| What you see | Why |
| --- | --- |
| Microsoft Entra ID refuses to issue the token | The app registration has no service principal in this tenant, or `jira_audience` is not its `api://<application id>`. |

## Limitations

- An open is not retried immediately. Jira's search lags behind a new issue by a moment, so a
  retry made straight after an open whose response was lost could find nothing and create a second
  issue. Neither `ticket-jira` nor the responder that calls it repeats a failed open. The
  dispatcher picks the incident up again once its claim is stale (`claim_stale_minutes`, 15 by
  default), or the sweep does (`sweep.grace_minutes`, 20 by default), and by then the search has
  caught up. The same applies to any other request that can create an issue. A reopen, and a note
  sent with `carryOnIfClosed`, are also sent once. A plain `note` and a `close` are safe to repeat,
  so `ticket-jira` tries each three times, ten seconds apart, and `sync` calls `ticket-jira` once.
  Nothing picks an alert up again for intake, so for the open of an alert's ticket intake retries
  itself, twice more and ten minutes apart, which is long after the search has caught up.
- The app sets six fields on a new issue: project, issue type, summary, description, priority and
  labels. If a project's issue type requires another field at creation, Jira rejects the create,
  and its message names the field.
- A priority that Jira does not accept is left off. A team-managed project has no Priority field
  on an issue type until someone adds it, and a priority scheme may not have the name a severity
  is mapped to. Jira rejects the whole issue in that case, so the app retries once without a
  priority. The issue is raised with Jira's default priority or none, and the app's log records it
  (`forge logs`). To get priorities in such a project, add the Priority field to the issue type,
  or use the site's own priority names in `jira_priority_map`.
- One transition closes an issue and one reopens it. If a Jira workflow needs two transitions to get
  from the issue's current status to a closed status, the app cannot close the issue. The issue is
  held open, and the response lists the statuses the workflow offers from there.
- An issue that Jira does not reopen is continued in a new one, as a closed ServiceNow security
  incident is. To have the same issue reopened instead, give the workflow a transition out of its
  closed statuses, or set the status in `jira_reopen_status`.
- The app looks for an issue among the first 50 that have the incident's correlation id. An
  incident has one issue, plus one more each time a closed issue could not be reopened.
- Priority is set once, from the incident's severity when the issue is raised, and is not written
  again. A later change of severity is a comment.
- A resolution matters only where a transition requires one. Team-managed and company-managed
  projects both work without `jira_close_resolution`, unless the workflow's close transition has a
  screen that requires a resolution. Do not set it for any other workflow. Jira rejects a
  resolution on a transition whose screen does not have the field (400, "Field 'resolution' cannot
  be set. It is not on the appropriate screen, or unknown."), so every close is held and every
  issue stays open.
- A national cloud signs tokens from a different host. The app reads its keys from
  `login.microsoftonline.com`. For another cloud, add its host to the manifest's list of addresses
  the app can reach and to `src/auth.ts`.

## Hardening

- Set `JIRA_ALLOWED_PROJECTS` to the project the tickets go to. Without it, the app works in any
  project a request specifies.
- By default, any identity in the tenant can request a token for the audience, and the app accepts
  only the object ids it has been given. To restrict token requests as well, require assignment on
  the app registration's service principal and assign the ticket identity an app role on it.
- Use one app registration, one Forge environment and one installation for each of your
  environments, so a test site does not trust production's identity.
- The web trigger's URL is not a credential, but there is still no reason to publish it.

## Cost

Forge bills each app for its usage above a free monthly allowance. The figures below are from
Atlassian's
[Forge platform pricing](https://developer.atlassian.com/platform/forge/forge-platform-pricing/)
page as it read in November 2026, in US dollars. Check the page for the current figures.

| Billed item | Free each month | Price above that | Used by this app |
| --- | --- | --- | --- |
| Function run time | 200,000 GB-seconds | $0.000025 per GB-second | Yes. A function runs with 0.5 GB of memory, so one second of run time is 0.5 GB-seconds |
| Log writes | 1 GB | $1.005 per GB | Yes. The app writes one line for each request |
| Key-Value Store, SQL, Object Store, containers and LLM | Varies | Varies | No. The app stores nothing |

Run time is billed and the number of calls is not. Each app has its own allowance, and a private
app is priced the same as a Marketplace app.

One test deployment made 109 ticket requests for 40 tickets (incidents, alerts and intake requests).
The `ticket-jira` runs that made them took 371 seconds in total. That time includes the token
request and the network, so the app used at most 186 GB-seconds. On those figures:

| Measure | Estimate |
| --- | --- |
| Requests for each ticket | About 2.7: one to open, one to close, and one for each change that is noted |
| Run time for each ticket | At most 5 GB-seconds |
| Tickets a month inside the free allowance | About 40,000 |
| Cost of each ticket above the allowance | About $0.0001 |

Atlassian's pricing page says a Developer Space needs billing details to continue using Forge,
including for an app that stays inside the allowance. The app in the test deployment was deployed
and ran without them.

## Teardown

1. `just soar=jira destroy soar` (or `destroy all`) removes the Logic Apps and the ticket identity.
   After that the app accepts no caller, because the only object id it accepts no longer exists.
2. `just soar=jira destroy prerequisites` deletes the app registration.
3. Delete the web trigger's URL and uninstall the app from the site, from `apps/jira`:

   ```sh
   forge webtrigger list --site <your-site>.atlassian.net --product Jira --environment production
   forge webtrigger delete --webtriggerId <the ID listed> \
     --site <your-site>.atlassian.net --product Jira --environment production
   forge uninstall --site <your-site>.atlassian.net --product Jira --environment production
   forge install list        # should report that the app is not installed anywhere
   ```

4. Delete the app itself in the Atlassian developer console. The Forge CLI has no command for it.
   To keep the app registered for a later deployment instead, remove its settings:

   ```sh
   for key in ENTRA_TENANT_ID ENTRA_AUDIENCE ENTRA_ALLOWED_OBJECT_IDS JIRA_ALLOWED_PROJECTS; do
     forge variables unset "$key" --environment production
   done
   ```

None of these steps changes the issues, which stay, with their correlation ids.

## Developing the app

The app is TypeScript. Its tests run on your own machine, with no Forge account and no network
calls once its packages are installed:

```sh
cd apps/jira
npm ci
npm test
```

`npm test` compiles the app and its tests with `tsc`, then runs the tests. A type error fails it.
[apps/jira/README.md](../apps/jira/README.md#typescript) describes how the app is compiled.

After a change, run `forge lint` and `forge deploy -e production` to release it. `forge deploy`
compiles and type-checks the app again with the Forge CLI's own TypeScript, so a type error stops
the deploy. `just bundle-app` runs that compile step on its own, with no sign-in and nothing
uploaded, so you can check a change before you deploy it. A change to the app's scopes or the addresses it can reach creates a new major version,
which a site picks up with `forge install --upgrade`.
