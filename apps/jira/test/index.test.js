'use strict';

// The entry point is the one file that needs @forge/api, so these run only once the app's
// dependency is installed (npm ci). They prove the file loads against the package as it is
// published, which is what would break if a new version of the package changed shape.

const assert = require('node:assert/strict');
const { describe, it } = require('node:test');

let installed = true;
try {
  require.resolve('@forge/api');
} catch {
  installed = false;
}

describe('the entry point', { skip: installed ? false : '@forge/api is not installed: run npm ci' }, () => {
  it('answers a request that is not a POST before it calls anything', async () => {
    const { trigger } = require('../src/index.js');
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
    const forge = require('@forge/api');
    assert.equal(typeof (forge.default ?? forge).asApp, 'function');
    assert.equal(typeof forge.route, 'function');
    assert.equal(typeof (forge.fetch ?? globalThis.fetch), 'function');
    assert.throws(() => forge.route`/rest/api/3/issue/${'SOC-7/../x'}/comment`, 'a path cannot be changed by what is put into it');
  });
});
