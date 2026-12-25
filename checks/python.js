// Starts other programs, and finds Python: for the server, and for `npm test` (node checks/python.js script.py ...)
const { spawn } = require('child_process');

function run(command, args, input, seconds, env = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { windowsHide: true, env: { ...process.env, ...env } });
    const out = [], err = [];
    const timer = setTimeout(() => { child.kill(); reject(new Error(`it took longer than ${seconds} seconds`)); }, seconds * 1000);
    child.on('error', e => { clearTimeout(timer); reject(e); });
    child.stdout.on('data', d => out.push(d));
    child.stderr.on('data', d => err.push(d));
    child.stdin.on('error', () => {}); // it stopped early; its exit code says why
    child.on('close', code => {
      clearTimeout(timer);
      if (code === 0) return resolve(Buffer.concat(out).toString('utf8'));
      const last = Buffer.concat(err).toString('utf8').trim().split('\n').pop();
      reject(new Error(last || `it stopped with code ${code}`));
    });
    for (const part of input) child.stdin.write(part);
    child.stdin.end();
  });
}

// The first Python that is new enough. Windows has a `python` that only opens the Store, so ask each one.
let python = null;
async function findPython() {
  if (python) return python;
  for (const candidate of [['python3'], ['python'], ['py', '-3']]) {
    const [command, ...args] = candidate;
    const answer = await run(command, [...args, '-I', '-c', 'import sys; print(sys.version_info >= (3, 9))'], [], 10).catch(() => '');
    if (answer.trim() === 'True') return (python = candidate);
  }
  throw new Error('it needs Python 3.9 or newer on this computer');
}

module.exports = { run, findPython };

if (require.main === module) {
  findPython().then(async ([command, ...args]) => {
    for (const script of process.argv.slice(2)) {
      const code = await new Promise(done => spawn(command, [...args, script], { stdio: 'inherit' }).on('close', done));
      if (code) process.exit(code);
    }
  }).catch(e => { console.error(`Can't run the tests: ${e.message}`); process.exit(1); });
}
