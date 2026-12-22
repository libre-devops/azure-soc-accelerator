import { Refusal } from './errors';

const GUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const PROJECT_KEY = /^[A-Z][A-Z0-9_]{1,19}$/;

// The app's environment variables, as Forge gives them.
export type Environment = Record<string, string | undefined>;

// The app's settings, once read and checked.
export interface Config {
  tenantId: string;
  audiences: string[];
  allowedObjectIds: string[];
  allowedProjects: string[];
}

function list(value: unknown): string[] {
  return String(value ?? '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

// Reads the app's settings from its Forge environment variables. A setting that is missing or
// malformed stops every request: an app that cannot tell who may call it answers nobody.
//
//   ENTRA_TENANT_ID           The Microsoft Entra tenant whose tokens are accepted.
//   ENTRA_AUDIENCE            The audience the tokens must be issued for: the application id of
//                             the app registration that stands for this app. Several are separated
//                             by commas.
//   ENTRA_ALLOWED_OBJECT_IDS  The object id of each managed identity allowed to call, separated by
//                             commas. A valid token from any other identity is refused.
//   JIRA_ALLOWED_PROJECTS     Optional. Project keys separated by commas. When set, the app works
//                             in those projects and no others.
export function readConfig(environment: Environment): Config {
  const problems: string[] = [];

  const tenantId = String(environment.ENTRA_TENANT_ID ?? '').trim().toLowerCase();
  if (!GUID.test(tenantId)) problems.push('ENTRA_TENANT_ID must be the tenant id (a GUID)');

  const audiences = new Set<string>();
  for (const given of list(environment.ENTRA_AUDIENCE)) {
    const audience = given.toLowerCase();
    audiences.add(audience);
    // Microsoft Entra ID writes the application id into a version 2 token and
    // api://<application id> into a version 1 token. Both name the same app registration, so
    // naming either accepts both.
    if (GUID.test(audience)) audiences.add(`api://${audience}`);
    if (audience.startsWith('api://') && GUID.test(audience.slice(6))) audiences.add(audience.slice(6));
  }
  if (audiences.size === 0) problems.push('ENTRA_AUDIENCE must name the audience the tokens are issued for');

  const allowedObjectIds = list(environment.ENTRA_ALLOWED_OBJECT_IDS).map((id) => id.toLowerCase());
  if (allowedObjectIds.length === 0 || !allowedObjectIds.every((id) => GUID.test(id))) {
    problems.push('ENTRA_ALLOWED_OBJECT_IDS must list the object id (a GUID) of each identity allowed to call');
  }

  const allowedProjects = list(environment.JIRA_ALLOWED_PROJECTS).map((key) => key.toUpperCase());
  if (!allowedProjects.every((key) => PROJECT_KEY.test(key))) {
    problems.push('JIRA_ALLOWED_PROJECTS must be project keys separated by commas');
  }

  if (problems.length > 0) {
    // The caller is told only that the app is not ready. What is wrong goes to the app's log,
    // which its owner reads with `forge logs`.
    const refusal = new Refusal(503, 'NotConfigured', 'The app is not configured to answer yet.');
    refusal.detail = problems.join('; ');
    throw refusal;
  }
  return { tenantId, audiences: [...audiences], allowedObjectIds, allowedProjects };
}
