// The few Jira REST calls the app makes, as the app itself and never as a person. `api` and
// `route` come from @forge/api: route builds each path and escapes whatever is put into it, so a
// value from a request can never change which resource is called.

import { Refusal } from './errors';

// What Jira gives back, as far as the app reads it. Every part is optional: nothing Jira sends is
// taken on trust.
export interface Status {
  name?: string;
  statusCategory?: { key?: string };
}

export interface Issue {
  id: string;
  key: string;
  fields?: {
    status?: Status;
    project?: { key?: string };
    summary?: unknown;
    description?: unknown;
    priority?: { id?: unknown };
  };
  properties?: Record<string, { correlationId?: unknown } | undefined>;
}

export interface Transition {
  id: string;
  isAvailable?: boolean;
  to?: Status;
}

export interface SearchResult {
  issues?: Issue[];
}

// The Jira calls the rest of the app makes. A test gives a stand-in with the same shape.
export interface JiraClient {
  // The site's own address, for the link to an issue.
  siteUrl(): Promise<string>;
  search(query: unknown): Promise<SearchResult | null>;
  createIssue(issue: unknown): Promise<Issue>;
  // The issue, or null when Jira has none by that id that the app may see.
  issue(id: string, options: { fields: string[]; properties: string[] }): Promise<Issue | null>;
  comment(id: string, body: unknown): Promise<unknown>;
  transitions(id: string): Promise<Transition[]>;
  transition(id: string, change: unknown): Promise<unknown>;
}

// The two things the client takes from @forge/api, as far as it uses them. R is whatever the route
// tag builds: Forge's own Route, or plain text in a test.
export interface ForgeRequest {
  method?: string;
  headers?: Record<string, string>;
  body?: string;
}

export interface ForgeResponse {
  status: number;
  text(): Promise<string>;
}

export interface ForgeApi<R> {
  asApp(): { requestJira(path: R, options?: ForgeRequest): Promise<ForgeResponse> };
}

export type RouteTag<R> = (strings: TemplateStringsArray, ...values: (string | number)[]) => R;

// An object or a list, which is all Jira's refusals are read as.
function isObjectLike(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object';
}

// What Jira said when it refused, in a line.
function reason(body: unknown): string {
  if (isObjectLike(body)) {
    const said: unknown[] = [];
    if (Array.isArray(body.errorMessages)) said.push(...body.errorMessages);
    const errors = body.errors;
    if (isObjectLike(errors)) {
      for (const [field, message] of Object.entries(errors)) said.push(`${field}: ${message}`);
    }
    if (typeof body.message === 'string') said.push(body.message);
    if (said.length > 0) return said.join(' ').slice(0, 300);
  }
  return typeof body === 'string' && body !== '' ? body.slice(0, 300) : 'no reason was given';
}

// The fields Jira's refusal names, when it names any: a create it will not make says which field it
// is about.
function fieldsNamed(body: unknown): string[] {
  const errors = isObjectLike(body) ? body.errors : null;
  return isObjectLike(errors) ? Object.keys(errors) : [];
}

export function forgeClient<R>(api: ForgeApi<R>, route: RouteTag<R>): JiraClient {
  // T is what Jira is expected to answer with. It is not checked here: whatever reads the answer
  // checks each part it uses.
  async function call<T = unknown>(what: string, path: R, options: ForgeRequest, missingIsNull = false): Promise<T | null> {
    let response: ForgeResponse;
    try {
      response = await api.asApp().requestJira(path, options);
    } catch {
      throw new Refusal(502, 'JiraFailed', `Jira could not be reached to ${what}.`);
    }
    if (missingIsNull && response.status === 404) return null;

    const text = await response.text();
    let body: unknown = null;
    if (text !== '') {
      try {
        body = JSON.parse(text);
      } catch {
        body = text;
      }
    }
    if (response.status < 200 || response.status > 299) {
      const refusal = new Refusal(502, 'JiraFailed', `Jira answered ${response.status} to ${what}: ${reason(body)}`);
      // What Jira said, kept apart from the sentence: the callers that can tell a refusal from an
      // outage (a move and a create, in tickets.ts) read the status and the fields here, and never
      // out of the message.
      refusal.jira = { status: response.status, reason: reason(body), fields: fieldsNamed(body) };
      throw refusal;
    }
    return body as T | null;
  }

  const read: ForgeRequest = { headers: { Accept: 'application/json' } };
  const send = (body: unknown): ForgeRequest => ({
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  return {
    siteUrl: async () => (await call<{ baseUrl?: string }>('read the site address', route`/rest/api/3/serverInfo`, read))?.baseUrl ?? '',
    search: (query) => call<SearchResult>('search for the issue', route`/rest/api/3/search/jql`, send(query)),
    // Jira answers a create it made with the issue, so this is never null.
    createIssue: (issue) => call<Issue>('create the issue', route`/rest/api/3/issue`, send(issue)) as Promise<Issue>,
    issue: (id, { fields, properties }) => call<Issue>('read the issue', route`/rest/api/3/issue/${id}?fields=${fields.join(',')}&properties=${properties.join(',')}`, read, true),
    comment: (id, body) => call('add the comment', route`/rest/api/3/issue/${id}/comment`, send({ body })),
    transitions: async (id) => (await call<{ transitions?: Transition[] }>('read the transitions', route`/rest/api/3/issue/${id}/transitions`, read))?.transitions ?? [],
    transition: (id, change) => call('move the issue', route`/rest/api/3/issue/${id}/transitions`, send(change)),
  };
}
