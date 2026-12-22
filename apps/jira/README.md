# Jira ticket app

A Forge app that sits in front of Jira Cloud for the `ticket-jira` Logic App. It has one web
trigger, which accepts the same request every ticket Logic App is called with and opens, notes,
closes or reopens an issue. The caller authenticates with a token Microsoft Entra ID issued to a
managed identity, and the app validates that token itself before it reads the request. Neither the
app nor its caller stores a secret.

[docs/jira.md](../../docs/jira.md) covers deploying the app, installing it on a site and connecting
it to the SOAR stack.

## Layout

| File | What it contains |
| --- | --- |
| `manifest.yml` | The web trigger, the function behind it, the index on the correlation id, the scopes and the single external address the app is allowed to reach. |
| `src/index.ts` | The web trigger's function. It connects the files below to the Forge runtime and contains no logic. |
| `src/handler.ts` | Handles one request from the first byte to the response: the method, the settings, the token, the body, then the operation. |
| `src/config.ts` | The settings, read from the app's environment variables. |
| `src/auth.ts` | The token check, and the tenant's signing keys the token is checked against. |
| `src/contract.ts` | Reads and validates the request body. |
| `src/tickets.ts` | The four operations, in Jira's terms, and what happens to a closed issue that an incident still needs. |
| `src/client.ts` | The Jira REST calls, made as the app. |
| `src/adf.ts` | Builds a description or a comment in Atlassian Document Format, and copies a closed issue's description into the issue that continues it. |
| `src/errors.ts` | An error response: the status to return, a code and a sentence. |
| `test/` | The tests, with mocks for Microsoft Entra ID's keys and for Jira. |
| `tsconfig.json` | The TypeScript compiler's settings, for the tests and for the Forge CLI. |

All the logic is outside `src/index.ts` and depends on neither Forge nor Jira, so the tests can run
it directly.

## TypeScript

The app is TypeScript, compiled with `strict` on. Nothing compiled is committed. Two things compile
it, and both read `tsconfig.json`:

| When | Compiler | Output |
| --- | --- | --- |
| `npm test` | `tsc`, from this folder's `node_modules` | JavaScript in `.build/`, which the tests run from. Git ignores `.build/`. |
| `forge deploy` | The Forge CLI's bundler, with the CLI's own copy of TypeScript | One bundle, which the CLI uploads. |

A type error fails both, so it stops a deploy.

| Constraint | Reason |
| --- | --- |
| `package.json` pins TypeScript 5.9 | Forge CLI 16.2.0 bundles with TypeScript 5.9.2. A newer compiler in the tests could accept code that the deploy rejects. |
| An import of one of the app's own files has no file extension (`from './auth'`) | The Forge CLI's bundler resolves imports that way, and an app cannot change the bundler's configuration. |
| `forge deploy` needs the packages `npm ci` installs, development ones included | The bundler type-checks the app against the Node.js type definitions (`@types/node`). |

## Tests

```sh
npm ci
npm test
```

`npm test` compiles the app and its tests, then runs the tests with the Node.js test runner.
`npm run typecheck` checks the types and writes nothing.

The tests compile the app with `tsc`, not with the Forge CLI. To check that the Forge CLI will
bundle the app, without deploying it, run this from the repository root on a machine that has the
Forge CLI:

```sh
just bundle-app
```

It runs [scripts/forge_bundle.mjs](../../scripts/forge_bundle.mjs), which bundles the app with the
installed CLI's own bundler and TypeScript, then calls the bundled function once. It needs no
sign-in and uploads nothing. The script reads the bundler's configuration from the CLI's own files,
which are not a public interface. It was written against Forge CLI 16.2.0 and reports it if a newer
CLI has moved them.

The tests need Node.js 22 or later and the packages `npm ci` installs. They need no Forge account
and no network. They generate their own key pair, sign their own tokens, and mock both the endpoint
that serves the tenant's keys and Jira.

## Request

A request is a POST to the web trigger with a bearer token and a JSON body. The body is the contract
every ticket Logic App is called with, plus a `jira` object that contains the deployment's settings
for the project.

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
| `correlationId` | all | The incident's correlation id: 1 to 128 letters, digits, dots, colons, underscores and hyphens. It is stored on the issue and used to search for it. |
| `jira.project` | all | The project key. The only required member of `jira`. |
| `jira.issueType`, `jira.priorityMap`, `jira.labels` | `open` | The issue type (`Task` if omitted), the priority for each severity, and the labels. |
| `jira.closeStatus`, `jira.closeResolution` | `close` | A status to close into and a resolution to send, used in place of the Jira workflow's own. |
| `jira.reopenStatus` | `reopen`, and a `note` with `carryOnIfClosed` | A status to reopen into. |
| `ticket` | `open` | The ticket, in a form that is not specific to any ticket system. The app reads only the members shown. |
| `ticketId` | `note`, `close`, `reopen` | The issue's id or its key. |
| `note` | `note`, `reopen` | The text of the comment. |
| `carryOnIfClosed` | `note` | `true` when the caller knows the incident is still open. An issue that someone closed in Jira is then reopened, or continued in a new issue, with the note (see below). If it is omitted or `false`, the note is added to the issue regardless of its state. Any value other than `true` or `false` is rejected. |
| `resolution` | `close` | The text of the closing comment. |

Identifiers must match a strict format and are rejected otherwise. Text that is only displayed to a
person is accepted as it is and truncated to a sensible length, so an unusual title does not stop an
incident from getting its ticket.

## Response

The response is a 200 with the same six members for every operation, plus up to three more that
report what Jira would not do:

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

An `open` asks Jira for the priority that the request maps the severity to. If Jira rejects the
issue because of that field only, the app retries once without a priority and logs that it did. That
case is a 400 whose only named field is `priority`, which happens when the project's issue type has
no Priority or the site has no priority of that name. Any other rejection is returned unchanged.

| Member | When it is present | What it means |
| --- | --- | --- |
| `refused` | A `close` that Jira would not perform. | The reason, in a sentence. Either the Jira workflow offers no transition to a closed status from the issue's current status (the sentence lists what it does offer), or Jira rejected the transition itself with a 400, a 403 or a 422 (a validator, a field the transition's screen requires, a permission, or a misconfigured workflow), in which case the sentence includes Jira's status and reason. `state` is `open`, no closing comment is added to the issue, and retrying later is safe. |
| `reopened` | A `reopen`, or a `note` with `carryOnIfClosed`, for an issue that was closed and is now open again. | `true`. |
| `continues` | A `reopen`, or a `note` with `carryOnIfClosed`, for a closed issue that Jira would not reopen. | The key of the closed issue. The six members then describe the issue that continues the incident, and `created` shows whether this request created it. |

When Jira declines to close or reopen an issue, the app returns a normal answer and not an error,
because nothing the caller could send differently would change the outcome. The caller decides how
to handle it.

## Reopening or continuing a closed issue

Both a `reopen` and a `note` with `carryOnIfClosed` act on a closed issue as follows:

1. The issue is moved to an open status, then a comment explains why. The comment is the note,
   under a line saying the incident is still open when a note caused the reopen.
2. If the Jira workflow offers no transition to an open status, or Jira rejects the transition, the
   incident continues in a new issue. The new issue is created in the project and issue type from
   the request, copies the closed issue's summary and priority, and has the same correlation id. Its
   description links to the closed issue, gives Jira's reason for not reopening it, then repeats the
   closed issue's description. The note is its first comment, and a comment on the closed issue
   links to the new one.

The closed issue's description is copied selectively and not reused as it stands. A description that
people have edited can contain images, tables and mentions that belong to the issue they were added
to, and Jira rejects a new issue that repeats them. Paragraphs, headings, lists, the usual marks and
links are kept. For anything else, only its text is kept. If Jira still rejects the copy (a 400),
the app creates the issue once more without it, with no priority and a description that only refers
to the closed issue.

Repeating the request returns the same issue. An open issue that has the correlation id and is not
the closed one is treated as the issue that already continues the incident, and no new issue is
created. Jira's search lags slightly behind a new issue, so the caller must not immediately repeat a
request that may create an issue. The `ticket-jira` Logic App never does.

An error response has one of the statuses below and a body that always has the same shape:

```json
{ "error": { "code": "TicketMismatch", "message": "The issue SOC-7 does not carry this correlation id, so it is left alone." } }
```

| Status | Code | When |
| --- | --- | --- |
| 400 | `InvalidRequest` | The body is not JSON, or is not a request the app supports. |
| 401 | `MissingToken` | No bearer token was presented. |
| 401 | `InvalidToken` | The token was not issued by this tenant for this app, or is outside its lifetime. |
| 403 | `CallerNotAllowed` | The token is valid, but it belongs to an identity the app is not configured to accept. |
| 403 | `ProjectNotAllowed` | The project is not one the app is configured to work in. |
| 404 | `TicketNotFound` | Jira has no such issue, or the app is not allowed to see it. |
| 405 | `MethodNotAllowed` | Any method other than POST. |
| 409 | `TicketMismatch` | The issue does not have the request's correlation id. |
| 500 | `Unexpected` | A fault in the app. Its log has the detail. |
| 502 | `JiraFailed` | Jira rejected any other call or could not be reached. The message includes Jira's status and reason. |
| 503 | `NotConfigured` | A setting below is missing or malformed. The log shows which one. |
| 503 | `KeysUnavailable` | The tenant's signing keys could not be read, so no token can be validated. |

Every response is JSON and has the header `Cache-Control: no-store`.

## Settings

The settings are Forge environment variables, set with `forge variables set`. A change takes effect
at the next `forge deploy`. None of them is a secret.

| Variable | What it is |
| --- | --- |
| `ENTRA_TENANT_ID` | The id of the tenant whose tokens are accepted. |
| `ENTRA_AUDIENCE` | The audience a token must be issued for, which is the application id of the app registration that represents this app. `api://<application id>` identifies the same audience, and setting either form accepts both. Separate several audiences with commas. |
| `ENTRA_ALLOWED_OBJECT_IDS` | The object id of each managed identity allowed to call, separated by commas. |
| `JIRA_ALLOWED_PROJECTS` | Optional. Project keys separated by commas. When it is set, the app works only in those projects. |

Until the first three are set, the app returns 503 `NotConfigured` to every caller.
