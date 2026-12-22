#!/usr/bin/env node
// Bundles the Jira app the way `forge deploy` does, then calls the bundled function once. Nothing
// is uploaded and no sign-in is needed, so it shows on your own machine what a deploy would refuse:
// a type error, an import the bundler cannot resolve, or a manifest that names a function the
// bundle does not export.
//
// `forge deploy` compiles the app with the Forge CLI's own bundler: its webpack configuration, its
// TypeScript loader and its copy of TypeScript, none of which an app can change. This script takes
// that configuration from the installed CLI's own files, so it compiles with exactly what a deploy
// on this machine would. Those files are not a public interface. The script was written against
// Forge CLI 16.2.0 and says so when a newer CLI has moved them.
//
// Usage, from the app's folder, after `npm ci`:
//
//   node ../../scripts/forge_bundle.mjs [--keep]
//
//   --keep     Leave the bundle where it was written, and say where.
//   FORGE_CLI  The folder of the @forge/cli package, when `forge` is not on the PATH.

import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const WRITTEN_AGAINST = '16.2.0';

function fail(message) {
  console.error(`forge-bundle: ${message}`);
  process.exit(1);
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

// The folder of the installed @forge/cli package: FORGE_CLI, or found from `forge` on the PATH.
function cliFolder() {
  if (process.env.FORGE_CLI) return path.resolve(process.env.FORGE_CLI);
  const names = process.platform === 'win32' ? ['forge.cmd', 'forge.exe', 'forge'] : ['forge'];
  for (const folder of (process.env.PATH ?? '').split(path.delimiter).filter(Boolean)) {
    for (const name of names) {
      const candidate = path.join(folder, name);
      if (!fs.existsSync(candidate)) continue;
      // `forge` is a link into the package, so the package is the nearest folder above what it
      // links to whose package.json names @forge/cli.
      let at = path.dirname(fs.realpathSync(candidate));
      while (at !== path.dirname(at)) {
        const manifest = path.join(at, 'package.json');
        if (fs.existsSync(manifest) && readJson(manifest).name === '@forge/cli') return at;
        at = path.dirname(at);
      }
    }
  }
  return fail('the Forge CLI was not found. Install it (npm install --global @forge/cli), or set FORGE_CLI to the folder of its package.');
}

// The module and the export the manifest's function names, as in `handler: index.trigger`.
function handler(appFolder) {
  const manifest = path.join(appFolder, 'manifest.yml');
  if (!fs.existsSync(manifest)) fail(`there is no manifest.yml in ${appFolder}. Run this from the app's folder.`);
  const found = /^\s+handler:\s*([\w-]+)\.([\w$]+)\s*$/m.exec(fs.readFileSync(manifest, 'utf8'));
  if (found === null) fail('manifest.yml names no function handler of the form <file>.<export>.');
  return { module: found[1], name: found[2] };
}

const keep = process.argv.includes('--keep');
const appFolder = process.cwd();
const { module: entry, name: exported } = handler(appFolder);
if (!fs.existsSync(path.join(appFolder, 'node_modules'))) fail('the app has no node_modules. Run npm ci first.');

const cli = cliFolder();
const cliVersion = readJson(path.join(cli, 'package.json')).version;
const moved = `Forge CLI ${cliVersion} does not have the bundler files this script reads (it was written against ${WRITTEN_AGAINST})`;

let common;
let webpack;
let compiler = 'unknown';
try {
  const fromCli = createRequire(path.join(cli, 'package.json'));
  const bundler = path.dirname(fromCli.resolve('@forge/bundler/package.json'));
  const fromBundler = createRequire(path.join(bundler, 'package.json'));
  common = await import(pathToFileURL(path.join(bundler, 'out', 'config', 'common.js')).href);
  webpack = fromBundler('webpack');
  compiler = readJson(fromBundler.resolve('typescript/package.json')).version;
} catch (error) {
  fail(`${moved}: ${error.message}`);
}
if (typeof common.getCommonWebpackConfig !== 'function') fail(`${moved}: getCommonWebpackConfig is gone.`);

const output = fs.mkdtempSync(path.join(os.tmpdir(), 'forge-bundle-'));
// The CLI makes a temporary folder of its own as it builds the configuration. Nothing is written
// to it here, so it is removed at the end, while it is still empty.
let unused = null;
let failed = false;
try {
  // The configuration the CLI builds for every bundle, then what its bundler for the Node.js
  // runtime adds to it (NodeBundler.getConfigs in @forge/bundler's out/runtime.js).
  const config = common.getCommonWebpackConfig({ entryPoints: [{ name: entry, path: path.resolve(appFolder, 'src', entry) }], appDirectory: appFolder });
  config.target = 'node18';
  config.output.filename = '[name].cjs';
  config.name = 'node-runtime';
  config.module.rules.push({ test: /\.m?js$/, resolve: { fullySpecified: false } });
  // The one difference from a deploy: the bundle is written to a folder of this script's own.
  unused = config.output.path;
  config.output.path = output;

  const stats = await new Promise((resolve, reject) => {
    webpack(config).run((error, result) => (error ? reject(error) : resolve(result)));
  });
  const info = stats.toJson({ modules: true });
  for (const warning of info.warnings ?? []) console.error(`warning: ${warning.message}`);
  for (const error of info.errors ?? []) console.error(`error: ${error.message}`);
  if (stats.hasErrors()) {
    failed = true;
    console.error(`forge-bundle: Forge CLI ${cliVersion} (TypeScript ${compiler}) would not bundle the app, so forge deploy would fail the same way.`);
  } else {
    const own = (info.modules ?? []).map((module) => module.name).filter((name) => typeof name === 'string' && name.startsWith('./src/'));
    const bundle = path.join(output, `${entry}.cjs`);
    // The bundled function, called as Forge would call it, with a request that is refused before
    // anything outside the app is needed.
    const warn = console.warn;
    console.warn = () => {};
    let status;
    try {
      const loaded = createRequire(import.meta.url)(bundle);
      if (typeof loaded[exported] !== 'function') {
        throw new Error(`the bundle exports no function named ${exported}, which manifest.yml names as the handler`);
      }
      status = (await loaded[exported]({ method: 'GET', headers: {}, body: '' })).statusCode;
    } finally {
      console.warn = warn;
    }
    if (status !== 405) throw new Error(`the bundled function answered a GET with ${status}, not 405`);
    console.log(`forge-bundle: Forge CLI ${cliVersion} (TypeScript ${compiler}) bundled ${own.length} source files into ${path.basename(bundle)} (${fs.statSync(bundle).size} bytes), and ${entry}.${exported} answered a GET with 405.`);
  }
} catch (error) {
  failed = true;
  console.error(`forge-bundle: ${error.message}`);
} finally {
  if (keep) console.log(`forge-bundle: the bundle is in ${output}`);
  else fs.rmSync(output, { recursive: true, force: true });
  if (typeof unused === 'string' && unused !== output) {
    try {
      // Removes the folder only if it is empty.
      fs.rmdirSync(unused);
    } catch {
      // It is not there, or the CLI put something in it: either way it is left alone.
    }
  }
}
process.exit(failed ? 1 : 0);
