'use strict';

// The web trigger's function, as the manifest names it (index.trigger). Everything that decides
// anything is in the other files, which need neither Forge nor Jira and so run in the tests. This
// file only joins them to the Forge runtime.

const forge = require('@forge/api');
const { KeyStore } = require('./auth');
const { forgeClient } = require('./client');
const { handle } = require('./handler');

const api = forge.default ?? forge;
// The outbound fetch that honours the manifest's list of hosts the app may reach.
const outbound = forge.fetch ?? globalThis.fetch;

// The tenant's signing keys are public and the same for every caller, so they are kept from one
// invocation to the next. Nothing about a caller, a site or a ticket is.
const keyStores = new Map();

function keyStore(tenantId) {
  if (!keyStores.has(tenantId)) keyStores.set(tenantId, new KeyStore({ tenantId, fetch: outbound }));
  return keyStores.get(tenantId);
}

exports.trigger = (request) => handle(request, { environment: process.env, jira: forgeClient(api, forge.route), keyStore });
