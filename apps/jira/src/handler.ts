// One request to the web trigger, from the first byte to the answer. The order matters: the caller
// is proved before a word of the body is read, and the body is checked before Jira is touched.

import { verifyToken } from './auth';
import type { KeyStore } from './auth';
import type { JiraClient } from './client';
import { readConfig } from './config';
import type { Environment } from './config';
import { parseRequest } from './contract';
import { Refusal } from './errors';
import * as tickets from './tickets';
import type { Log } from './tickets';

// A request as Forge's web trigger gives it, as far as it is read here. Nothing in it is taken on
// trust, so every part is optional.
export interface TriggerRequest {
  method?: string;
  headers?: Record<string, string[] | string | undefined>;
  body?: unknown;
}

// An answer as Forge's web trigger takes it. Forge gives header values as lists and takes them back
// the same way.
export interface TriggerResponse {
  statusCode: number;
  headers: Record<string, string[]>;
  body: string;
}

// What a request is answered with.
export interface Dependencies {
  // The app's environment variables.
  environment: Environment;
  // The Jira client (client.ts).
  jira: JiraClient;
  // Gives the signing keys for a tenant (auth.ts).
  keyStore: (tenantId: string) => Pick<KeyStore, 'key'>;
  now?: () => number;
  // Where a line about each request goes. Tokens and ticket contents never do.
  log?: Log;
}

function respond(status: number, body: unknown, headers: Record<string, string[]> = {}): TriggerResponse {
  return {
    statusCode: status,
    headers: { 'Content-Type': ['application/json'], 'Cache-Control': ['no-store'], ...headers },
    body: JSON.stringify(body),
  };
}

// A request header by name, whatever case it arrived in.
function header(request: TriggerRequest | null | undefined, name: string): string {
  for (const [key, value] of Object.entries(request?.headers ?? {})) {
    if (key.toLowerCase() === name) return String(Array.isArray(value) ? (value[0] ?? '') : (value ?? ''));
  }
  return '';
}

// Answers one request.
export async function handle(request: TriggerRequest | null | undefined, { environment, jira, keyStore, now = Date.now, log = console }: Dependencies): Promise<TriggerResponse> {
  let operation = '';
  let correlationId = '';
  try {
    if (String(request?.method ?? '').toUpperCase() !== 'POST') {
      throw new Refusal(405, 'MethodNotAllowed', 'Only POST is answered.', { Allow: ['POST'] });
    }
    const config = readConfig(environment);

    const presented = /^Bearer\s+(\S+)$/i.exec(header(request, 'authorization').trim());
    if (presented === null) {
      throw new Refusal(401, 'MissingToken', 'No bearer token was presented.', { 'WWW-Authenticate': ['Bearer'] });
    }
    const caller = await verifyToken(presented[1], { ...config, keyStore: keyStore(config.tenantId), now });

    const ask = parseRequest(request?.body, config);
    ({ operation, correlationId } = ask);
    const result = await tickets.run(jira, ask, config, log);
    // What the answer says beyond the issue and its state, in the same line: an issue reopened, an
    // issue that carries another on, or a close Jira would not make. Jira's reason is in the answer
    // and not in the log.
    const more = [result.reopened ? ', reopened' : '', result.continues ? `, continues ${result.continues}` : '', result.refused ? ', close refused by Jira' : ''].join('');
    log.info(`${operation} for ${correlationId}: ${result.ticketNumber} (${result.state}${more}), asked by ${caller.objectId}`);
    return respond(200, result);
  } catch (error) {
    if (error instanceof Refusal) {
      log.warn(`Refused (${error.status} ${error.code})${operation ? ` ${operation} for ${correlationId}` : ''}: ${error.detail ?? error.message}`);
      return respond(error.status, { error: { code: error.code, message: error.message } }, error.headers);
    }
    const fault = (error as { stack?: unknown } | null | undefined)?.stack ?? error;
    log.error(`Failed${operation ? ` ${operation} for ${correlationId}` : ''}: ${fault}`);
    return respond(500, { error: { code: 'Unexpected', message: 'The app failed in a way it did not expect. Its log has the detail.' } });
  }
}
