'use strict';

const assert = require('node:assert/strict');
const { describe, it, before } = require('node:test');

const { KeyStore } = require('../src/auth');
const { Refusal } = require('../src/errors');
const { handle } = require('../src/handler');
const { TENANT, CALLER, NOW, SITE, ENVIRONMENT, keyPair, published, token, keyEndpoint, fakeJira, quietLog } = require('./helpers');

const CID = '11111111-2222-3333-4444-555555555555';
const SETTINGS = { project: 'SOC', issueType: 'Task', priorityMap: { High: 'High', Informational: 'Lowest' }, labels: ['sentinel-incident'] };
const TICKET = {
  title: 'Incident 7001: Unfamiliar sign-in properties for "alex"',
  severity: 'High',
  category: 'identity',
  summary: 'A sign-in from an unfamiliar location.',
  sourceUrl: 'https://security.microsoft.com/incident2/7001/overview',
  facts: [{ name: 'Incident number', value: '7001' }, { name: 'Tactics', value: '' }],
  sections: [{ heading: 'Alerts', lines: ['One', 'Two'] }],
};
const TO_DO = { name: 'To Do', statusCategory: { key: 'new' } };
const IN_PROGRESS = { name: 'In Progress', statusCategory: { key: 'indeterminate' } };
const DONE = { name: 'Done', statusCategory: { key: 'done' } };
const WORKFLOW = [
  { id: '11', name: 'To Do', to: TO_DO },
  { id: '21', name: 'In Progress', to: IN_PROGRESS },
  { id: '31', name: 'Done', to: DONE },
  { id: '41', name: "Won't do", to: { name: "Won't Do", statusCategory: { key: 'done' } } },
];

function issue(status, properties = { socIncident: { correlationId: CID } }, project = 'SOC') {
  return { id: '10042', key: `${project}-7`, fields: { status, project: { key: project } }, properties };
}

describe('answering a request', () => {
  let entra;
  let good;

  before(() => {
    entra = keyPair();
    good = token(entra.privateKey);
  });

  // One request, start to finish, against a stand-in Jira.
  async function send(body, { jira = fakeJira(), environment = ENVIRONMENT, headers, method = 'POST' } = {}) {
    const endpoint = keyEndpoint([published(entra.publicKey, 'key-1')]);
    const store = new KeyStore({ tenantId: TENANT, fetch: endpoint.fetch, now: () => NOW });
    const log = quietLog();
    const response = await handle(
      { method, headers: headers ?? { authorization: [`Bearer ${good}`] }, body: typeof body === 'string' ? body : JSON.stringify(body) },
      { environment, jira, keyStore: () => store, now: () => NOW, log },
    );
    return { status: response.statusCode, headers: response.headers, body: JSON.parse(response.body), jira, endpoint, log };
  }

  const ask = (operation, more = {}) => ({ operation, correlationId: CID, jira: SETTINGS, ...more });

  describe('before Jira is touched', () => {
    it('answers only POST', async () => {
      const { status, body, headers, endpoint } = await send(ask('open', { ticket: TICKET }), { method: 'GET' });
      assert.deepEqual([status, body.error.code, headers.Allow], [405, 'MethodNotAllowed', ['POST']]);
      assert.equal(endpoint.reads, 0);
    });

    it('answers nobody until it is configured, and keeps what is wrong for its own log', async () => {
      const { status, body, log, jira } = await send(ask('open', { ticket: TICKET }), { environment: { ENTRA_TENANT_ID: TENANT } });
      assert.deepEqual([status, body.error], [503, { code: 'NotConfigured', message: 'The app is not configured to answer yet.' }]);
      assert.match(log.lines.join('\n'), /ENTRA_AUDIENCE/);
      assert.equal(jira.calls.length, 0);
    });

    it('refuses a request with no token, and says how to present one', async () => {
      for (const headers of [{}, { authorization: ['Basic abc'] }, { authorization: ['Bearer'] }, { authorization: [] }]) {
        const { status, body, headers: answered, jira } = await send(ask('open', { ticket: TICKET }), { headers });
        assert.deepEqual([status, body.error.code, answered['WWW-Authenticate']], [401, 'MissingToken', ['Bearer']]);
        assert.equal(jira.calls.length, 0);
      }
    });

    it('proves the caller before it reads the body', async () => {
      const { status, body } = await send('this is not JSON', { headers: { authorization: ['Bearer not.a.token'] } });
      assert.deepEqual([status, body.error.code], [401, 'InvalidToken']);
    });

    it('finds the token whatever case the header name is in, as a list or as text', async () => {
      for (const headers of [{ Authorization: [`Bearer ${good}`] }, { AUTHORIZATION: `bearer ${good}` }]) {
        assert.equal((await send(ask('open', { ticket: TICKET }), { headers })).status, 200);
      }
    });

    it('refuses a body that is not the contract', async () => {
      const cases = [
        'this is not JSON',
        '[]',
        ask('delete'),
        { ...ask('open'), correlationId: '' },
        { ...ask('open'), correlationId: `${CID}" OR project = "HR` },
        { ...ask('open'), jira: { project: 'soc incidents' } },
        { ...ask('open'), jira: undefined },
        ask('note', { note: 'x' }),
        ask('close', { ticketId: '10042/../../3' }),
      ];
      for (const body of cases) {
        const { status, body: answered, jira } = await send(body);
        assert.deepEqual([status, answered.error.code], [400, 'InvalidRequest'], JSON.stringify(body));
        assert.equal(jira.calls.length, 0);
      }
    });

    it('works only in the projects it has been told to, when it has been told', async () => {
      const environment = { ...ENVIRONMENT, JIRA_ALLOWED_PROJECTS: 'SEC, soc2' };
      const { status, body, jira } = await send(ask('open', { ticket: TICKET }), { environment });
      assert.deepEqual([status, body.error.code], [403, 'ProjectNotAllowed']);
      assert.equal(jira.calls.length, 0);
      assert.equal((await send(ask('open', { ticket: TICKET, jira: { ...SETTINGS, project: 'soc2' } }), { environment })).status, 200);
    });
  });

  describe('open', () => {
    it('creates the issue when none carries the correlation id', async () => {
      const { status, body, jira } = await send(ask('open', { ticket: TICKET }));
      assert.equal(status, 200);
      assert.deepEqual(body, { ticketSystem: 'jira', ticketId: '10042', ticketNumber: 'SOC-7', ticketUrl: `${SITE}/browse/SOC-7`, state: 'open', created: true });

      assert.deepEqual(jira.named('search')[0][1], {
        jql: `project = "SOC" AND issue.property['socIncident'].correlationId = "${CID}" ORDER BY created ASC`,
        fields: ['status'],
        maxResults: 1,
      });
      const [, created] = jira.named('createIssue')[0];
      assert.deepEqual(created.properties, [{ key: 'socIncident', value: { correlationId: CID } }]);
      assert.deepEqual({ ...created.fields, description: undefined }, {
        project: { key: 'SOC' },
        issuetype: { name: 'Task' },
        summary: 'Incident 7001: Unfamiliar sign-in properties for "alex"',
        description: undefined,
        priority: { name: 'High' },
        labels: ['sentinel-incident'],
      });
      assert.equal(created.fields.description.type, 'doc');
    });

    it('creates nothing when an issue already carries the correlation id', async () => {
      const { body, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ found: [issue(DONE)] }) });
      assert.deepEqual([body.ticketNumber, body.state, body.created], ['SOC-7', 'closed', false]);
      assert.equal(jira.named('createIssue').length, 0);
    });

    it('sets no priority for a severity the deployment names none for', async () => {
      for (const severity of ['Medium', '', 'constructor', '__proto__']) {
        const { jira } = await send(ask('open', { ticket: { ...TICKET, severity } }));
        assert.equal('priority' in jira.named('createIssue')[0][1].fields, false, severity);
      }
    });

    it('makes a one line summary that fits, and a ticket from a title alone', async () => {
      const long = await send(ask('open', { ticket: { title: `Line one\nline two ${'x'.repeat(400)}` } }));
      const summary = long.jira.named('createIssue')[0][1].fields.summary;
      assert.equal(summary.length, 255);
      assert.equal(summary.startsWith('Line one line two'), true);

      const bare = await send({ operation: 'open', correlationId: CID, jira: { project: 'SOC' } });
      assert.equal(bare.status, 200);
      assert.deepEqual(
        { ...bare.jira.named('createIssue')[0][1].fields, description: undefined },
        { project: { key: 'SOC' }, issuetype: { name: 'Task' }, summary: 'Microsoft Sentinel incident', description: undefined },
      );
    });

    it('passes on why Jira refused', async () => {
      const refuse = { createIssue: new Refusal(502, 'JiraFailed', "Jira answered 400 to create the issue: priority: Field 'priority' cannot be set.") };
      const { status, body } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse }) });
      assert.deepEqual([status, body.error.code], [502, 'JiraFailed']);
      assert.match(body.error.message, /Field 'priority' cannot be set/);
    });

    it('does not create when the search fails: an outage is never read as no issue', async () => {
      const refuse = { search: new Refusal(502, 'JiraFailed', 'Jira answered 503 to search for the issue: no reason was given') };
      const { status, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse }) });
      assert.equal(status, 502);
      assert.equal(jira.named('createIssue').length, 0);
    });
  });

  describe('note', () => {
    it('adds the note as a comment on the issue that carries the correlation id', async () => {
      const { status, body, jira } = await send(ask('note', { ticketId: '10042', note: 'The incident changed.\n- Status: New to Active' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)] }) });
      assert.deepEqual([status, body.state, body.created, body.ticketNumber], [200, 'open', false, 'SOC-7']);
      assert.deepEqual(jira.named('issue')[0].slice(1), ['10042', { fields: ['status', 'project'], properties: ['socIncident'] }]);
      const [, id, comment] = jira.named('comment')[0];
      assert.equal(id, '10042');
      assert.deepEqual(comment.content.map((node) => node.type), ['paragraph', 'bulletList']);
    });

    it('leaves an issue alone that does not carry this correlation id', async () => {
      for (const properties of [{}, { socIncident: { correlationId: 'another' } }, { socIncident: 'text' }, null]) {
        const { status, body, jira } = await send(ask('note', { ticketId: '10042', note: 'x' }), { jira: fakeJira({ issues: [issue(TO_DO, properties)] }) });
        assert.deepEqual([status, body.error.code], [409, 'TicketMismatch']);
        assert.equal(jira.named('comment').length, 0);
      }
    });

    it('says so when Jira has no such issue', async () => {
      const { status, body } = await send(ask('note', { ticketId: 'SOC-999', note: 'x' }));
      assert.deepEqual([status, body.error.code], [404, 'TicketNotFound']);
    });

    it('leaves an issue alone that was moved to a project it has not been told to work in', async () => {
      const environment = { ...ENVIRONMENT, JIRA_ALLOWED_PROJECTS: 'SOC' };
      const { status, body, jira } = await send(ask('note', { ticketId: '10042', note: 'x' }), { environment, jira: fakeJira({ issues: [issue(TO_DO, undefined, 'HR')] }) });
      assert.deepEqual([status, body.error.code], [403, 'ProjectNotAllowed']);
      assert.equal(jira.named('comment').length, 0);
    });
  });

  describe('close', () => {
    it('moves the issue to the first closed status the workflow offers, then says why', async () => {
      const { status, body, jira } = await send(ask('close', { ticketId: '10042', resolution: 'The incident was closed. Classification: TruePositive.' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW }) });
      assert.deepEqual([status, body.state], [200, 'closed']);
      assert.deepEqual(jira.named('transition')[0].slice(1), ['10042', { transition: { id: '31' } }]);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'transitions', 'transition', 'comment']);
      assert.equal(jira.named('comment')[0][2].content[0].content[0].text, 'The incident was closed. Classification: TruePositive.');
    });

    it('uses the status and the resolution the deployment names', async () => {
      const settings = { ...SETTINGS, closeStatus: "won't do", closeResolution: 'Done' };
      const { jira } = await send(ask('close', { ticketId: '10042', jira: settings }), { jira: fakeJira({ issues: [issue(TO_DO)], transitions: WORKFLOW }) });
      assert.deepEqual(jira.named('transition')[0][2], { transition: { id: '41' }, fields: { resolution: { name: 'Done' } } });
    });

    it('changes nothing and says nothing when the issue is already closed', async () => {
      const { status, body, jira } = await send(ask('close', { ticketId: '10042', resolution: 'x' }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.deepEqual([status, body.state], [200, 'closed']);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue']);
    });

    it('refuses, and says what the workflow offers, when no transition closes the issue', async () => {
      const offered = [WORKFLOW[0], WORKFLOW[1], { ...WORKFLOW[2], isAvailable: false }];
      const { status, body, jira } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(TO_DO)], transitions: offered }) });
      assert.deepEqual([status, body.error.code], [409, 'NoTransition']);
      assert.match(body.error.message, /SOC-7 stands to a closed status\. It offers: To Do, In Progress\./);
      assert.equal(jira.named('comment').length, 0, 'an issue that was not closed is not told it was');

      const named = await send(ask('close', { ticketId: '10042', jira: { ...SETTINGS, closeStatus: 'Resolved' } }), { jira: fakeJira({ issues: [issue(TO_DO)], transitions: WORKFLOW }) });
      assert.match(named.body.error.message, /to the status Resolved\./);
    });

    // What the client throws when Jira answers a call with a status that is not a success.
    const jiraSaid = (status, reason) => Object.assign(new Refusal(502, 'JiraFailed', `Jira answered ${status} to move the issue: ${reason}`), { jira: { status, reason } });

    it('says Jira refused the close, and not that Jira failed, when a rule of the workflow stops the move', async () => {
      for (const [status, reason] of [[400, 'resolution: Resolution is required.'], [403, 'You do not have permission to transition this issue.'], [422, 'The workflow is misconfigured.']]) {
        const refuse = { transition: jiraSaid(status, reason) };
        const { status: answered, body, jira } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW, refuse }) });
        assert.deepEqual([answered, body.error.code, body.error.message], [409, 'TicketNotClosed', `Jira refused to close SOC-7 (${status}): ${reason}`]);
        assert.equal(jira.named('comment').length, 0, 'an issue that was not closed is not told it was');
      }
    });

    it('still says Jira failed when the move met an outage, another change at the same moment, or an issue that has gone', async () => {
      for (const status of [404, 409, 429, 500, 503]) {
        const refuse = { transition: jiraSaid(status, 'no reason was given') };
        const { status: answered, body } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW, refuse }) });
        assert.deepEqual([answered, body.error.code], [502, 'JiraFailed'], `Jira's ${status}`);
      }
      const unreachable = { transition: new Refusal(502, 'JiraFailed', 'Jira could not be reached to move the issue.') };
      const { status: answered, body } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW, refuse: unreachable }) });
      assert.deepEqual([answered, body.error.code], [502, 'JiraFailed']);
    });
  });

  describe('reopen', () => {
    it('moves a closed issue back to in progress, then says why', async () => {
      const { body, jira } = await send(ask('reopen', { ticketId: '10042', note: 'The incident was reopened.' }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.equal(body.state, 'open');
      assert.deepEqual(jira.named('transition')[0][2], { transition: { id: '21' } });
      assert.equal(jira.named('comment').length, 1);
    });

    it('falls back to a to do status, and takes a named one', async () => {
      const toDoOnly = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(DONE)], transitions: [WORKFLOW[0], WORKFLOW[2]] }) });
      assert.deepEqual(toDoOnly.jira.named('transition')[0][2], { transition: { id: '11' } });

      const named = await send(ask('reopen', { ticketId: '10042', jira: { ...SETTINGS, reopenStatus: 'To Do' } }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.deepEqual(named.jira.named('transition')[0][2], { transition: { id: '11' } });
    });

    it('says Jira refused the reopen when a rule of the workflow stops the move', async () => {
      const refuse = { transition: Object.assign(new Refusal(502, 'JiraFailed', 'Jira answered 400 to move the issue: x'), { jira: { status: 400, reason: 'Only the reporter may reopen.' } }) };
      const { status, body, jira } = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW, refuse }) });
      assert.deepEqual([status, body.error.code, body.error.message], [409, 'TicketNotReopened', 'Jira refused to reopen SOC-7 (400): Only the reporter may reopen.']);
      assert.equal(jira.named('comment').length, 0);
    });

    it('changes nothing when the issue is already open', async () => {
      const { body, jira } = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW }) });
      assert.equal(body.state, 'open');
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue']);
    });
  });

  describe('what it says', () => {
    it('logs one line for a request it carried out, with no token and no ticket text', async () => {
      const { log } = await send(ask('open', { ticket: TICKET }));
      assert.deepEqual(log.lines, [`info open for ${CID}: SOC-7 (open), asked by ${CALLER}`]);
    });

    it('answers a fault of its own without saying what it was', async () => {
      const jira = fakeJira();
      jira.siteUrl = async () => {
        throw new TypeError('secret detail');
      };
      const { status, body, log } = await send(ask('open', { ticket: TICKET }), { jira });
      assert.deepEqual([status, body.error.code], [500, 'Unexpected']);
      assert.equal(body.error.message.includes('secret detail'), false);
      assert.match(log.lines.join('\n'), /secret detail/);
    });

    it('never asks a browser or a proxy to keep an answer', async () => {
      const { headers } = await send(ask('open', { ticket: TICKET }));
      assert.deepEqual(headers, { 'Content-Type': ['application/json'], 'Cache-Control': ['no-store'] });
    });
  });
});
