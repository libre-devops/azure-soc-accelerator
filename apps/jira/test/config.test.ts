import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { readConfig } from '../src/config';
import { Refusal } from '../src/errors';
import { TENANT, AUDIENCE, CALLER, ENVIRONMENT } from './helpers';

const notConfigured = (pattern: RegExp) => (error: unknown) =>
  error instanceof Refusal && error.name === 'Refusal' && error.status === 503 && error.code === 'NotConfigured' && pattern.test(String(error.detail));

describe('the settings', () => {
  it('reads the tenant, the audience in both forms, and who may call', () => {
    assert.deepEqual(readConfig(ENVIRONMENT), {
      tenantId: TENANT,
      audiences: [AUDIENCE, `api://${AUDIENCE}`],
      allowedObjectIds: [CALLER],
      allowedProjects: [],
    });
  });

  it('takes several of each, with spaces, in any case', () => {
    const second = '44444444-4444-4444-4444-444444444444';
    const config = readConfig({
      ENTRA_TENANT_ID: ` ${TENANT.toUpperCase()} `,
      ENTRA_AUDIENCE: `api://${AUDIENCE.toUpperCase()}, api://soc-tickets`,
      ENTRA_ALLOWED_OBJECT_IDS: `${CALLER.toUpperCase()} , ${second}`,
      JIRA_ALLOWED_PROJECTS: 'soc, SEC_2',
    });
    assert.deepEqual(config, {
      tenantId: TENANT,
      audiences: [`api://${AUDIENCE}`, AUDIENCE, 'api://soc-tickets'],
      allowedObjectIds: [CALLER, second],
      allowedProjects: ['SOC', 'SEC_2'],
    });
  });

  it('refuses to start without each setting, and says which in its own detail', () => {
    assert.throws(() => readConfig({}), notConfigured(/ENTRA_TENANT_ID.*ENTRA_AUDIENCE.*ENTRA_ALLOWED_OBJECT_IDS/));
    assert.throws(() => readConfig({ ...ENVIRONMENT, ENTRA_TENANT_ID: 'contoso.onmicrosoft.com' }), notConfigured(/^ENTRA_TENANT_ID must be the tenant id/));
    assert.throws(() => readConfig({ ...ENVIRONMENT, ENTRA_AUDIENCE: ' , ' }), notConfigured(/^ENTRA_AUDIENCE/));
    assert.throws(() => readConfig({ ...ENVIRONMENT, ENTRA_ALLOWED_OBJECT_IDS: `${CALLER},everyone` }), notConfigured(/^ENTRA_ALLOWED_OBJECT_IDS/));
    assert.throws(() => readConfig({ ...ENVIRONMENT, JIRA_ALLOWED_PROJECTS: 'SOC, not a key' }), notConfigured(/^JIRA_ALLOWED_PROJECTS/));
  });

  it('never tells the caller what is wrong', () => {
    assert.throws(() => readConfig({}), (error: unknown) => error instanceof Error && error.message === 'The app is not configured to answer yet.');
  });
});
