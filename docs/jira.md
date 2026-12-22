# Connecting Jira

`ticket-jira`, the one Logic App that knows Jira, calls a small Forge app on your Jira Cloud site as
a managed identity. The app checks the token Microsoft Entra ID signed, and only then opens, notes,
closes or reopens an issue. No password, API token or shared key is stored on either side, so there
is nothing to rotate and nothing to leak.

Setting that up takes one app registration in Microsoft Entra ID, which Terraform makes from the
stack's prerequisites folder, and one Forge app. The app is in `apps/jira` in this repository: you
deploy it under your own Atlassian account and install it on your site.

## How the sign-in works

Jira Cloud's own REST API takes an API token or an OAuth client's secret, and either would have to
be stored in Azure and rotated. A Forge app runs inside Atlassian's platform and works in Jira as
itself, so the only question left is who may call the app. That is answered with a managed identity:

1. `ticket-jira` asks Microsoft Entra ID for a token for the audience: an app registration that
   stands for the Forge app and does nothing else.
2. It posts the request to the app's web trigger, with the token as a bearer token.
3. The app fetches the tenant's published signing keys and checks the token's signature, then its
   issuer, tenant, audience and lifetime, then that the caller's object id (the `oid` claim) is one
   it has been told to answer.
4. Only then does it read the request. It carries it out in Jira as the app itself, with the scopes
   `read:jira-work` and `write:jira-work` and nothing more.

The identity is a user-assigned managed identity (`id-<short>-<loc>-<env>-001`), not the Logic App's
own, and each ticket system has one of its own. The app is told which object id to answer, and a
Logic App's own identity gets a new object id whenever the Logic App is recreated, which would lock
it out without anyone noticing until a ticket failed. The identity holds no Azure role at all.

By default Forge signs nobody in to a web trigger. It offers a shared secret (HMAC) check, and this
app does not use it: a shared secret would have to be stored on both sides and rotated, and this
design stores none. The web trigger's URL is therefore not a credential, though there is no reason
to publish it. Without a token the app accepts, a caller gets a refusal and nothing else.

The app may reach one address outside Atlassian: `login.microsoftonline.com`, for the signing keys.
It keeps them for an hour, and reads them again when a token names a key it has not seen, at most
once a minute.

## What you need

- A Jira Cloud site you administer, with a project to raise issues in. Team-managed and
  company-managed projects both work.
- An Atlassian account that can create a Forge app, and an API token for it, which `forge login`
  asks for.
- Node.js and the Forge CLI (`npm install --global @forge/cli`). The CLI needs Node.js 22.23.4 or
  later on 22, 24.22.1 or later on 24, or 26.12.1 or later.
- The Azure CLI, signed in as someone who may create an app registration, and what the stacks are
  applied with: Terraform, PowerShell 7 and LibreDevOpsHelpers (`just tools` lists them).

The steps come in this order for a reason. The app needs the identity's object id, which exists only
once the stack is applied, and the stack needs the web trigger's URL, which exists only once the app
is installed. So the app is installed first and told who may call it last.

## 1. Create the audience

The app registration has no secret, no redirect address and no permissions. It exists so that a
token can be issued for it. Terraform makes it, from
[stacks/soar-jira/prerequisites](../stacks/soar-jira/prerequisites/README.md), with the same checks
and the same state account as the stacks:

```sh
just soar=jira apply prerequisites     # or: just soar=jira workspace=tst apply prerequisites

app_id=$(terraform -chdir=stacks/soar-jira/prerequisites output -raw application_client_id)
```

It is named `Jira inbound (<environment>)`, one per environment and for Jira alone: an audience is
never shared between ticket systems, and never one of Microsoft's own. Two of its settings are what
most often goes wrong by hand:

- **The service principal.** Until it exists, Microsoft Entra ID has nothing in the tenant to issue
  a token for, and every call stops.
- **Version 2 tokens.** They carry the application id as their audience and
  `https://login.microsoftonline.com/<tenant id>/v2.0` as their issuer. The app accepts a version 1
  token for the same app registration as well, so this is there to make the audience the same way
  as any other.

Keep the application id: it is the audience. The folder's `jira_audience` output is the same id as
`api://<application id>`, which is the form step 3 takes.

## 2. Deploy and install the app

Forge keeps three environments for an app: development (the default), staging and production.
Variables, deployments, installations and web trigger URLs each belong to one environment, so name
the same one in every command. Use production for a site people work in, as the commands here do.

```sh
cd apps/jira
npm ci
forge login
forge register soc-tickets
```

`npm ci` installs the app's one dependency, `@forge/api`. `forge register` registers the app under
your account and writes its id into `manifest.yml`, in place of the placeholder. The id is not a
secret.

Tell the app which tenant and which audience to accept, then deploy it:

```sh
tenant_id=$(az account show --query tenantId --output tsv)

forge variables set -e production ENTRA_TENANT_ID "$tenant_id"
forge variables set -e production ENTRA_AUDIENCE "$app_id"
forge lint
forge deploy -e production
```

Install it on your site, and ask for the web trigger's URL:

```sh
forge install -s example.atlassian.net -p Jira -e production
forge webtrigger create -f ticket -s example.atlassian.net -p Jira -e production
```

`forge install` shows the app's scopes and asks you to confirm them. `forge webtrigger create`
prints the URL, and `forge webtrigger list` shows it again. Keep it for the next step.

In a pipeline, the CLI signs in from `FORGE_EMAIL` and `FORGE_API_TOKEN`, and `forge deploy` and
`forge install` take `--non-interactive` (with `--confirm-scopes` on the install).

The app now answers every caller 503 `NotConfigured`, because it has not been told who may call it.
That is step 4.

## 3. Apply the SOAR stack

`stacks/soar-jira` needs three values from you, in a `.tfvars` file (git ignores those) or as
`TF_VAR_` environment variables. The audience is step 1's `jira_audience` output:

```hcl
jira_web_trigger_url = "<the web trigger's URL>"
jira_audience        = "api://<application id>"
jira_project         = "SOC"
```

Apply it after the numbered stacks, with `just soar=jira apply soar` or the deploy workflow with
`soar` set to `jira`. An environment has one SOAR stack at a time: the SOAR stacks give their
resources the same names. Applying it creates the Jira ticket identity. Its object id is the value
the app is told to answer:

```sh
terraform -chdir=stacks/soar-jira output -raw ticket_identity_principal_id
```

## 4. Tell the app who may call

```sh
object_id=$(terraform -chdir=stacks/soar-jira output -raw ticket_identity_principal_id)

cd apps/jira
forge variables set -e production ENTRA_ALLOWED_OBJECT_IDS "$object_id"
forge deploy -e production
```

A change to a variable does nothing until the app is deployed again, so the last line matters as
much as the one before it.

Do this straight after step 3. An incident raised in between fails to get its ticket, is recorded
as failed, and is picked up again once the app answers (see Limits).

## 5. Prove it

First, without a token. The app should refuse, and say why:

```sh
curl --silent --include --request POST "<the web trigger's URL>"
```

The answer is 401 with the code `MissingToken`. A 503 with `NotConfigured` means one of the three
settings is missing or the app has not been deployed since it was set.

Then `just e2e` raises a test incident, waits for its issue, closes the incident, waits for the
issue to close, and waits for the rows that record both: see
[Proving it works](../README.md#proving-it-works). By hand, let an analytics rule raise an incident,
or create one in Microsoft Sentinel. Within a minute or two:

- the incident has a comment with the issue's key and a link to it;
- the issue's summary carries the incident's number and title, its description links back to the
  incident, and it has the label `sentinel-incident`;
- searching Jira for `socCorrelationId = "<the incident's resource name>"` finds it;
- `SocIncidents_CL` has rows for the incident ending in `opened`, with the issue's key.

`just incident-trace <number>` shows all of that for one incident: every Logic App run that carried
its correlation id, its comments and its rows.

One thing a first ticket does not show. The app looks for an issue that already carries the
incident's correlation id before it creates one, which is what stops a run that picks up a
half-finished attempt from raising a second issue. When the lookup does find one, the `opened` row
says so: its detail begins "The ticket already existed for this correlation id".

## What the app does with each request

| Asked to | What happens in Jira |
| --- | --- |
| `open` | The project is searched for the issues whose `socIncident` property carries the correlation id. If there is one, the app answers with it and creates nothing: the oldest that is still open, or with none open, the oldest. Otherwise it creates an issue: the ticket's title as the summary (one line, 255 characters at most), a description built from the ticket, the priority mapped from the severity, the labels, and the correlation id, set as an issue property in the same request. When Jira will not set that priority, the issue is raised without one (see Limits). |
| `note` | The note is added as a comment, whatever state the issue is in. With `carryOnIfClosed`, which `sync` sends while the incident is open, an issue someone has closed is brought back first, as a reopen brings one back. |
| `close` | The issue is moved with one workflow transition, then the resolution is added as a comment. An issue that is already closed is left as it is, with no comment. A move Jira will not make leaves the issue open, and the answer says why. |
| `reopen` | A closed issue is moved back with one workflow transition, then the note is added as a comment. An issue that is already open is left as it is, with no comment. A move Jira will not make carries the incident on in a new issue. |

- **The correlation id is on the issue.** It is the issue property `socIncident`, with one value,
  `correlationId`. The app's manifest asks Jira to index it, which is what lets the app find the
  issue again and lets a person search for it: `socCorrelationId = "<correlation id>"`.
- **An issue that is not the incident's is never touched.** `note`, `close` and `reopen` read the
  issue first and go on only if it carries the request's correlation id, whatever issue id was sent.
- **Closed means the Done category.** An issue counts as closed when its status is in the Done
  category, whatever the status is called. To close, the app takes the first transition the workflow
  offers into a status in that category, or the one into `jira_close_status` when that is set. To
  reopen, it takes the first into the In Progress category, failing that the To Do category, or the
  one into `jira_reopen_status`.
- **The move comes first and the comment second.** If the workflow refuses the move, the issue is
  not left with a comment saying it was closed.
- **A close Jira will not make is an answer, not a failure.** The workflow may offer no transition
  to a closed status from where the issue stands, or Jira may refuse the transition: a validator, a
  field its screen requires, or a permission the app lacks (a 400, 403 or 422 from Jira). The app
  answers 200 with the issue still `open` and the reason in `refused`, naming the statuses the
  workflow does offer. `sync` adds one comment to the issue saying the incident is closed and why
  the issue could not be, writes a `held` row, and the sweep asks again later; nothing fails and
  no alert fires. Name a status in `jira_close_status`, give the close a resolution with
  `jira_close_resolution`, or add the transition to the workflow, and the next try closes it.
- **A closed issue the incident still needs is carried on.** An incident reopened in Microsoft
  Sentinel, or an issue someone closed in Jira while its incident was open, needs an open issue
  again. The app moves the closed issue back, and comments why. Where the workflow offers no way
  back, or Jira refuses it, the app raises a new issue in the same project: the closed issue's
  summary and priority, a description that names the closed issue, links to it, says why it was
  not reopened and repeats what it said, the same labels and the same correlation id. The closed
  issue is given a comment pointing to the new one, the note lands on the new one, and the answer
  names the issue it continues (`continues`). Before it creates one it looks for an open issue
  that already carries the correlation id, so asking twice never makes two. Of a description it
  copies the text, headings, lists, links and plain emphasis; anything else, such as an attachment
  or a mention, is copied as its text alone, and a copy Jira will not accept is left out, so the
  new issue is raised either way.
- **Descriptions and comments are Atlassian Document Format.** A description holds the summary, the
  facts that have a value, each section under its own heading, and a link to its source, the incident or the alert. It
  is cut at 30,000 characters, short of Jira's limit, with a line saying so, and the link is never
  the part that is cut.

## Settings

In `stacks/soar-jira`:

| Variable | Default | What it is |
| --- | --- | --- |
| `jira_web_trigger_url` | none: it must be given | The web trigger's URL. |
| `jira_audience` | none: it must be given | What `ticket-jira` asks Microsoft Entra ID for a token for: `api://<application id>`. |
| `jira_project` | none: it must be given | The key of the project issues are raised in. |
| `jira_issue_type` | `Task` | The issue type, by name. |
| `jira_priority_map` | High `High`, Medium `Medium`, Low `Low`, Informational `Lowest` | The priority, by name, for each Microsoft Sentinel severity. A severity that is not listed sets none, and Jira gives the issue its default. |
| `jira_labels` | `["sentinel-incident"]` | Labels set on every issue. A Jira label holds no space. |
| `jira_close_status` | `""` | The status an issue is moved to when its incident is closed. Empty means the first transition the workflow offers into a status in the Done category. |
| `jira_reopen_status` | `""` | The status a closed issue is moved to when its incident is opened again. Empty means the first transition into a status in the In Progress category, or failing that a To Do one. |
| `jira_close_resolution` | `""` | A resolution, by name, sent with the close. Set it only for a workflow whose close transition asks for one. |

The project, the issue type, the priorities, the labels, the statuses and the resolution travel to
the app with each request, so changing one is a Terraform change and never a new version of the app.

In the app, set with `forge variables set` and followed by `forge deploy`:

| Variable | What it is |
| --- | --- |
| `ENTRA_TENANT_ID` | The tenant whose tokens are accepted: a tenant id. |
| `ENTRA_AUDIENCE` | The audience a token must be issued for: the application id from step 1. `api://<application id>` names the same app registration, and giving either accepts both. Several are separated by commas. |
| `ENTRA_ALLOWED_OBJECT_IDS` | The object id of each managed identity allowed to call, separated by commas. A good token from any other identity is refused. |
| `JIRA_ALLOWED_PROJECTS` | Optional. Project keys separated by commas. When it is set, the app works in those projects and no others. |

None of them is a secret, so none needs `--encrypt`. Until the first three are set, the app answers
every caller 503 `NotConfigured`.

## When it does not work

A refused call fails the run. `ticket-jira` answers its caller 502 `TicketFailed`, with a message
that starts with the action that failed and the status it got, such as
`HTTP_-_Ask_once failed (403):`, followed by what the app said. So the reason is in the run
history, in the `failed` row in `SocIncidents_CL` and in a comment on the incident. The app's own
log has a line for every request: the operation, the correlation id, the issue and the caller's
object id, and whether the issue was reopened, carried on or kept open by Jira; or the refusal and
its reason. It never holds a token.

```sh
forge logs -e production
```

| What the app answers | Why, and what to do |
| --- | --- |
| 503 `NotConfigured` | `ENTRA_TENANT_ID`, `ENTRA_AUDIENCE` or `ENTRA_ALLOWED_OBJECT_IDS` is missing or malformed, or `JIRA_ALLOWED_PROJECTS` is not a list of project keys. The caller is told no more than that, and the app's log names the setting. Set it and deploy again. |
| 503 `KeysUnavailable` | The app could not read the tenant's signing keys from `login.microsoftonline.com`, so it can check no token. It tries again after a minute. |
| 401 `MissingToken` | The request carried no bearer token. The caller is not `ticket-jira`. |
| 401 `InvalidToken` | The message says which check failed. "Issued for a different audience": `jira_audience` and `ENTRA_AUDIENCE` do not name the same app registration. "Not issued by this tenant", or "signed with a key this tenant does not have": `ENTRA_TENANT_ID` is not the tenant the Logic App is in. |
| 403 `CallerNotAllowed` | The token is good, and the identity's object id is not in `ENTRA_ALLOWED_OBJECT_IDS`. Step 4 was missed, or the identity was recreated and has a new object id. Set it and deploy again. |
| 403 `ProjectNotAllowed` | `JIRA_ALLOWED_PROJECTS` is set and does not hold `jira_project`, or the issue has since been moved to a project outside the list. |
| 400 `InvalidRequest` | The request is not one the app answers, and the message names the part: `jira_project` is not a project key, or a note, close or reopen came without the issue's id. |
| 404 `TicketNotFound` | Jira has no such issue, or the app may not see it: the issue was deleted, or its project or security level keeps the app out. |
| 409 `TicketMismatch` | The issue does not carry this incident's correlation id, so the app left it alone. The ledger's ticket id points at an issue the app did not open for this incident. |
| 502 `JiraFailed` | Jira refused any other call or could not be reached. The message carries Jira's status and its reason, such as a field that is not on the issue type's create screen or an issue type the project does not have. |
| 500 `Unexpected` | A fault in the app. The caller is told only that, and the app's log has the detail. |
| 405 `MethodNotAllowed` | Something other than a POST. |

`ticket-jira` gives its caller three of these as they are, with the app's code and sentence: 400
`InvalidRequest`, 404 `TicketNotFound` and 409 `TicketMismatch`. Each is a request the caller got
wrong, so that run of `ticket-jira` ends Succeeded. Everything else in the table is a fault of the
deployment or an outage, and `ticket-jira` answers its caller 502 `TicketFailed` with the app's
status and words in the message, and its run fails.

A move Jira would not make is none of these: a close is answered with the issue open and why, and
a reopen with the issue that carries the incident on. An app older than 1.1.0 answers them with a
409 instead (`NoTransition`, `TicketNotClosed` or `TicketNotReopened`), which this `ticket-jira`
treats as a fault and answers 502, and one older than 1.1.1 raises no issue at all in a project
that will not take a priority. So when the SOAR is updated, deploy the app again as well:
`forge deploy -e production` from `apps/jira`, as in step 2.

And one the app never sees:

| What you see | Why |
| --- | --- |
| Microsoft Entra ID refuses to issue the token | The app registration has no service principal in this tenant, or `jira_audience` is not its `api://<application id>`. |

## Limits

- **An open is never tried again at once.** Jira's search trails a new issue by a moment, so a
  second try made straight after a first whose answer was lost could find nothing and create a
  second issue. Neither `ticket-jira` nor the responder that calls it repeats a failed open. The
  incident is picked up again by the dispatcher once its claim has gone quiet
  (`claim_stale_minutes`, 15 by default) or by the sweep (`sweep.grace_minutes`, 20 by default), and
  by then the search has caught up. The same holds for anything else that may create an issue: a
  reopen, and a note sent with `carryOnIfClosed`, are asked once too. A plain `note` and a `close`
  are safe to repeat, so `ticket-jira` tries each three times, ten seconds apart; `sync` asks
  `ticket-jira` once. Intake
  has nothing to pick an alert up again, so for the open of an alert's ticket it asks again itself,
  twice more and ten minutes apart, which is long after the search has caught up.
- **The app sets six fields on a new issue:** project, issue type, summary, description, priority
  and labels. A project whose issue type insists on another field at creation refuses the create,
  and Jira's message names the field.
- **A priority Jira will not set is left off.** A team-managed project has no Priority on an issue
  type until someone adds the field to it, and a priority scheme may not have the name a severity
  is mapped to. Jira refuses the whole issue for that, so the app asks once more without a priority,
  the issue is raised with Jira's default or none, and the app's log says so (`forge logs`). To
  have priorities there, add the Priority field to the issue type, or name the site's own
  priorities in `jira_priority_map`.
- **One transition closes, one reopens.** A workflow that needs two moves to get from where an issue
  stands to a closed status cannot be closed by the app: the issue is held open, and the answer
  lists the statuses the workflow offers from there.
- **An issue Jira will not reopen is carried on in a new one,** as a closed ServiceNow security
  incident is. To have the same issue reopened instead, give the workflow a transition out of its
  closed statuses, or name the status in `jira_reopen_status`.
- **An issue is looked for among the first 50 that carry the incident's correlation id.** An
  incident has one issue, and one more each time a closed one could not be reopened.
- **Priority is set once.** An issue's priority is set from the incident's severity when the issue
  is raised and not written again. A later change of severity is a comment.
- **The resolution matters only where a transition asks for one.** Team-managed and company-managed
  projects both work without `jira_close_resolution`, unless the workflow's close transition has a
  screen that requires a resolution.
- **A national cloud signs tokens from a different host.** The app reads its keys from
  `login.microsoftonline.com`. Another cloud needs its own host in the manifest's list of addresses
  the app may reach and in `src/auth.js`.

## Hardening

- Set `JIRA_ALLOWED_PROJECTS` to the project the tickets go to. Without it the app works in any
  project a request names.
- By default any identity in the tenant can ask for a token for the audience, and the app admits
  only the object ids it has been given. To close the first door as well, require assignment on the
  app registration's service principal and assign the ticket identity an app role on it.
- Use one app registration, one Forge environment and one installation for each environment of
  yours, so a test site never trusts production's identity.
- The web trigger's URL is not a credential, and there is still no reason to publish it.

## Taking it away

1. `just soar=jira destroy soar` (or `destroy all`) removes the Logic Apps and the ticket identity.
   From then on the app answers nobody: the one object id it was told to answer is gone.
2. `just soar=jira destroy prerequisites` deletes the app registration.
3. `forge uninstall` in `apps/jira` takes the app off the site, and the app itself is deleted in
   the Atlassian developer console. Neither touches an issue: the issues stay, with their
   correlation ids.

## Changing the app

The app's tests run on your own machine with no Forge account and reach no network:

```sh
cd apps/jira
npm test
```

After a change, `forge lint` and `forge deploy -e production` put it live. A change to the app's
scopes or to the addresses it may reach makes a new major version, which a site takes with
`forge install --upgrade`.
