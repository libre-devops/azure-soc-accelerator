# The Jira ticket app

A Forge app that stands in front of Jira Cloud for the `ticket-jira` Logic App. It has one web
trigger, which takes the request every ticket Logic App is called with and opens, notes, closes or
reopens an issue. The caller proves who it is with a token Microsoft Entra ID issued to a managed
identity, and the app checks that token itself before it reads the request. It stores no secret, and
neither does its caller.

Deploying it, installing it on a site and joining it to the SOAR stack is in
[docs/jira.md](../../docs/jira.md).

## Layout

| File | What it holds |
| --- | --- |
| `manifest.yml` | The web trigger, the function behind it, the index on the correlation id, the scopes and the one outside address the app may reach. |
| `src/index.js` | The web trigger's function. It joins the files below to the Forge runtime and decides nothing. |
| `src/handler.js` | One request from the first byte to the answer: the method, the settings, the token, the body, then the operation. |
| `src/config.js` | The settings, read from the app's environment variables. |
| `src/auth.js` | The token check, and the tenant's signing keys it is checked against. |
| `src/contract.js` | Reads and checks the request body. |
| `src/tickets.js` | The four operations, in Jira's terms. |
| `src/client.js` | The Jira REST calls, made as the app. |
| `src/adf.js` | Builds a description or a comment in Atlassian Document Format. |
| `src/errors.js` | A refusal: the status to answer with, a code and a sentence. |
| `test/` | The tests, with stand-ins for Microsoft Entra ID's keys and for Jira. |

Everything that decides anything is outside `src/index.js` and needs neither Forge nor Jira, which
is what lets the tests run it.

## Tests

```sh
npm test
```

They need Node.js 22 or later and nothing else: no Forge account, no install and no network. They
make their own key pair, sign their own tokens, and stand in for the endpoint that serves the
tenant's keys and for Jira.

## The request

A POST to the web trigger with a bearer token and a JSON body: the contract every ticket Logic App
is called with, and a `jira` object that carries the deployment's settings for the project.

```json
{
  "operation": "open",
  "correlationId": "11111111-2222-3333-4444-555555555555",
  "jira": {
    "project": "SOC",
    "issueType": "Task",
    "priorityMap": { "High": "High", "Medium": "Medium", "Low": "Low", "Informational": "Lowest" },
    "labels": ["sentinel-incident"],
    "closeStatus": "",
    "reopenStatus": "",
    "closeResolution": ""
  },
  "ticket": {
    "title": "Incident 7001: Unfamiliar sign-in properties",
    "severity": "High",
    "summary": "A sign-in from an unfamiliar location.",
    "sourceUrl": "https://security.microsoft.com/incident2/7001/overview",
    "facts": [{ "name": "Incident number", "value": "7001" }],
    "sections": [{ "heading": "Alerts", "lines": ["Unfamiliar sign-in properties"] }]
  }
}
```

| Member | Used by | What it is |
| --- | --- | --- |
| `operation` | all | `open`, `note`, `close` or `reopen`. |
| `correlationId` | all | The incident's correlation id: 1 to 128 letters, digits, dots, colons, underscores and hyphens. It is stored on the issue and searched for. |
| `jira.project` | all | The project key. The only member of `jira` that must be there. |
| `jira.issueType`, `jira.priorityMap`, `jira.labels` | `open` | The issue type (`Task` when it is left out), the priority for each severity, and the labels. |
| `jira.closeStatus`, `jira.closeResolution` | `close` | A status to close into and a resolution to send, when the workflow's own are not wanted. |
| `jira.reopenStatus` | `reopen` | A status to reopen into. |
| `ticket` | `open` | The ticket, in a form no ticket system owns. The app reads the members shown and nothing else. |
| `ticketId` | `note`, `close`, `reopen` | The issue's id or its key. |
| `note` | `note`, `reopen` | The text of the comment. |
| `resolution` | `close` | The text of the closing comment. |

What identifies something is held to a strict form and refused otherwise. What is only shown to a
person is taken as it comes and cut to a sensible size, so an odd title never costs an incident its
ticket.

## The answer

200, and the same six members whatever the operation:

```json
{
  "ticketSystem": "jira",
  "ticketId": "10042",
  "ticketNumber": "SOC-7",
  "ticketUrl": "https://example.atlassian.net/browse/SOC-7",
  "state": "open",
  "created": true
}
```

`state` is `closed` when the issue's status is in the Done category and `open` otherwise. `created`
is true only when this request created the issue.

A refusal is the status below and a body of the same shape every time:

```json
{ "error": { "code": "TicketMismatch", "message": "The issue SOC-7 does not carry this correlation id, so it is left alone." } }
```

| Status | Code | When |
| --- | --- | --- |
| 400 | `InvalidRequest` | The body is not JSON, or not a request the app answers. |
| 401 | `MissingToken` | No bearer token was presented. |
| 401 | `InvalidToken` | The token is not one this tenant issued for this app, or is outside its lifetime. |
| 403 | `CallerNotAllowed` | The token is good, and it is for an identity the app has not been told to answer. |
| 403 | `ProjectNotAllowed` | The project is not one the app has been told to work in. |
| 404 | `TicketNotFound` | Jira has no such issue, or the app may not see it. |
| 405 | `MethodNotAllowed` | Anything but a POST. |
| 409 | `TicketMismatch` | The issue does not carry the request's correlation id. |
| 409 | `NoTransition` | The workflow offers no transition to a closed status, or to an open one for a reopen. |
| 409 | `TicketNotClosed`, `TicketNotReopened` | Jira refused the move itself (a 400, a 403 or a 422): a validator, a field the transition's screen requires, a permission, or a workflow that is set up wrongly. The message carries Jira's status and reason. |
| 500 | `Unexpected` | A fault in the app. Its log has the detail. |
| 502 | `JiraFailed` | Jira refused any other call or could not be reached. The message carries Jira's status and reason. |
| 503 | `NotConfigured` | A setting below is missing or malformed. The log says which. |
| 503 | `KeysUnavailable` | The tenant's signing keys could not be read, so no token can be checked. |

Every answer is JSON and is marked `Cache-Control: no-store`.

## Settings

Forge environment variables, set with `forge variables set`. A change takes effect at the next
`forge deploy`. None of them is a secret.

| Variable | What it is |
| --- | --- |
| `ENTRA_TENANT_ID` | The tenant whose tokens are accepted: a tenant id. |
| `ENTRA_AUDIENCE` | The audience a token must be issued for: the application id of the app registration that stands for this app. `api://<application id>` names the same one, and giving either accepts both. Several are separated by commas. |
| `ENTRA_ALLOWED_OBJECT_IDS` | The object id of each managed identity allowed to call, separated by commas. |
| `JIRA_ALLOWED_PROJECTS` | Optional. Project keys separated by commas. When it is set, the app works in those projects and no others. |

Until the first three are set, the app answers every caller 503 `NotConfigured`.
