'use strict';

// The few Jira REST calls the app makes, as the app itself and never as a person. `api` and
// `route` come from @forge/api: route builds each path and escapes whatever is put into it, so a
// value from a request can never change which resource is called.

const { Refusal } = require('./errors');

// What Jira said when it refused, in a line.
function reason(body) {
  if (body !== null && typeof body === 'object') {
    const said = [];
    if (Array.isArray(body.errorMessages)) said.push(...body.errorMessages);
    if (body.errors !== null && typeof body.errors === 'object') {
      for (const [field, message] of Object.entries(body.errors)) said.push(`${field}: ${message}`);
    }
    if (typeof body.message === 'string') said.push(body.message);
    if (said.length > 0) return said.join(' ').slice(0, 300);
  }
  return typeof body === 'string' && body !== '' ? body.slice(0, 300) : 'no reason was given';
}

// The fields Jira's refusal names, when it names any: a create it will not make says which field it
// is about.
function fieldsNamed(body) {
  const errors = body !== null && typeof body === 'object' ? body.errors : null;
  return errors !== null && typeof errors === 'object' ? Object.keys(errors) : [];
}

function forgeClient(api, route) {
  async function call(what, path, options, missingIsNull = false) {
    let response;
    try {
      response = await api.asApp().requestJira(path, options);
    } catch {
      throw new Refusal(502, 'JiraFailed', `Jira could not be reached to ${what}.`);
    }
    if (missingIsNull && response.status === 404) return null;

    const text = await response.text();
    let body = null;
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
      // outage (a move and a create, in tickets.js) read the status and the fields here, and never
      // out of the message.
      refusal.jira = { status: response.status, reason: reason(body), fields: fieldsNamed(body) };
      throw refusal;
    }
    return body;
  }

  const read = { headers: { Accept: 'application/json' } };
  const send = (body) => ({
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  return {
    // The site's own address, for the link to an issue.
    siteUrl: async () => (await call('read the site address', route`/rest/api/3/serverInfo`, read))?.baseUrl ?? '',
    search: (query) => call('search for the issue', route`/rest/api/3/search/jql`, send(query)),
    createIssue: (issue) => call('create the issue', route`/rest/api/3/issue`, send(issue)),
    // The issue, or null when Jira has none by that id that the app may see.
    issue: (id, { fields, properties }) =>
      call('read the issue', route`/rest/api/3/issue/${id}?fields=${fields.join(',')}&properties=${properties.join(',')}`, read, true),
    comment: (id, body) => call('add the comment', route`/rest/api/3/issue/${id}/comment`, send({ body })),
    transitions: async (id) => (await call('read the transitions', route`/rest/api/3/issue/${id}/transitions`, read))?.transitions ?? [],
    transition: (id, change) => call('move the issue', route`/rest/api/3/issue/${id}/transitions`, send(change)),
  };
}

module.exports = { forgeClient };
