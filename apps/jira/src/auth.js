'use strict';

// Left as it comes, a web trigger answers anyone who has its address. Forge can check a shared
// secret for one, but a shared secret is stored on both sides and has to be rotated, and this
// design stores none. So the app proves the caller here instead. The caller presents an access
// token Microsoft Entra ID issued to a managed identity, and this checks, in order: that it is a
// JSON Web Token signed with RS256, that the signature is by one of the tenant's own keys, that
// the tenant issued it, that it was issued for this app and nothing else, that it is inside its
// lifetime, and that the identity is one this app has been told to answer. Nothing here is a
// secret: the keys it checks against are public.

const crypto = require('node:crypto');
const { Refusal } = require('./errors');

const AUTHORITY = 'https://login.microsoftonline.com';
const CLOCK_SKEW_SECONDS = 60;
const KEY_LIFETIME_MS = 60 * 60 * 1000;
const KEY_READ_GAP_MS = 60 * 1000;
const KEY_READ_TIMEOUT_MS = 5000;
const MAX_TOKEN_LENGTH = 16 * 1024;
const MIN_MODULUS_BITS = 2048;

function invalid(message) {
  return new Refusal(401, 'InvalidToken', message, { 'WWW-Authenticate': ['Bearer'] });
}

function unavailable() {
  return new Refusal(503, 'KeysUnavailable', "Microsoft Entra ID's signing keys could not be read, so no token can be checked.");
}

// The tenant's signing keys, read from Microsoft Entra ID and kept for an hour. A token signed
// with a key that is not in the set makes it read the set again, because keys are rolled without
// notice, but not more than once a minute: a stream of made-up key ids must not turn this app into
// a way of hammering Microsoft Entra ID.
class KeyStore {
  constructor({ tenantId, fetch, now = Date.now, authority = AUTHORITY }) {
    this.url = `${authority}/${tenantId}/discovery/v2.0/keys`;
    this.fetch = fetch;
    this.now = now;
    this.keys = new Map();
    this.readAt = null;
    this.triedAt = null;
    this.reading = null;
  }

  // The key with this id, or null when the tenant has no such key.
  async key(keyId) {
    const fresh = this.readAt !== null && this.now() - this.readAt < KEY_LIFETIME_MS;
    if (fresh && this.keys.has(keyId)) return this.keys.get(keyId);

    // A read already under way is waited for, whenever it started: it is about to answer.
    const mayRead = this.triedAt === null || this.now() - this.triedAt >= KEY_READ_GAP_MS;
    if (this.reading !== null || mayRead) await this.read();
    else if (!fresh) throw unavailable();
    return this.keys.get(keyId) ?? null;
  }

  // One read at a time: every request that needs the keys waits for the same one.
  read() {
    if (this.reading === null) {
      this.triedAt = this.now();
      this.reading = this.load().finally(() => {
        this.reading = null;
      });
    }
    return this.reading;
  }

  async load() {
    let document;
    try {
      const options = { headers: { Accept: 'application/json' } };
      if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
        options.signal = AbortSignal.timeout(KEY_READ_TIMEOUT_MS);
      }
      const response = await this.fetch(this.url, options);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      document = await response.json();
    } catch {
      throw unavailable();
    }

    const keys = new Map();
    for (const entry of Array.isArray(document?.keys) ? document.keys : []) {
      if (entry?.kty !== 'RSA' || typeof entry.kid !== 'string') continue;
      if (entry.use !== undefined && entry.use !== 'sig') continue;
      try {
        const key = crypto.createPublicKey({ key: { kty: 'RSA', n: entry.n, e: entry.e }, format: 'jwk' });
        if (key.asymmetricKeyDetails.modulusLength >= MIN_MODULUS_BITS) keys.set(entry.kid, key);
      } catch {
        // An entry that is not a usable key is left out; the others still count.
      }
    }
    if (keys.size === 0) throw unavailable();
    this.keys = keys;
    this.readAt = this.now();
  }
}

function segment(text) {
  // Buffer's decoder skips characters outside the alphabet, so the alphabet is checked first: a
  // token is exactly what was signed, or it is not a token.
  if (!/^[A-Za-z0-9_-]+$/.test(text)) throw invalid('The token is not a JSON Web Token.');
  return Buffer.from(text, 'base64url');
}

function object(buffer) {
  try {
    const value = JSON.parse(buffer.toString('utf8'));
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch {
    // Not JSON: refused below.
  }
  throw invalid('The token is not a JSON Web Token.');
}

// Checks a token and gives back who it is for. Throws a Refusal for anything it will not accept.
//
//   tenantId          The tenant that must have issued the token.
//   audiences         The audiences accepted, lower case.
//   allowedObjectIds  The identities answered, lower case.
//   keyStore          The tenant's signing keys.
async function verifyToken(token, { tenantId, audiences, allowedObjectIds, keyStore, now = Date.now }) {
  if (typeof token !== 'string' || token.length === 0 || token.length > MAX_TOKEN_LENGTH) {
    throw invalid('The token is not a JSON Web Token.');
  }
  const parts = token.split('.');
  if (parts.length !== 3) throw invalid('The token is not a JSON Web Token.');
  const header = object(segment(parts[0]));
  const claims = object(segment(parts[1]));
  const signature = segment(parts[2]);

  // Only RS256, by name. This is what refuses an unsigned token ("none") and a token "signed" with
  // the public key as if it were a shared secret (HS256).
  if (header.alg !== 'RS256') throw invalid('The token is not signed with RS256.');
  if (typeof header.kid !== 'string' || header.kid.length === 0 || header.kid.length > 256) {
    throw invalid('The token does not name the key it was signed with.');
  }

  const key = await keyStore.key(header.kid);
  if (key === null) throw invalid('The token is signed with a key this tenant does not have.');
  const signed = Buffer.from(`${parts[0]}.${parts[1]}`, 'ascii');
  if (!crypto.verify('RSA-SHA256', signed, key, signature)) throw invalid("The token's signature is wrong.");

  // From here the claims are known to be what Microsoft Entra ID wrote.
  const issuers = [`${AUTHORITY}/${tenantId}/v2.0`, `https://sts.windows.net/${tenantId}/`];
  if (typeof claims.iss !== 'string' || !issuers.includes(claims.iss.toLowerCase())) {
    throw invalid('The token was not issued by this tenant.');
  }
  if (typeof claims.tid !== 'string' || claims.tid.toLowerCase() !== tenantId) {
    throw invalid('The token was not issued by this tenant.');
  }
  if (typeof claims.aud !== 'string' || !audiences.includes(claims.aud.toLowerCase())) {
    throw invalid('The token was issued for a different audience.');
  }

  const seconds = Math.floor(now() / 1000);
  if (!Number.isFinite(claims.exp) || seconds >= claims.exp + CLOCK_SKEW_SECONDS) throw invalid('The token has expired.');
  if (claims.nbf !== undefined && (!Number.isFinite(claims.nbf) || seconds + CLOCK_SKEW_SECONDS < claims.nbf)) {
    throw invalid('The token is not valid yet.');
  }

  const objectId = typeof claims.oid === 'string' ? claims.oid.toLowerCase() : '';
  if (!allowedObjectIds.includes(objectId)) {
    throw new Refusal(403, 'CallerNotAllowed', 'The token is good, but it is for an identity this app has not been told to answer.');
  }
  return { objectId, tenantId };
}

module.exports = { KeyStore, verifyToken, KEY_LIFETIME_MS, KEY_READ_GAP_MS };
