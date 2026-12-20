'use strict';

// What the tests share: a key pair standing in for Microsoft Entra ID's, tokens signed with it, a
// stand-in for the endpoint that serves the public keys, and a stand-in for Jira. Nothing here
// reaches a network.

const crypto = require('node:crypto');

const TENANT = '11111111-1111-1111-1111-111111111111';
const AUDIENCE = '22222222-2222-2222-2222-222222222222';
const CALLER = '33333333-3333-3333-3333-333333333333';
const NOW = Date.UTC(2026, 0, 10, 0, 0, 0);
const SECONDS = NOW / 1000;
const SITE = 'https://example.atlassian.net';

const ENVIRONMENT = {
  ENTRA_TENANT_ID: TENANT,
  ENTRA_AUDIENCE: AUDIENCE,
  ENTRA_ALLOWED_OBJECT_IDS: CALLER,
};

function keyPair(bits = 2048) {
  return crypto.generateKeyPairSync('rsa', { modulusLength: bits });
}

// A public key as Microsoft Entra ID publishes one.
function published(publicKey, kid, extra = {}) {
  return { ...publicKey.export({ format: 'jwk' }), kid, use: 'sig', ...extra };
}

function encode(value) {
  return Buffer.from(JSON.stringify(value)).toString('base64url');
}

// A token as Microsoft Entra ID issues one to a managed identity, with any part changed.
function token(privateKey, { header = {}, claims = {} } = {}) {
  const head = { typ: 'JWT', alg: 'RS256', kid: 'key-1', ...header };
  const body = {
    iss: `https://login.microsoftonline.com/${TENANT}/v2.0`,
    tid: TENANT,
    aud: AUDIENCE,
    oid: CALLER,
    sub: CALLER,
    iat: SECONDS - 60,
    nbf: SECONDS - 60,
    exp: SECONDS + 3600,
    ...claims,
  };
  const signed = `${encode(head)}.${encode(body)}`;
  const signature = crypto.sign('RSA-SHA256', Buffer.from(signed), privateKey).toString('base64url');
  return `${signed}.${signature}`;
}

// The endpoint that serves the tenant's public keys. It counts how often it was read.
function keyEndpoint(keys) {
  const endpoint = { keys, reads: 0, urls: [], down: false };
  endpoint.fetch = async (url) => {
    endpoint.reads += 1;
    endpoint.urls.push(url);
    if (endpoint.down) throw new Error('unreachable');
    return { ok: true, status: 200, json: async () => ({ keys: endpoint.keys }) };
  };
  return endpoint;
}

// Jira, as the app's client sees it. It records every call and answers from what it was given.
function fakeJira({ found = [], issues = [], transitions = [], refuse = {} } = {}) {
  const calls = [];
  const record = (name, ...given) => {
    calls.push([name, ...given]);
    if (refuse[name]) throw refuse[name];
  };
  return {
    calls,
    named: (name) => calls.filter((call) => call[0] === name),
    siteUrl: async () => SITE,
    search: async (query) => {
      record('search', query);
      return { issues: found, isLast: true };
    },
    createIssue: async (issue) => {
      record('createIssue', issue);
      return { id: '10042', key: 'SOC-7', self: `${SITE}/rest/api/3/issue/10042` };
    },
    issue: async (id, options) => {
      record('issue', id, options);
      return issues.find((issue) => issue.id === id || issue.key === id) ?? null;
    },
    comment: async (id, body) => {
      record('comment', id, body);
      return { id: '1' };
    },
    transitions: async (id) => {
      record('transitions', id);
      return transitions;
    },
    transition: async (id, change) => {
      record('transition', id, change);
      return null;
    },
  };
}

// A log that keeps what it was told and prints nothing.
function quietLog() {
  const lines = [];
  const keep = (level) => (line) => lines.push(`${level} ${line}`);
  return { lines, info: keep('info'), warn: keep('warn'), error: keep('error') };
}

module.exports = { TENANT, AUDIENCE, CALLER, NOW, SECONDS, SITE, ENVIRONMENT, keyPair, published, token, keyEndpoint, fakeJira, quietLog };
