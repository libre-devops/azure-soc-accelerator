// The web trigger's function, as the manifest names it (index.trigger). Everything that decides
// anything is in the other files, which need neither Forge nor Jira and so run in the tests. This
// file only joins them to the Forge runtime.

import api, { fetch as outbound, route } from '@forge/api';
import { KeyStore } from './auth';
import { forgeClient } from './client';
import { handle } from './handler';
import type { TriggerRequest, TriggerResponse } from './handler';

// The tenant's signing keys are public and the same for every caller, so they are kept from one
// invocation to the next. Nothing about a caller, a site or a ticket is.
const keyStores = new Map<string, KeyStore>();

function keyStore(tenantId: string): KeyStore {
  let store = keyStores.get(tenantId);
  if (store === undefined) {
    // `outbound` is Forge's own fetch, which honours the manifest's list of hosts the app may reach.
    store = new KeyStore({ tenantId, fetch: outbound });
    keyStores.set(tenantId, store);
  }
  return store;
}

export const trigger = (request: TriggerRequest): Promise<TriggerResponse> =>
  handle(request, { environment: process.env, jira: forgeClient(api, route), keyStore });
