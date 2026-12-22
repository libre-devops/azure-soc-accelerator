import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { forgeClient } from '../src/client';
import type { ForgeApi, RouteTag } from '../src/client';
import { Refusal } from '../src/errors';

// What the stand-in for Jira answers one call with: a status and a body, or the failure of the call
// itself.
type Answered = { status: number; body?: unknown } | Error;

// One call as the client made it. Every part is typed as present: the assertions say what is.
interface Asked {
  path: string;
  options: { method: string; headers: Record<string, string>; body: string };
}

// Stand-ins for the two things the client takes from @forge/api. This route escapes what is put
// into a path, as Forge's does, and the api answers from a queue and records what it was asked.
function setup(...answers: Answered[]) {
  const asked: Asked[] = [];
  const route: RouteTag<string> = (strings, ...values) => strings.reduce((path, part, index) => path + part + (index < values.length ? encodeURIComponent(values[index]) : ''), '');
  const api: ForgeApi<string> = {
    asApp: () => ({
      requestJira: async (path, options) => {
        asked.push({ path, options: options as Asked['options'] });
        const answer = answers.shift();
        if (answer === undefined) throw new Error('the test queued no answer for this call');
        if (answer instanceof Error) throw answer;
        const { status, body } = answer;
        return { status, text: async () => (body === undefined ? '' : typeof body === 'string' ? body : JSON.stringify(body)) };
      },
    }),
  };
  return { asked, jira: forgeClient(api, route) };
}

const refused = (pattern: RegExp) => (error: unknown) =>
  error instanceof Refusal && error.name === 'Refusal' && error.status === 502 && error.code === 'JiraFailed' && pattern.test(error.message);

describe('the Jira client', () => {
  it('searches with a POST, so nothing in the search is part of an address', async () => {
    const { asked, jira } = setup({ status: 200, body: { issues: [{ id: '1' }], isLast: true } });
    const found = await jira.search({ jql: 'project = "SOC"', fields: ['status'], maxResults: 1 });
    assert.equal(found?.issues?.[0].id, '1');
    assert.equal(asked[0].path, '/rest/api/3/search/jql');
    assert.equal(asked[0].options.method, 'POST');
    assert.deepEqual(JSON.parse(asked[0].options.body), { jql: 'project = "SOC"', fields: ['status'], maxResults: 1 });
    assert.equal(asked[0].options.headers['Content-Type'], 'application/json');
  });

  it('reads an issue with the fields and properties asked for, and escapes the id', async () => {
    const { asked, jira } = setup({ status: 200, body: { id: '10042', key: 'SOC-7' } });
    await jira.issue('SOC-7/../x', { fields: ['status', 'project'], properties: ['socIncident'] });
    assert.equal(asked[0].path, '/rest/api/3/issue/SOC-7%2F..%2Fx?fields=status%2Cproject&properties=socIncident');
    assert.equal(asked[0].options.method, undefined);
  });

  it('gives null for an issue Jira does not have', async () => {
    const { jira } = setup({ status: 404, body: { errorMessages: ['Issue does not exist or you do not have permission to see it.'] } });
    assert.equal(await jira.issue('10042', { fields: [], properties: [] }), null);
  });

  it('creates, comments and moves with the right paths and bodies', async () => {
    const { asked, jira } = setup({ status: 201, body: { id: '10042', key: 'SOC-7' } }, { status: 201, body: { id: '9' } }, { status: 204 });
    assert.deepEqual(await jira.createIssue({ fields: { summary: 's' } }), { id: '10042', key: 'SOC-7' });
    await jira.comment('10042', { type: 'doc', version: 1, content: [] });
    assert.equal(await jira.transition('10042', { transition: { id: '31' } }), null);
    assert.deepEqual(asked.map((call) => [call.options.method, call.path]), [
      ['POST', '/rest/api/3/issue'],
      ['POST', '/rest/api/3/issue/10042/comment'],
      ['POST', '/rest/api/3/issue/10042/transitions'],
    ]);
    assert.deepEqual(JSON.parse(asked[1].options.body), { body: { type: 'doc', version: 1, content: [] } });
  });

  it('lists the transitions, and gives none when Jira lists none', async () => {
    const { jira } = setup({ status: 200, body: { transitions: [{ id: '31' }] } }, { status: 200, body: {} });
    assert.deepEqual(await jira.transitions('10042'), [{ id: '31' }]);
    assert.deepEqual(await jira.transitions('10042'), []);
  });

  it('reads the site address', async () => {
    const { asked, jira } = setup({ status: 200, body: { baseUrl: 'https://example.atlassian.net' } });
    assert.equal(await jira.siteUrl(), 'https://example.atlassian.net');
    assert.equal(asked[0].path, '/rest/api/3/serverInfo');
  });

  it('says what Jira said when Jira refuses', async () => {
    const { jira } = setup(
      { status: 400, body: { errorMessages: [], errors: { priority: "Field 'priority' cannot be set. It is not on the appropriate screen, or unknown." } } },
      { status: 403, body: { errorMessages: ['You do not have permission to create issues in this project.'] } },
      { status: 502, body: '<html>Bad gateway</html>' },
      { status: 500 },
    );
    await assert.rejects(jira.createIssue({}), refused(/^Jira answered 400 to create the issue: priority: Field 'priority' cannot be set\./));
    await assert.rejects(jira.createIssue({}), refused(/^Jira answered 403 to create the issue: You do not have permission/));
    await assert.rejects(jira.search({}), refused(/^Jira answered 502 to search for the issue: <html>Bad gateway<\/html>$/));
    await assert.rejects(jira.search({}), refused(/^Jira answered 500 to search for the issue: no reason was given$/));
  });

  it('keeps the status and the reason apart from the sentence, for a caller that tells a refusal from an outage', async () => {
    const { jira } = setup({ status: 400, body: { errorMessages: [], errors: { resolution: 'Resolution is required.' } } }, new Error('socket hang up'));
    await assert.rejects(jira.transition('10042', {}), (error: unknown) => {
      assert.ok(error instanceof Refusal);
      assert.deepEqual(error.jira, { status: 400, reason: 'resolution: Resolution is required.', fields: ['resolution'] });
      return true;
    });
    await assert.rejects(jira.transition('10042', {}), (error: unknown) => error instanceof Refusal && error.jira === undefined, 'a call that never reached Jira has no status');
  });

  it('says Jira could not be reached when the call itself fails', async () => {
    const { jira } = setup(new Error('socket hang up'));
    await assert.rejects(jira.search({}), refused(/^Jira could not be reached to search for the issue\.$/));
  });

  it('keeps what Jira said short', async () => {
    const { jira } = setup({ status: 400, body: { errorMessages: ['x'.repeat(5000)] } });
    await assert.rejects(jira.createIssue({}), (error: unknown) => error instanceof Error && error.message.length < 400);
  });
});
