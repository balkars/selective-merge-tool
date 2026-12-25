// Starts other programs, and finds Python: for the server, and for `npm test` (node checks/python.js script.py ...)
const { spawn } = require('child_process');

// These would point Git at another repository than the one it is asked about.
const ELSEWHERE = ['GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_PREFIX',
  'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_SHALLOW_FILE'];
const HERE = Object.fromEntries(Object.entries(process.env).filter(([k]) => !ELSEWHERE.includes(k)));

/** What the program printed, as bytes. A failure carries everything it said in `said`. */
function run(command, args, { input = [], seconds = 60, env = {}, said, signal } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { windowsHide: true, signal, env: { ...HERE, ...env } });
    const out = [], err = [];
    const timer = setTimeout(() => { child.kill(); reject(new Error(`it took longer than ${seconds} seconds`)); }, seconds * 1000);
    child.on('error', e => { clearTimeout(timer); reject(e); });
    child.stdout.on('data', d => out.push(d));
    child.stderr.on('data', d => err.push(d));
    child.stdin.on('error', () => {}); // it stopped early; its exit code says why
    child.on('close', code => {
      clearTimeout(timer);
      const words = Buffer.concat(err).toString('utf8').trim();
      if (said) said(words);
      if (code === 0) return resolve(Buffer.concat(out));
      reject(Object.assign(new Error(words.split('\n').pop() || `it stopped with code ${code}`), { exit: code, said: words }));
    });
    for (const part of [].concat(input)) child.stdin.write(part);
    child.stdin.end();
  });
}

// The first Python that is new enough. Windows has a `python` that only opens the Store, so ask each one.
let python = null;
async function findPython() {
  if (python) return python;
  for (const candidate of [['python3'], ['python'], ['py', '-3']]) {
    const [command, ...args] = candidate;
    const answer = await run(command, [...args, '-I', '-c', 'import sys; print(sys.version_info >= (3, 9))'], { seconds: 10 }).catch(() => '');
    if (answer.toString().trim() === 'True') return (python = candidate);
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
