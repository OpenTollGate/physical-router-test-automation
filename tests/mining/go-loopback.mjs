import { spawn } from 'node:child_process';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

export const missingSourceReason = 'MINING_GO_SRC is not set (expected the Go checkout src directory containing go.mod)';
const moduleName = 'github.com/OpenTollGate/tollgate-module-basic-go';
const children = new Set();

function kill(child, signal = 'SIGKILL') {
  if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
  try {
    // Include go build's compiler children on POSIX, not just the go driver.
    if (process.platform !== 'win32') process.kill(-child.pid, signal);
    else child.kill(signal);
  } catch (error) {
    if (error.code !== 'ESRCH') throw error;
  }
}

process.once('exit', () => { for (const child of children) kill(child); });
// Node does not emit exit on an unhandled termination signal.
for (const [signal, code] of [['SIGINT', 130], ['SIGTERM', 143]]) {
  process.once(signal, () => process.exit(code));
}

function launch(command, args, options) {
  const child = spawn(command, args, { ...options, detached: process.platform !== 'win32', stdio: ['ignore', 'pipe', 'pipe'] });
  children.add(child);
  child.once('close', () => children.delete(child));
  return child;
}

async function build(directory, source, goVersion) {
  await writeFile(join(directory, 'go.mod'), `module mining-loopback-adapter\n\ngo ${goVersion}\n\nrequire ${moduleName} v0.0.0\nreplace ${moduleName} => ${JSON.stringify(source)}\n`);
  await writeFile(join(directory, 'main.go'), await readFile(new URL('./go-adapter/main.go', import.meta.url)));
  const binary = join(directory, process.platform === 'win32' ? 'adapter.exe' : 'adapter');
  const child = launch('go', ['build', '-mod=mod', '-o', binary, '.'], {
    cwd: directory, env: { ...process.env, GOWORK: 'off' },
  });
  await new Promise((resolveBuild, reject) => {
    let output = '';
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; kill(child); }, 120_000);
    const collect = chunk => { output = (output + chunk.toString()).slice(-32_768); };
    child.stdout.on('data', collect);
    child.stderr.on('data', collect);
    child.once('error', error => { clearTimeout(timer); reject(error); });
    child.once('close', (code, signal) => {
      clearTimeout(timer);
      if (code === 0 && !timedOut) resolveBuild();
      else reject(new Error(`Go mining adapter build failed (${timedOut ? '120s timeout' : code ?? signal}):\n${output}`));
    });
  });
  return binary;
}

/** No source means an explicitly optional target; configured-but-broken is fatal. */
export async function startGateway({ empty = false } = {}) {
  if (!process.env.MINING_GO_SRC) {
    console.warn(missingSourceReason);
    return null;
  }
  const source = resolve(process.env.MINING_GO_SRC);
  const mod = await readFile(join(source, 'go.mod'), 'utf8');
  if (!new RegExp(`^module\\s+${moduleName.replaceAll('.', '\\.')}\\s*$`, 'm').test(mod)) {
    throw new Error(`MINING_GO_SRC must contain module ${moduleName}: ${source}`);
  }
  const goVersion = mod.match(/^go\s+(\d+\.\d+(?:\.\d+)?)\s*$/m)?.[1];
  if (!goVersion) throw new Error(`No Go version directive in ${source}/go.mod`);
  const directory = await mkdtemp(join(tmpdir(), 'mining-go-loopback-'));
  let child;
  let stopped;
  const stop = () => {
    if (!stopped) stopped = (async () => {
      if (child && child.exitCode === null && child.signalCode === null) {
        await new Promise(resolveStop => {
          const timer = setTimeout(() => kill(child), 2_000);
          child.once('close', () => { clearTimeout(timer); resolveStop(); });
          kill(child, 'SIGTERM');
        });
      }
      await rm(directory, { recursive: true, force: true });
    })();
    return stopped;
  };
  try {
    const binary = await build(directory, source, goVersion);
    child = launch(binary, empty ? ['--empty'] : [], { cwd: directory });
    const url = await new Promise((resolveReady, reject) => {
      let stdout = '';
      let stderr = '';
      const timer = setTimeout(() => finish(new Error(`Go mining adapter startup timed out: ${stderr}`)), 10_000);
      const onError = error => finish(error);
      const onClose = (code, signal) => finish(new Error(`Go mining adapter exited before readiness (${code ?? signal}): ${stderr}`));
      const finish = (error, value) => {
        clearTimeout(timer);
        child.removeListener('error', onError);
        child.removeListener('close', onClose);
        child.stdout.removeListener('data', onData);
        if (error) reject(error); else resolveReady(value);
      };
      const onData = chunk => {
        stdout += chunk.toString();
        const newline = stdout.indexOf('\n');
        if (newline < 0) {
          if (stdout.length > 4096) finish(new Error('Oversized Go adapter readiness message'));
          return;
        }
        try {
          const { url } = JSON.parse(stdout.slice(0, newline));
          if (typeof url !== 'string' || !/^http:\/\/127\.0\.0\.1:[1-9]\d*$/.test(url)) throw new Error('Invalid loopback readiness URL');
          finish(null, url);
        } catch (error) { finish(error); }
      };
      child.stderr.on('data', chunk => { stderr = (stderr + chunk.toString()).slice(-8192); });
      child.stdout.on('data', onData);
      child.once('error', onError);
      child.once('close', onClose);
    });
    return { url, stop };
  } catch (error) {
    await stop();
    throw error;
  }
}
