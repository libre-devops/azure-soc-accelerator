// The entry point is the one file that needs @forge/api. These prove the file loads against the
// package as it is published, which is what would break if a new version of the package changed
// shape.

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import api, { fetch, route } from '@forge/api';

import { trigger } from '../src/index';

describe('the entry point', () => {
  it('answers a request that is not a POST before it calls anything', async () => {
    const warn = console.warn;
    console.warn = () => {};
    try {
      const response = await trigger({ method: 'GET', headers: {}, body: '' });
      assert.equal(response.statusCode, 405);
      assert.deepEqual(JSON.parse(response.body).error.code, 'MethodNotAllowed');
    } finally {
      console.warn = warn;
    }
  });

  it('gets what it needs from the package: the app client, the route tag and a fetch', () => {
    assert.equal(typeof api.asApp, 'function');
    assert.equal(typeof route, 'function');
    assert.equal(typeof fetch, 'function');
    assert.throws(() => route`/rest/api/3/issue/${'SOC-7/../x'}/comment`, 'a path cannot be changed by what is put into it');
  });
});
