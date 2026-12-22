// What the tests share: a key pair standing in for Microsoft Entra ID's, tokens signed with it, a
// stand-in for the endpoint that serves the public keys, and a stand-in for Jira. Nothing here
// reaches a network.

import { generateKeyPairSync, sign } from 'node:crypto';
import type { KeyObject } from 'node:crypto';

import type { Fetch } from '../src/auth';
import type { JiraClient } from '../src/client';
import type { Log } from '../src/tickets';

// What a test reads without knowing its shape ahead of time: a parsed answer, a recorded call, an
// issue made up for one case. The assertions say what it must hold.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Loose = any;

export const TENANT = '11111111-1111-1111-1111-111111111111';
export const AUDIENCE = '22222222-2222-2222-2222-222222222222';
export const CALLER = '33333333-3333-3333-3333-333333333333';
export const NOW = Date.UTC(2026, 0, 10, 0, 0, 0);
export const SECONDS = NOW / 1000;
export const SITE = 'https://example.atlassian.net';

export const ENVIRONMENT = {
  ENTRA_TENANT_ID: TENANT,
  ENTRA_AUDIENCE: AUDIENCE,
  ENTRA_ALLOWED_OBJECT_IDS: CALLER,
};

export function keyPair(bits = 2048) {
  return generateKeyPairSync('rsa', { modulusLength: bits });
}

export type KeyPair = ReturnType<typeof keyPair>;

// A public key as Microsoft Entra ID publishes one.
export function published(publicKey: KeyObject, kid: string, extra: Record<string, unknown> = {}) {
  return { ...publicKey.export({ format: 'jwk' }), kid, use: 'sig', ...extra };
}

function encode(value: unknown): string {
  return Buffer.from(JSON.stringify(value)).toString('base64url');
}

// A token as Microsoft Entra ID issues one to a managed identity, with any part changed.
export function token(privateKey: KeyObject, { header = {}, claims = {} }: { header?: Record<string, unknown>; claims?: Record<string, unknown> } = {}): string {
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
  const signature = sign('RSA-SHA256', Buffer.from(signed), privateKey).toString('base64url');
  return `${signed}.${signature}`;
}

export interface KeyEndpoint {
  keys: unknown[];
  reads: number;
  urls: string[];
  down: boolean;
  fetch: Fetch;
}

// The endpoint that serves the tenant's public keys. It counts how often it was read.
export function keyEndpoint(keys: unknown[]): KeyEndpoint {
  const endpoint: KeyEndpoint = {
    keys,
    reads: 0,
    urls: [],
    down: false,
    fetch: async (url) => {
      endpoint.reads += 1;
      endpoint.urls.push(url);
      if (endpoint.down) throw new Error('unreachable');
      return { ok: true, status: 200, json: async () => ({ keys: endpoint.keys }) };
    },
  };
  return endpoint;
}

// One call the stand-in for Jira was given: its name, then what it was called with.
export type Call = [name: string, ...given: Loose[]];

// What a call fails with: what the client would throw, or a function that is given the call and
// says what to throw, or nothing to let that one through.
export type Refuse = Record<string, Error | ((...given: Loose[]) => Error | null) | undefined>;

export interface FakeJiraOptions {
  found?: Loose[];
  issues?: Loose[];
  transitions?: Loose[];
  refuse?: Refuse;
  created?: { id: string; key: string };
}

export interface FakeJira extends JiraClient {
  calls: Call[];
  named(name: string): Call[];
}

// Jira, as the app's client sees it. It records every call and answers from what it was given.
// `refuse` names the calls Jira fails. `created` is the issue a create answers with.
export function fakeJira({ found = [], issues = [], transitions = [], refuse = {}, created = { id: '10042', key: 'SOC-7' } }: FakeJiraOptions = {}): FakeJira {
  const calls: Call[] = [];
  const record = (name: string, ...given: Loose[]) => {
    calls.push([name, ...given]);
    const refusal = refuse[name];
    const failure = typeof refusal === 'function' ? refusal(...given) : refusal;
    if (failure) throw failure;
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
      return { ...created, self: `${SITE}/rest/api/3/issue/${created.id}` };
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

export interface QuietLog extends Log {
  lines: string[];
}

// A log that keeps what it was told and prints nothing.
export function quietLog(): QuietLog {
  const lines: string[] = [];
  const keep = (level: string) => (line: string) => lines.push(`${level} ${line}`);
  return { lines, info: keep('info'), warn: keep('warn'), error: keep('error') };
}
