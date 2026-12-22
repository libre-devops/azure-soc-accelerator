import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';

import * as entry from '../src/index';

// The rules below are ones `forge lint` enforces. The linter needs the Forge CLI, which these tests
// do not install, so a manifest it would reject is caught here first. `forge lint` is still the
// authority, and docs/jira.md runs it before every deploy.

// The app's folder. The tests run compiled, from a folder below it, so it is found by looking up
// for the manifest and not by counting folders.
function appFolder(): string {
  let folder = __dirname;
  while (!fs.existsSync(path.join(folder, 'manifest.yml'))) {
    const above = path.dirname(folder);
    assert.notEqual(above, folder, 'manifest.yml was not found above the tests');
    folder = above;
  }
  return folder;
}

const lines = fs
  .readFileSync(path.join(appFolder(), 'manifest.yml'), 'utf8')
  .split('\n')
  .filter((line) => line.trim() !== '' && !line.trim().startsWith('#'));

const indent = (line: string) => line.length - line.trimStart().length;

// The lines nested under the first line that reads `<name>:` at the given indent.
function block(name: string, depth: number): string[] {
  const start = lines.findIndex((line) => indent(line) === depth && line.trim() === `${name}:`);
  assert.notEqual(start, -1, `manifest.yml has no ${name}: at indent ${depth}`);
  const rest = lines.slice(start + 1);
  const end = rest.findIndex((line) => indent(line) <= depth);
  return end === -1 ? rest : rest.slice(0, end);
}

// The first value each line of a block gives for a pattern with one group.
function values(within: string[], pattern: RegExp): string[] {
  return within.flatMap((line) => {
    const found = pattern.exec(line);
    return found ? [found[1]] : [];
  });
}

// Every module in the manifest, as { type, key }.
function modules(): { type: string | null; key: string }[] {
  const found: { type: string | null; key: string }[] = [];
  let type: string | null = null;
  for (const line of block('modules', 0)) {
    if (indent(line) === 2) type = line.trim().replace(/:$/, '');
    const key = /^ {4}- key: (\S+)$/.exec(line);
    if (key) found.push({ type, key: key[1] });
  }
  return found;
}

describe('the manifest', () => {
  it('gives every module a key no other module has, whatever its type', () => {
    const keys = modules().map((module) => module.key);
    assert.ok(keys.length >= 3, `expected the web trigger, the function and the entity property, found ${keys.join(', ')}`);
    assert.deepEqual(keys.filter((key, at) => keys.indexOf(key) !== at), []);
  });

  it('points the web trigger at a function the manifest defines', () => {
    const functions = modules().filter((module) => module.type === 'function').map((module) => module.key);
    const wanted = values(block('modules', 0), /^ {6}function: (\S+)$/);
    assert.equal(wanted.length, 1);
    assert.ok(functions.includes(wanted[0]), `the web trigger calls ${wanted[0]}, and the functions are ${functions.join(', ')}`);
  });

  it('points the function at a source file and an export the app has', () => {
    const handlers = values(block('modules', 0), /^ {6}handler: (\S+)$/);
    assert.deepEqual(handlers, ['index.trigger']);
    const [file, name] = handlers[0].split('.');
    assert.ok(fs.existsSync(path.join(appFolder(), 'src', `${file}.ts`)), `src/${file}.ts does not exist`);
    assert.equal(typeof (entry as Record<string, unknown>)[name], 'function', `src/${file}.ts exports no function named ${name}`);
  });

  it('keeps the web trigger key the guide passes to forge webtrigger create', () => {
    assert.deepEqual(modules().filter((module) => module.type === 'webtrigger').map((module) => module.key), ['ticket']);
  });

  it('names each host the app may call as an address, the form Forge accepts', () => {
    const hosts = block('backend', 6).map((line) => line.trim());
    assert.deepEqual(hosts, ['- address: login.microsoftonline.com']);
  });
});
