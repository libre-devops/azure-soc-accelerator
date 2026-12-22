import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { before, describe, it } from 'node:test';

import { KeyStore, verifyToken, KEY_LIFETIME_MS, KEY_READ_GAP_MS } from '../src/auth';
import { readConfig } from '../src/config';
import type { Config } from '../src/config';
import { Refusal } from '../src/errors';
import { TENANT, AUDIENCE, CALLER, NOW, SECONDS, ENVIRONMENT, keyPair, published, token, keyEndpoint } from './helpers';
import type { KeyPair } from './helpers';

describe('checking a token', () => {
  let entra: KeyPair;
  let other: KeyPair;
  let config: Config;

  before(() => {
    entra = keyPair();
    other = keyPair();
    config = readConfig(ENVIRONMENT);
  });

  // A fresh key store and clock for each check, so no test leans on another's reads.
  function setup(keys: unknown[] = [published(entra.publicKey, 'key-1')]) {
    const clock = { now: NOW };
    const endpoint = keyEndpoint(keys);
    const keyStore = new KeyStore({ tenantId: TENANT, fetch: endpoint.fetch, now: () => clock.now });
    const check = (presented: string) => verifyToken(presented, { ...config, keyStore, now: () => clock.now });
    return { clock, endpoint, keyStore, check };
  }

  const refused = (status: number, code: string) => (error: unknown) =>
    error instanceof Refusal && error.name === 'Refusal' && error.status === status && error.code === code;

  it('accepts a token the tenant issued to an allowed identity for this app', async () => {
    const { check, endpoint } = setup();
    assert.deepEqual(await check(token(entra.privateKey)), { objectId: CALLER, tenantId: TENANT });
    assert.deepEqual(endpoint.urls, [`https://login.microsoftonline.com/${TENANT}/discovery/v2.0/keys`]);
  });

  it('accepts a version 1 token: the other issuer form and api:// on the audience', async () => {
    const { check } = setup();
    const presented = token(entra.privateKey, { claims: { iss: `https://sts.windows.net/${TENANT}/`, aud: `api://${AUDIENCE}` } });
    assert.equal((await check(presented)).objectId, CALLER);
  });

  it('refuses a token signed by another key that claims the same key id', async () => {
    const { check } = setup();
    await assert.rejects(check(token(other.privateKey)), refused(401, 'InvalidToken'));
  });

  it('refuses a token whose claims were changed after it was signed', async () => {
    const { check } = setup();
    const [head, , signature] = token(entra.privateKey).split('.');
    const body = Buffer.from(JSON.stringify({ iss: `https://login.microsoftonline.com/${TENANT}/v2.0`, tid: TENANT, aud: AUDIENCE, oid: CALLER, exp: SECONDS + 99999 })).toString('base64url');
    await assert.rejects(check(`${head}.${body}.${signature}`), refused(401, 'InvalidToken'));
  });

  it('refuses an unsigned token', async () => {
    const { check, endpoint } = setup();
    const [, body] = token(entra.privateKey).split('.');
    const head = Buffer.from(JSON.stringify({ typ: 'JWT', alg: 'none', kid: 'key-1' })).toString('base64url');
    await assert.rejects(check(`${head}.${body}.AA`), refused(401, 'InvalidToken'));
    await assert.rejects(check(`${head}.${body}.`), refused(401, 'InvalidToken'));
    assert.equal(endpoint.reads, 0, 'the keys are not even read for a token that is not RS256');
  });

  it('refuses a token signed with the public key as if it were a shared secret', async () => {
    const { check } = setup();
    const head = Buffer.from(JSON.stringify({ typ: 'JWT', alg: 'HS256', kid: 'key-1' })).toString('base64url');
    const [, body] = token(entra.privateKey).split('.');
    const secret = entra.publicKey.export({ type: 'spki', format: 'pem' });
    const signature = createHmac('sha256', secret).update(`${head}.${body}`).digest('base64url');
    await assert.rejects(check(`${head}.${body}.${signature}`), refused(401, 'InvalidToken'));
  });

  it('refuses an expired token, with a minute allowed for clocks that disagree', async () => {
    const { check } = setup();
    assert.equal((await check(token(entra.privateKey, { claims: { exp: SECONDS - 30 } }))).objectId, CALLER);
    await assert.rejects(check(token(entra.privateKey, { claims: { exp: SECONDS - 60 } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { exp: 'never' } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { exp: undefined } })), refused(401, 'InvalidToken'));
  });

  it('refuses a token that is not valid yet', async () => {
    const { check } = setup();
    assert.equal((await check(token(entra.privateKey, { claims: { nbf: SECONDS + 30 } }))).objectId, CALLER);
    await assert.rejects(check(token(entra.privateKey, { claims: { nbf: SECONDS + 120 } })), refused(401, 'InvalidToken'));
  });

  it('refuses a token for another audience, however it is written', async () => {
    const { check } = setup();
    await assert.rejects(check(token(entra.privateKey, { claims: { aud: 'https://management.azure.com/' } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { aud: [AUDIENCE] } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { aud: undefined } })), refused(401, 'InvalidToken'));
  });

  it('refuses a token from another tenant', async () => {
    const { check } = setup();
    const elsewhere = '99999999-9999-9999-9999-999999999999';
    await assert.rejects(check(token(entra.privateKey, { claims: { iss: `https://login.microsoftonline.com/${elsewhere}/v2.0` } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { tid: elsewhere } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { claims: { iss: `https://login.microsoftonline.com/${TENANT}/v2.0/extra` } })), refused(401, 'InvalidToken'));
  });

  it('refuses a good token from an identity it has not been told to answer', async () => {
    const { check } = setup();
    await assert.rejects(check(token(entra.privateKey, { claims: { oid: '44444444-4444-4444-4444-444444444444' } })), refused(403, 'CallerNotAllowed'));
    await assert.rejects(check(token(entra.privateKey, { claims: { oid: undefined } })), refused(403, 'CallerNotAllowed'));
  });

  it('refuses what is not a token at all', async () => {
    const { check } = setup();
    const good = token(entra.privateKey);
    for (const presented of ['', 'abc', 'a.b', 'a.b.c.d', `${good}=`, good.replace('.', '. '), `!!.${good.split('.')[1]}.AA`, 'x'.repeat(20000)]) {
      await assert.rejects(check(presented), refused(401, 'InvalidToken'), `accepted ${presented.slice(0, 20)}`);
    }
    const notJson = Buffer.from('not json').toString('base64url');
    await assert.rejects(check(`${notJson}.${notJson}.AA`), refused(401, 'InvalidToken'));
    const list = Buffer.from('[1]').toString('base64url');
    await assert.rejects(check(`${list}.${list}.AA`), refused(401, 'InvalidToken'));
  });

  it('reads the keys again for a key id it has not seen, but only once a minute', async () => {
    const { check, endpoint, clock } = setup();
    await check(token(entra.privateKey));
    assert.equal(endpoint.reads, 1);

    const unknown = token(other.privateKey, { header: { kid: 'key-9' } });
    await assert.rejects(check(unknown), refused(401, 'InvalidToken'));
    await assert.rejects(check(unknown), refused(401, 'InvalidToken'));
    assert.equal(endpoint.reads, 1, 'a made-up key id inside the minute causes no read');

    clock.now += KEY_READ_GAP_MS;
    await assert.rejects(check(unknown), refused(401, 'InvalidToken'));
    assert.equal(endpoint.reads, 2);
  });

  it('accepts a token signed with a key the tenant has rolled to', async () => {
    const { check, endpoint, clock } = setup();
    await check(token(entra.privateKey));
    endpoint.keys = [published(entra.publicKey, 'key-1'), published(other.publicKey, 'key-2')];
    clock.now += KEY_READ_GAP_MS;
    assert.equal((await check(token(other.privateKey, { header: { kid: 'key-2' }, claims: { exp: SECONDS + 7200 } }))).objectId, CALLER);
  });

  it('reads the keys again after an hour, and forgets a key the tenant has withdrawn', async () => {
    const { check, endpoint, clock } = setup();
    await check(token(entra.privateKey));
    endpoint.keys = [published(other.publicKey, 'key-2')];
    clock.now += KEY_LIFETIME_MS;
    await assert.rejects(check(token(entra.privateKey, { claims: { exp: SECONDS + 7200 } })), refused(401, 'InvalidToken'));
    assert.equal(endpoint.reads, 2);
  });

  it('says the keys are unavailable when they cannot be read, and never accepts without them', async () => {
    const { check, endpoint, clock } = setup();
    endpoint.down = true;
    await assert.rejects(check(token(entra.privateKey)), refused(503, 'KeysUnavailable'));
    await assert.rejects(check(token(entra.privateKey)), refused(503, 'KeysUnavailable'));
    assert.equal(endpoint.reads, 1, 'a failed read is not repeated inside the minute');

    endpoint.down = false;
    clock.now += KEY_READ_GAP_MS;
    assert.equal((await check(token(entra.privateKey))).objectId, CALLER);
  });

  it('shares one read between requests that arrive together', async () => {
    const { check, endpoint } = setup();
    await Promise.all([check(token(entra.privateKey)), check(token(entra.privateKey)), check(token(entra.privateKey))]);
    assert.equal(endpoint.reads, 1);
  });

  it('ignores a published key that is too short, is not for signing or is not RSA', async () => {
    const short = keyPair(1024);
    const { check } = setup([
      published(short.publicKey, 'short'),
      published(entra.publicKey, 'for-encryption', { use: 'enc' }),
      { kty: 'EC', kid: 'curve', crv: 'P-256', x: 'AA', y: 'AA' },
      { kty: 'RSA', kid: 'broken', n: '!!', e: 'AQAB' },
      published(other.publicKey, 'key-2'),
    ]);
    await assert.rejects(check(token(short.privateKey, { header: { kid: 'short' } })), refused(401, 'InvalidToken'));
    await assert.rejects(check(token(entra.privateKey, { header: { kid: 'for-encryption' } })), refused(401, 'InvalidToken'));
    assert.equal((await check(token(other.privateKey, { header: { kid: 'key-2' } }))).objectId, CALLER);
  });

  it('says the keys are unavailable when the endpoint lists none it can use', async () => {
    const { check } = setup([]);
    await assert.rejects(check(token(entra.privateKey)), refused(503, 'KeysUnavailable'));
  });
});
