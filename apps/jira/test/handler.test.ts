import assert from 'node:assert/strict';
import { before, describe, it } from 'node:test';

import { KeyStore } from '../src/auth';
import type { Environment } from '../src/config';
import { Refusal } from '../src/errors';
import { handle } from '../src/handler';
import type { TriggerRequest } from '../src/handler';
import { TENANT, CALLER, NOW, SITE, ENVIRONMENT, keyPair, published, token, keyEndpoint, fakeJira, quietLog } from './helpers';
import type { FakeJira, KeyPair, Loose } from './helpers';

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

function issue(status: Loose, properties: unknown = { socIncident: { correlationId: CID } }, project = 'SOC') {
  return { id: '10042', key: `${project}-7`, fields: { status, project: { key: project } }, properties };
}

// A workflow with no way back from Done, as many are.
const ONE_WAY = [WORKFLOW[2], WORKFLOW[3]];
// The issue a closed one is carried on in, as a create answers and as a search finds it later.
const NEXT = { id: '10050', key: 'SOC-9' };
const CARRYING = { ...NEXT, fields: { status: TO_DO } };
// A closed issue as people leave one: a summary, a priority, and a description someone has edited.
const SAID = {
  type: 'doc',
  version: 1,
  content: [
    { type: 'paragraph', content: [{ type: 'text', text: 'A sign-in from an unfamiliar location.' }] },
    { type: 'mediaSingle', attrs: { layout: 'center' }, content: [{ type: 'media', attrs: { id: 'a1', type: 'file', collection: '' } }] },
    { type: 'bulletList', content: [{ type: 'listItem', content: [{ type: 'paragraph', content: [{ type: 'text', text: 'Incident number: ', marks: [{ type: 'strong' }] }, { type: 'text', text: '7001' }] }] }] },
  ],
};
function closedIssue(more: Record<string, unknown> = {}) {
  const closed = issue(DONE);
  return { ...closed, fields: { ...closed.fields, summary: 'Incident 7001: Unfamiliar sign-in properties for "alex"', priority: { id: '2', name: 'High' }, description: SAID, ...more } };
}

// Every piece of text in a document, in order.
function texts(node: Loose): string[] {
  if (node.type === 'text') return [node.text];
  return (node.content ?? []).flatMap(texts);
}

describe('answering a request', () => {
  let entra: KeyPair;
  let good: string;

  before(() => {
    entra = keyPair();
    good = token(entra.privateKey);
  });

  // One request, start to finish, against a stand-in Jira.
  // What a request is sent with, when it is not the usual.
  interface Sending {
    jira?: FakeJira;
    environment?: Environment;
    headers?: TriggerRequest['headers'];
    method?: string;
  }

  async function send(body: unknown, { jira = fakeJira(), environment = ENVIRONMENT, headers, method = 'POST' }: Sending = {}) {
    const endpoint = keyEndpoint([published(entra.publicKey, 'key-1')]);
    const store = new KeyStore({ tenantId: TENANT, fetch: endpoint.fetch, now: () => NOW });
    const log = quietLog();
    const response = await handle(
      { method, headers: headers ?? { authorization: [`Bearer ${good}`] }, body: typeof body === 'string' ? body : JSON.stringify(body) },
      { environment, jira, keyStore: () => store, now: () => NOW, log },
    );
    return { status: response.statusCode, headers: response.headers, body: JSON.parse(response.body), jira, endpoint, log };
  }

  const ask = (operation: string, more: Record<string, unknown> = {}) => ({ operation, correlationId: CID, jira: SETTINGS, ...more });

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
        ask('note', { ticketId: '10042', note: 'x', carryOnIfClosed: 'true' }),
        ask('note', { ticketId: '10042', note: 'x', carryOnIfClosed: 1 }),
        ask('note', { ticketId: '10042', note: 'x', carryOnIfClosed: null }),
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
        maxResults: 50,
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

    it('answers with the open issue when a closed one was carried on in another', async () => {
      const { body, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ found: [issue(DONE), CARRYING] }) });
      assert.deepEqual([body.ticketId, body.ticketNumber, body.state, body.created], ['10050', 'SOC-9', 'open', false]);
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

    // What the client throws when Jira refuses a create, with the fields Jira named.
    const createRefused = (status: number, errors: Record<string, string>) => {
      const reason = Object.entries(errors).map(([field, message]) => `${field}: ${message}`).join(' ') || 'no reason was given';
      return Object.assign(new Refusal(502, 'JiraFailed', `Jira answered ${status} to create the issue: ${reason}`), { jira: { status, reason, fields: Object.keys(errors) } });
    };
    const NOT_ON_SCREEN = { priority: "Field 'priority' cannot be set. It is not on the appropriate screen, or unknown." };

    it('raises the issue without a priority when Jira will not set one, as a team-managed project will not', async () => {
      const refuse = { createIssue: (asked: Loose) => (asked.fields.priority ? createRefused(400, NOT_ON_SCREEN) : null) };
      const { status, body, jira, log } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse }) });
      assert.deepEqual([status, body.ticketNumber, body.state, body.created], [200, 'SOC-7', 'open', true]);

      const [first, second] = jira.named('createIssue').map((call) => call[1]);
      assert.equal(jira.named('createIssue').length, 2);
      assert.deepEqual(first.fields.priority, { name: 'High' });
      assert.equal('priority' in second.fields, false);
      assert.deepEqual({ ...second.fields, priority: first.fields.priority }, first.fields, 'everything else is asked for as it was');
      assert.deepEqual(second.properties, [{ key: 'socIncident', value: { correlationId: CID } }]);
      assert.match(log.lines[0], /^warn Jira would not set the priority High on an issue in SOC \(400\), so the issue is raised without one: priority: Field 'priority' cannot be set\./);
    });

    it('does the same for a priority the site has no name for', async () => {
      const refuse = { createIssue: (asked: Loose) => (asked.fields.priority ? createRefused(400, { priority: 'The priority selected is invalid.' }) : null) };
      const { status, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse }) });
      assert.deepEqual([status, jira.named('createIssue').length], [200, 2]);
    });

    it('asks once and passes on why when Jira refuses for any other reason', async () => {
      const refusals = [
        createRefused(400, { issuetype: 'The issue type selected is invalid.' }),
        createRefused(400, { ...NOT_ON_SCREEN, labels: "Field 'labels' cannot be set." }),
        createRefused(400, {}),
        createRefused(403, NOT_ON_SCREEN),
        createRefused(503, {}),
        new Refusal(502, 'JiraFailed', 'Jira could not be reached to create the issue.'),
      ];
      for (const refusal of refusals) {
        const { status, body, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse: { createIssue: refusal } }) });
        assert.deepEqual([status, body.error.code, jira.named('createIssue').length], [502, 'JiraFailed', 1], refusal.message);
        assert.equal(body.error.message, refusal.message);
      }
    });

    it('fails when Jira refuses the issue without a priority as well', async () => {
      const refuse = { createIssue: (asked: Loose) => createRefused(400, asked.fields.priority ? NOT_ON_SCREEN : { issuetype: 'The issue type selected is invalid.' }) };
      const { status, body, jira } = await send(ask('open', { ticket: TICKET }), { jira: fakeJira({ refuse }) });
      assert.deepEqual([status, body.error.code, jira.named('createIssue').length], [502, 'JiraFailed', 2]);
      assert.match(body.error.message, /issue type selected is invalid/);
    });

    it('does not ask again over a priority it never asked for', async () => {
      const refuse = { createIssue: createRefused(400, NOT_ON_SCREEN) };
      const { status, jira } = await send(ask('open', { ticket: { ...TICKET, severity: 'Medium' } }), { jira: fakeJira({ refuse }) });
      assert.deepEqual([status, jira.named('createIssue').length], [502, 1]);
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
      assert.deepEqual(comment.content.map((node: Loose) => node.type), ['paragraph', 'bulletList']);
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

    it('adds the note to a closed issue and leaves it closed, unless it is asked to carry it on', async () => {
      for (const carryOnIfClosed of [undefined, false]) {
        const { status, body, jira } = await send(ask('note', { ticketId: '10042', note: 'The alert was resolved.', carryOnIfClosed }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
        assert.deepEqual([status, body], [200, { ticketSystem: 'jira', ticketId: '10042', ticketNumber: 'SOC-7', ticketUrl: `${SITE}/browse/SOC-7`, state: 'closed', created: false }]);
        assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'comment']);
      }
    });

    it('asked to carry on, adds the note to an open issue as it always does', async () => {
      const { body, jira } = await send(ask('note', { ticketId: '10042', note: 'The incident changed.', carryOnIfClosed: true }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW }) });
      assert.deepEqual([body.state, body.created, 'reopened' in body, 'continues' in body], ['open', false, false, false]);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'comment']);
    });

    it('asked to carry on, reopens an issue someone closed, says why, then adds the note', async () => {
      const { status, body, jira } = await send(ask('note', { ticketId: '10042', note: 'The incident changed.\n- Alerts: 2 to 3', carryOnIfClosed: true }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.deepEqual([status, body], [200, { ticketSystem: 'jira', ticketId: '10042', ticketNumber: 'SOC-7', ticketUrl: `${SITE}/browse/SOC-7`, state: 'open', created: false, reopened: true }]);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'transitions', 'transition', 'comment']);
      assert.deepEqual(jira.named('transition')[0][2], { transition: { id: '21' } });
      const [, id, comment] = jira.named('comment')[0];
      assert.equal(id, '10042');
      assert.deepEqual(comment.content.map((node: Loose) => node.type), ['paragraph', 'paragraph', 'bulletList']);
      assert.deepEqual(texts(comment), ['The incident is still open in Microsoft Sentinel, so this issue was reopened.', 'The incident changed.', 'Alerts: 2 to 3']);
    });

    it('asked to carry on with no words, still says why the issue was reopened', async () => {
      const { jira } = await send(ask('note', { ticketId: '10042', carryOnIfClosed: true }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.deepEqual(texts(jira.named('comment')[0][2]), ['The incident is still open in Microsoft Sentinel, so this issue was reopened.']);
    });

    it('asked to carry on, carries the incident on in a new issue when the workflow has no way back', async () => {
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, created: NEXT });
      const { status, body, log } = await send(ask('note', { ticketId: '10042', note: 'The incident changed.', carryOnIfClosed: true }), { jira });
      assert.deepEqual([status, body], [200, { ticketSystem: 'jira', ticketId: '10050', ticketNumber: 'SOC-9', ticketUrl: `${SITE}/browse/SOC-9`, state: 'open', created: true, continues: 'SOC-7' }]);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'transitions', 'search', 'issue', 'createIssue', 'comment', 'comment']);
      assert.equal(jira.named('transition').length, 0, 'a move the workflow does not offer is never asked for');

      const [, created] = jira.named('createIssue')[0];
      assert.deepEqual(created.properties, [{ key: 'socIncident', value: { correlationId: CID } }]);
      assert.deepEqual({ ...created.fields, description: undefined }, {
        project: { key: 'SOC' },
        issuetype: { name: 'Task' },
        summary: 'Incident 7001: Unfamiliar sign-in properties for "alex"',
        description: undefined,
        priority: { id: '2' },
        labels: ['sentinel-incident'],
      });
      assert.deepEqual(texts(created.fields.description), [
        'Continues ',
        'SOC-7',
        ', which was closed in Jira while the incident was still open in Microsoft Sentinel, and which Jira would not reopen.',
        "The workflow has no transition from where SOC-7 stands to an open status. It offers: Done, Won't Do.",
        'A sign-in from an unfamiliar location.',
        'Incident number: ',
        '7001',
      ]);
      assert.deepEqual(created.fields.description.content[0].content[1].marks, [{ type: 'link', attrs: { href: `${SITE}/browse/SOC-7` } }]);

      const [toClosed, toNew] = jira.named('comment');
      assert.equal(toClosed[1], '10042');
      assert.deepEqual(texts(toClosed[2]), ['The incident is still open in Microsoft Sentinel and this issue could not be reopened, so it is carried on in ', 'SOC-9', '.']);
      assert.deepEqual(toClosed[2].content[0].content[1].marks, [{ type: 'link', attrs: { href: `${SITE}/browse/SOC-9` } }]);
      assert.equal(toNew[1], '10050');
      assert.deepEqual(texts(toNew[2]), ['The incident changed.']);
      assert.deepEqual(log.lines, [`info note for ${CID}: SOC-9 (open, continues SOC-7), asked by ${CALLER}`]);
    });

    it('asked again, uses the issue that already carries the incident on, and adds the note to it', async () => {
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, found: [issue(DONE), CARRYING], created: { id: '10060', key: 'SOC-11' } });
      const { body } = await send(ask('note', { ticketId: '10042', note: 'The incident changed.', carryOnIfClosed: true }), { jira });
      assert.deepEqual(body, { ticketSystem: 'jira', ticketId: '10050', ticketNumber: 'SOC-9', ticketUrl: `${SITE}/browse/SOC-9`, state: 'open', created: false, continues: 'SOC-7' });
      assert.equal(jira.named('createIssue').length, 0);
      assert.deepEqual(jira.named('comment').map((call) => call[1]), ['10050'], 'the closed issue is told once, when the new one is made');
    });

    it('does not take an issue that carried the incident on and was closed itself for the one that carries it now', async () => {
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, found: [issue(DONE), { ...CARRYING, fields: { status: DONE } }], created: { id: '10060', key: 'SOC-11' } });
      const { body } = await send(ask('note', { ticketId: '10042', note: 'x', carryOnIfClosed: true }), { jira });
      assert.deepEqual([body.ticketNumber, body.created, body.continues], ['SOC-11', true, 'SOC-7']);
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

    it('answers that the issue is still open, and says what the workflow offers, when no transition closes it', async () => {
      const offered = [WORKFLOW[0], WORKFLOW[1], { ...WORKFLOW[2], isAvailable: false }];
      const { status, body, jira, log } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(TO_DO)], transitions: offered }) });
      assert.deepEqual([status, body], [200, {
        ticketSystem: 'jira', ticketId: '10042', ticketNumber: 'SOC-7', ticketUrl: `${SITE}/browse/SOC-7`, state: 'open', created: false,
        refused: 'The workflow has no transition from where SOC-7 stands to a closed status. It offers: To Do, In Progress.',
      }]);
      assert.deepEqual(jira.calls.map((call) => call[0]), ['issue', 'transitions'], 'an issue that was not closed is not told it was');
      assert.deepEqual(log.lines, [`info close for ${CID}: SOC-7 (open, close refused by Jira), asked by ${CALLER}`]);

      const named = await send(ask('close', { ticketId: '10042', jira: { ...SETTINGS, closeStatus: 'Resolved' } }), { jira: fakeJira({ issues: [issue(TO_DO)], transitions: WORKFLOW }) });
      assert.match(named.body.refused, /to the status Resolved\./);
    });

    // What the client throws when Jira answers a call with a status that is not a success.
    const jiraSaid = (status: number, reason: string) => Object.assign(new Refusal(502, 'JiraFailed', `Jira answered ${status} to move the issue: ${reason}`), { jira: { status, reason } });

    it('answers that the issue is still open, in the words Jira used, when a rule of the workflow stops the move', async () => {
      const refusals: [number, string][] = [[400, 'resolution: Resolution is required.'], [403, 'You do not have permission to transition this issue.'], [422, 'The workflow is misconfigured.']];
      for (const [status, reason] of refusals) {
        const refuse = { transition: jiraSaid(status, reason) };
        const { status: answered, body, jira } = await send(ask('close', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW, refuse }) });
        assert.deepEqual([answered, body.state, body.refused], [200, 'open', `Jira refused to close SOC-7 (${status}): ${reason}`]);
        assert.equal(jira.named('comment').length, 0, 'an issue that was not closed is not told it was');
      }
    });

    it('closes an issue whose close was refused before, once nothing holds it open', async () => {
      const { body, jira } = await send(ask('close', { ticketId: '10042', resolution: 'The incident was closed.' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW }) });
      assert.deepEqual([body.state, 'refused' in body], ['closed', false]);
      assert.equal(jira.named('comment').length, 1);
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
      assert.deepEqual([body.state, body.created, body.reopened, 'continues' in body], ['open', false, true, false]);
      assert.deepEqual(jira.named('transition')[0][2], { transition: { id: '21' } });
      assert.deepEqual(texts(jira.named('comment')[0][2]), ['The incident was reopened.']);
    });

    it('falls back to a to do status, and takes a named one', async () => {
      const toDoOnly = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(DONE)], transitions: [WORKFLOW[0], WORKFLOW[2]] }) });
      assert.deepEqual(toDoOnly.jira.named('transition')[0][2], { transition: { id: '11' } });

      const named = await send(ask('reopen', { ticketId: '10042', jira: { ...SETTINGS, reopenStatus: 'To Do' } }), { jira: fakeJira({ issues: [issue(DONE)], transitions: WORKFLOW }) });
      assert.deepEqual(named.jira.named('transition')[0][2], { transition: { id: '11' } });
    });

    // What the client throws when Jira answers a call with a status that is not a success.
    const jiraSaid = (status: number, reason: string, what = 'move the issue') => Object.assign(new Refusal(502, 'JiraFailed', `Jira answered ${status} to ${what}: ${reason}`), { jira: { status, reason } });

    it('carries the incident on in a new issue when a rule of the workflow stops the move', async () => {
      for (const status of [400, 403, 422]) {
        const refuse = { transition: jiraSaid(status, 'Only the reporter may reopen.') };
        const jira = fakeJira({ issues: [closedIssue()], transitions: WORKFLOW, refuse, created: NEXT });
        const { status: answered, body, log } = await send(ask('reopen', { ticketId: '10042', note: 'The incident was reopened.\n- Status: Closed to Active' }), { jira });
        assert.deepEqual([answered, body], [200, { ticketSystem: 'jira', ticketId: '10050', ticketNumber: 'SOC-9', ticketUrl: `${SITE}/browse/SOC-9`, state: 'open', created: true, continues: 'SOC-7' }]);

        const [, created] = jira.named('createIssue')[0];
        assert.deepEqual(texts(created.fields.description).slice(0, 4), [
          'Continues ',
          'SOC-7',
          ', which Jira would not reopen when the incident was reopened in Microsoft Sentinel.',
          `Jira refused to reopen SOC-7 (${status}): Only the reporter may reopen.`,
        ]);
        const [toClosed, toNew] = jira.named('comment');
        assert.deepEqual([toClosed[1], texts(toClosed[2])], ['10042', ['The incident was reopened in Microsoft Sentinel and this issue could not be reopened, so it is carried on in ', 'SOC-9', '.']]);
        assert.deepEqual([toNew[1], texts(toNew[2])], ['10050', ['The incident was reopened.', 'Status: Closed to Active']]);
        assert.deepEqual(log.lines, [`info reopen for ${CID}: SOC-9 (open, continues SOC-7), asked by ${CALLER}`]);
      }
    });

    it('carries the incident on when the workflow has no way back, and says so with no words of its own to add', async () => {
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, created: NEXT });
      const { body } = await send(ask('reopen', { ticketId: '10042' }), { jira });
      assert.deepEqual([body.ticketNumber, body.created, body.continues], ['SOC-9', true, 'SOC-7']);
      assert.deepEqual(texts(jira.named('comment')[1][2]), ['The incident was reopened.']);
    });

    it('still says Jira failed when the move met an outage, another change at the same moment, or an issue that has gone', async () => {
      for (const status of [404, 409, 429, 500, 503]) {
        const refuse = { transition: jiraSaid(status, 'no reason was given') };
        const { status: answered, body, jira } = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [closedIssue()], transitions: WORKFLOW, refuse }) });
        assert.deepEqual([answered, body.error.code], [502, 'JiraFailed'], `Jira's ${status}`);
        assert.equal(jira.named('createIssue').length, 0, 'an outage is never read as a refusal');
      }
    });

    it('creates nothing when the search for an issue that already carries the incident on fails', async () => {
      const refuse = { search: new Refusal(502, 'JiraFailed', 'Jira answered 503 to search for the issue: no reason was given') };
      const { status, jira } = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse }) });
      assert.equal(status, 502);
      assert.equal(jira.named('createIssue').length, 0);
    });

    it('makes the new issue without what it copied when Jira refuses the copy', async () => {
      const refuse = { createIssue: (asked: Loose) => (asked.fields.priority ? jiraSaid(400, "priority: The priority selected is invalid.", 'create the issue') : null) };
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse, created: NEXT });
      const { status, body, log } = await send(ask('reopen', { ticketId: '10042', note: 'The incident was reopened.' }), { jira });
      assert.deepEqual([status, body.ticketNumber, body.created, body.continues], [200, 'SOC-9', true, 'SOC-7']);

      const [first, second] = jira.named('createIssue').map((call) => call[1].fields);
      assert.deepEqual(first.priority, { id: '2' });
      assert.equal('priority' in second, false);
      assert.deepEqual(texts(second.description), [
        'Continues ',
        'SOC-7',
        ', which Jira would not reopen when the incident was reopened in Microsoft Sentinel.',
        "The workflow has no transition from where SOC-7 stands to an open status. It offers: Done, Won't Do.",
      ]);
      assert.deepEqual([second.summary, second.project, second.labels], [first.summary, { key: 'SOC' }, ['sentinel-incident']]);
      assert.match(log.lines[0], /^warn Jira refused a copy of SOC-7 \(400\), so the issue that carries it on is made without the copy: priority: The priority selected is invalid\.$/);
    });

    it('fails when Jira refuses the new issue without the copy too, or fails for any other reason', async () => {
      const always = { createIssue: jiraSaid(400, 'issuetype: The issue type selected is invalid.', 'create the issue') };
      const refused = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse: always }) });
      assert.deepEqual([refused.status, refused.body.error.code, refused.jira.named('createIssue').length], [502, 'JiraFailed', 2]);

      const outage = { createIssue: jiraSaid(503, 'no reason was given', 'create the issue') };
      const failed = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse: outage }) });
      assert.deepEqual([failed.status, failed.jira.named('createIssue').length], [502, 1], 'a create that may have landed is not asked twice');
    });

    it('still answers with the new issue when the closed one cannot be told where the incident went', async () => {
      const refuse = { comment: (id: string) => (id === '10042' ? jiraSaid(403, 'You do not have permission to comment on this issue.', 'add the comment') : null) };
      const jira = fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse, created: NEXT });
      const { status, body, log } = await send(ask('reopen', { ticketId: '10042', note: 'The incident was reopened.' }), { jira });
      assert.deepEqual([status, body.ticketNumber, body.continues], [200, 'SOC-9', 'SOC-7']);
      assert.deepEqual(jira.named('comment').map((call) => call[1]), ['10042', '10050']);
      assert.match(log.lines[0], /^warn SOC-7 could not be told that SOC-9 carries its incident on: /);
    });

    it('fails when the note cannot be added to the new issue, so the caller asks again and the note is not lost', async () => {
      const refuse = { comment: (id: string) => (id === '10050' ? jiraSaid(503, 'no reason was given', 'add the comment') : null) };
      const { status, body } = await send(ask('reopen', { ticketId: '10042', note: 'x' }), { jira: fakeJira({ issues: [closedIssue()], transitions: ONE_WAY, refuse, created: NEXT }) });
      assert.deepEqual([status, body.error.code], [502, 'JiraFailed']);
    });

    it('changes nothing when the issue is already open', async () => {
      const { body, jira } = await send(ask('reopen', { ticketId: '10042' }), { jira: fakeJira({ issues: [issue(IN_PROGRESS)], transitions: WORKFLOW }) });
      assert.deepEqual([body.state, 'reopened' in body], ['open', false]);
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
