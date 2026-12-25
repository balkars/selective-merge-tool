require('dotenv').config();
const express = require('express');
const crypto  = require('crypto');
const fs      = require('fs');
const os      = require('os');
const path    = require('path');
const { run, findPython } = require('./checks/python');
const repo = require('./repo');

// Only reachable from this computer by default: there is no login, and the server reads and
// pushes with your Git sign-in. Set HOST=0.0.0.0 to share it on a network you trust.
const PORT = process.env.PORT || 3000;
const HOST = process.env.HOST || '127.0.0.1';

const app = express();
// A page on the internet can point its own name at this computer. Answer only to our own names.
app.use((req, res, next) => {
  if (HOST !== '127.0.0.1' || ['localhost', '127.0.0.1', '[::1]'].includes((req.headers.host || '').replace(/:\d+$/, ''))) return next();
  res.status(403).json({ error: 'Open this tool at http://localhost' });
});
app.use(express.json({ limit: '10mb' }));
app.use((req, res, next) => {
  // Don't let the browser cache JS / JSX / CSS / HTML — we iterate a lot.
  if (/\.(jsx?|css|html)$/.test(req.path) || req.path === '/') res.setHeader('Cache-Control', 'no-store');
  next();
});
app.use(express.static(__dirname, { dotfiles: 'ignore' })); // without this, files inside .git and .cache are served

// ─── Settings ─────────────────────────────────────────────────
// Two lines in .env: where the source and the target repository are. No tokens.
const ENV_FILE = path.join(__dirname, '.env');

/** Settings from before the tool used Git directly: Azure DevOps organization, project and repository. */
function olderSetting(side) {
  const get = name => process.env[`${side}_${name}`] || process.env[`AZURE_${name}`] || '';
  const org = get('ORG_URL').replace(/^https?:\/\/dev\.azure\.com\//, '').replace(/\/.*$/, '').trim();
  return org && get('PROJECT') && get('REPO')
    ? `https://dev.azure.com/${org}/${encodeURIComponent(get('PROJECT'))}/_git/${encodeURIComponent(get('REPO'))}` : '';
}

const settings = () => ({
  source: process.env.SOURCE_REPOSITORY || olderSetting('SOURCE'),
  target: process.env.TARGET_REPOSITORY || olderSetting('TARGET'),
});

function saveSettings({ source, target }) {
  const values = { SOURCE_REPOSITORY: source, TARGET_REPOSITORY: target };
  let lines = [];
  try { lines = fs.readFileSync(ENV_FILE, 'utf8').split(/\r?\n/); } catch { /* there is none yet */ }
  lines = lines.filter(l => !/^\s*(SOURCE|TARGET)_REPOSITORY\s*=/.test(l));
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  for (const [name, value] of Object.entries(values)) {
    const quote = ["'", '"', '`'].find(q => !value.includes(q) && !(q === '"' && value.includes('\\')));
    if (!quote || /[\r\n]/.test(value)) throw new Error('This path or address can\'t be saved');
    lines.push(`${name}=${quote}${value}${quote}`);
    process.env[name] = value;
  }
  fs.writeFileSync(ENV_FILE, lines.join('\n') + '\n');
}

const side = name => repo.open(settings()[name === 'target' ? 'target' : 'source']);

/** What the screens show about a repository. */
const about = r => ({
  at: r.at, name: r.name, folder: r.copy ? null : r.dir, url: repo.withoutSecrets(r.url),
  host: r.host ? { title: r.host.title, web: r.host.web || null, request: r.host.request } : null,
});

// ─── Helpers ──────────────────────────────────────────────────
function relativeTime(date) {
  const minutes = Math.floor((Date.now() - new Date(date).getTime()) / 60000);
  if (Number.isNaN(minutes)) return '?';
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
  if (hours < 24) return `${hours}h ago`;
  if (days < 7) return `${days}d ago`;
  return days < 28 ? `${Math.floor(days / 7)}w ago` : `${Math.max(1, Math.floor(days / 30))}mo ago`;
}

const PROTECTED = new Set(['deploy', 'infra', 'env', '.github']);
const isProtected = file => PROTECTED.has(file.split('/')[0]);

/** The folder tree of a branch, folders first, with the number of files in each. */
function buildTree(names, title) {
  const root = { name: title, type: 'folder', children: [] };
  const folders = new Map([['', root]]);
  const folder = where => {
    if (!folders.has(where)) {
      const at = where.lastIndexOf('/'), name = where.slice(at + 1);
      const node = { name, type: 'folder', protected: at < 0 && PROTECTED.has(name), expanded: at < 0 || !where.slice(0, at).includes('/'), count: 0, children: [] };
      folder(at < 0 ? '' : where.slice(0, at)).children.push(node);
      folders.set(where, node);
    }
    return folders.get(where);
  };
  for (const name of names) {
    const parts = name.split('/');
    folder(parts.slice(0, -1).join('/')).children.push({ name: parts[parts.length - 1], type: 'file', protected: false });
    for (let i = 1; i < parts.length; i++) folders.get(parts.slice(0, i).join('/')).count++;
  }
  for (const node of folders.values()) {
    node.children.sort((a, b) => (a.type === 'file') - (b.type === 'file') || a.name.localeCompare(b.name));
  }
  return root;
}

/** Answer with JSON, or with the reason why it didn't work. */
const answer = (work, status = 500) => async (req, res) => {
  const left = new AbortController(); // the page doesn't need the answer any more
  res.on('close', () => { if (!res.writableEnded) left.abort(); });
  try {
    res.json(await work(req, left.signal));
  } catch (err) {
    if (left.signal.aborted) return;
    const message = repo.withoutSecrets(err.message || 'Something went wrong');
    console.error(`${req.method} ${req.path}: ${message}`);
    res.status(status).json({ error: message, inside: err.inside });
  }
};

// ─── Choosing a repository ────────────────────────────────────

// Repositories to choose from without typing: the ones next to this tool.
app.get('/api/repos', answer(async () => ({
  folder: path.dirname(__dirname),
  repos: repo.reposIn(path.dirname(__dirname)).filter(f => f !== __dirname).map(f => ({ at: f, name: path.basename(f) })),
})));

// Open one, to see whether it works. The first time, an address is downloaded.
app.post('/api/repo', answer(async req => {
  const r = await repo.open(req.body.at);
  let note = null;
  await repo.refresh(r).catch(e => { note = e.message; });
  const found = await repo.branches(r);
  if (!found.length) throw new Error('This repository has no branches yet');
  return { ...about(r), branches: found.length, note };
}, 400));

app.get('/api/settings', answer(async () => {
  const at = settings(), out = {};
  for (const name of ['source', 'target']) {
    out[name] = at[name] ? await repo.open(at[name]).then(about, e => ({ at: at[name], error: repo.withoutSecrets(e.message) })) : null;
  }
  return { ...out, ready: !!(out.source && out.target && !out.source.error && !out.target.error) };
}));

app.post('/api/settings', answer(async req => {
  const [source, target] = [await repo.open(req.body.source), await repo.open(req.body.target || req.body.source)];
  saveSettings({ source: source.at, target: target.dir === source.dir ? source.at : target.at });
  return { ok: true };
}, 400));

// ─── Branches, folders and changes ────────────────────────────

app.get('/api/branches', answer(async req => {
  const r = await side(req.query.side);
  let note = null; // without a connection, show what this computer has
  await repo.refresh(r).catch(e => { note = e.message; });
  const found = await repo.branches(r);
  const usable = req.query.side === 'target' && r.remote ? found.filter(b => !b.local) : found; // the pull request goes to the host
  return {
    note,
    branches: usable.map(b => ({
      name: b.name, commit: b.commit, commitId: b.commitId, author: b.author,
      when: relativeTime(b.date), stale: Date.now() - new Date(b.date).getTime() > 30 * 86400000,
    })),
  };
}));

app.get('/api/branch-commits', answer(async req => {
  const r = await side(req.query.side);
  const top = Math.min(parseInt(req.query.top) || 8, 50);
  return { commits: await repo.log(r, await repo.commitOf(r, req.query.branch), { top }) };
}));

app.get('/api/tree', answer(async req => {
  const r = await side(req.query.side);
  return { tree: buildTree((await repo.files(r, await repo.commitOf(r, req.query.branch))).keys(), r.name.split('/').pop()) };
}));

// Every file that is not the same on both branches. The commits come along, so that the next
// steps look at exactly what is shown here, even when someone pushes in the meantime.
app.get('/api/diff', answer(async req => {
  const [s, t] = [await side('source'), await side('target')];
  const [from, into] = [await repo.commitOf(s, req.query.source), await repo.commitOf(t, req.query.target)];
  const folders = (req.query.folders || '').split(',').map(f => f.trim()).filter(Boolean);
  const crossRepo = s.dir !== t.dir;
  if (crossRepo && !folders.length) throw new Error('Select at least one folder before comparing two repositories.');
  const wanted = f => !folders.length || folders.some(d => f === d || f.startsWith(d + '/'));

  const [theirs, ours] = [await repo.files(s, from), await repo.files(t, into)];
  const files = [];
  for (const [file, a] of theirs) {
    const b = ours.get(file);
    if (wanted(file) && (!b || a.id !== b.id || a.mode !== b.mode)) files.push({ path: file, change: b ? 'mod' : 'add' });
  }
  for (const file of ours.keys()) if (wanted(file) && !theirs.has(file)) files.push({ path: file, change: 'del' });
  files.sort((a, b) => (a.path < b.path ? -1 : 1));

  // How many lines, when it doesn't take long to find out.
  let counts = new Map();
  if (files.length <= 3000) {
    await repo.bring(s, from, files.filter(f => theirs.get(f.path)?.type === 'blob').map(f => theirs.get(f.path).id));
    await repo.bring(t, into, files.filter(f => ours.get(f.path)?.type === 'blob').map(f => ours.get(f.path).id));
    counts = await repo.lineCounts((await repo.together(s, t)).dir, into, from, folders).catch(() => counts);
  }
  return {
    from, into, crossRepo,
    files: files.map((f, i) => ({ id: `f${i + 1}`, ...f, add: counts.get(f.path)?.[0] || 0, del: counts.get(f.path)?.[1] || 0, selected: true })),
  };
}));

app.get('/api/file-diff', answer(async req => {
  const { path: file, change, source, target } = req.query;
  const [s, t] = [await side('source'), await side('target')];
  const [from, into] = [await repo.commitOf(s, source), await repo.commitOf(t, target)];
  const { lines, note } = await repo.lineDiff((await repo.together(s, t)).dir, into, from, file);
  const last = change === 'del' ? await repo.log(t, into, { file }) : await repo.log(s, from, { file });
  return {
    diffLines: lines, note, commit: last[0] || null,
    add: lines.filter(l => l.type === 'add').length, del: lines.filter(l => l.type === 'del').length,
  };
}));

// ─── The checks ───────────────────────────────────────────────
// Only advice: when one can't be worked out, the screen says so and the branch can still be pushed.

const READS_CODE = /\.(pyi?|[cm]?[jt]s|[jt]sx|vue|svelte)$/i;
const READS_CONFIG = /(^|\/)((ts|js)config[^/]*\.json|package\.json|[^/]*Dockerfile[^/]*|\.env\.(example|sample|template|dist))$|\.(ya?ml|toml|ini|cfg|tf)$/i;
const NEVER_READS = /(^|\/)(node_modules|bower_components|dist|vendor|locales?|\.yarn)\/|\.min\.[cm]?js$|-lock\.ya?ml$/i;
const readsFile = f => (READS_CODE.test(f) || READS_CONFIG.test(f)) && !NEVER_READS.test(f);

/** Start one of the scripts in checks/ with JSON, and read its JSON answer. */
async function python(script, ask, seconds, signal) {
  const [command, ...args] = await findPython();
  return JSON.parse(await run(command, [...args, '-I', path.join(__dirname, 'checks', script)], { input: JSON.stringify(ask), seconds, signal, env: { GIT_TERMINAL_PROMPT: '0' } }));
}

/** The two commits, in one folder that Git can read. `needs` says which files must be there. */
async function release({ source, target, files = [] }, needs) {
  const [s, t] = [await side('source'), await side('target')];
  const [from, into] = [await repo.commitOf(s, source), await repo.commitOf(t, target)];
  for (const [r, commit] of needs ? [[s, from], [t, into]] : []) { // a copy of an address may not have all of them yet
    await repo.bring(r, commit, [...await repo.files(r, commit)].filter(([f, x]) => x.type === 'blob' && needs(f)).map(([, x]) => x.id));
  }
  const { dir, online } = await repo.together(s, t);
  return { s, t, online, ask: { repo: dir, into, from, files } };
}

// What else has to be in this release for its code to work?
app.post('/api/forgotten-files', answer(async req => {
  const { ask } = await release(req.body, readsFile);
  const result = await python('ask.py', { ...ask, check: 'forgotten' }, 120);
  return { ...result, files: result.files.map(f => ({ ...f, protected: isProtected(f.path) })) };
}));

// Which changes do these files carry, and what would they undo?
app.post('/api/what-ships', answer(async req => {
  const { ask, online } = await release(req.body);
  const result = await python('ask.py', { ...ask, check: 'ships', online }, 180);
  return { ...result, changes: result.changes.map(c => ({ ...c, missing: c.missing.map(f => ({ ...f, protected: isProtected(f.path) })) })) };
}));

// ─── Topdown ──────────────────────────────────────────────────
// What the release changes in the system, and a map of it. topdown/ is a copy of https://github.com/balkars/skills, with a few changes that only this tool needs.

const MAPS = path.join(__dirname, '.cache', 'maps');
fs.rmSync(MAPS, { recursive: true, force: true }); // they hold source code, so none is kept longer than needed
const maps = new Map(); // key → what to draw, once someone opens it

const HEAVY = /\.(png|jpe?g|gif|webp|ico|psd|woff2?|ttf|otf|eot|mp[34]|mov|webm|wav|pdf|zip|gz|7z|rar|jar|dll|exe|so|dylib|bin|wasm|onnx|pt|parquet)$/i;

/** Topdown reads a folder, so the release is written into a temporary one. It is removed however this ends. */
async function topdown(ask, seconds, signal) {
  const hold = fs.mkdtempSync(path.join(os.tmpdir(), 'release-'));
  try {
    return await python('system.py', { ...ask, hold }, seconds, signal);
  } finally {
    await fs.promises.rm(hold, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }).catch(() => {});
  }
}

app.post('/api/system', answer(async (req, signal) => {
  const { s, t, ask } = await release(req.body, f => !HEAVY.test(f));
  const folders = [...new Set([t, s].filter(r => !r.copy).map(r => r.dir))];
  const plan = folders.map(f => path.join(f, '.topdown', 'plan.json')).find(f => fs.existsSync(f)) || null;
  const all = { ...ask, folders, plan, name: t.name.split('/').pop(), base: req.body.targetName };
  const result = await topdown(all, 300, signal);
  const key = crypto.createHash('sha256').update(JSON.stringify(all)).digest('hex').slice(0, 24);
  if (maps.size > 30) maps.delete(maps.keys().next().value);
  const lit = result.changes.filter(c => c.what === 'new' && ['connection', 'call'].includes(c.kind)).map(c => c.name);
  maps.set(key, { ask: { ...all, lit } });
  return { ...result, map: result.read ? `/map/${key}#changed` : null };
}));

const DRAWING = `<!DOCTYPE html><meta charset="utf-8"><title>Drawing the map</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#000;color:#969daa;font:15px system-ui">Drawing the map. A large project can take a minute or two.
<script>location.reload()</script>`; // the next request waits a few seconds again

app.get('/map/:key', async (req, res) => {
  const map = maps.get(req.params.key);
  if (!map) return res.status(404).send('This map is no longer here. Open it again from the merge tool.');
  const page = path.join(MAPS, `${req.params.key}.html`);
  fs.mkdirSync(MAPS, { recursive: true });
  map.drawn = map.drawn || topdown({ ...map.ask, page }, 600);
  res.setHeader('Cache-Control', 'no-store');
  try {
    const ready = await Promise.race([map.drawn.then(() => true), new Promise(done => setTimeout(done, 3000, false))]);
    if (!ready) return res.send(DRAWING);
    res.type('html').send(await fs.promises.readFile(page));
  } catch (err) {
    map.drawn = null;
    console.error(`GET /map: ${err.message}`);
    res.status(500).type('text').send(`Couldn't draw the map: ${err.message}`);
  }
});

// ─── Push the branch ──────────────────────────────────────────

app.post('/api/publish', answer(async req => {
  const { source, target, targetName, workingBranch, files = [], title = '', description = '', backup = true } = req.body;
  const [s, t] = [await side('source'), await side('target')];
  const [from, into] = [await repo.commitOf(s, source), await repo.commitOf(t, target)];
  const done = await repo.publish({
    source: s, target: t, from, into, targetName, backup,
    picked: files, branch: workingBranch,
    // Git hosts fill in a new pull request from the message of its commit.
    message: `${title.replace(/\s+/g, ' ').trim() || `[Selective Merge] ${files.length} files`}\n\n${description.trim()}\n`,
  });
  return { ...done, pushed: !!t.remote, host: about(t).host };
}));

// ─── Start ────────────────────────────────────────────────────
function start(port) {
  const server = app.listen(port, HOST, () => {
    const { source, target } = settings(), url = `http://localhost:${port}`;
    console.log(`\n  Selective Merge Tool  ${url}`);
    if (!source || !target) console.log('  First run: open the page and choose a repository.\n');
    else console.log(`  Source: ${repo.withoutSecrets(source)}\n  Target: ${repo.withoutSecrets(target)}\n`);
    if (process.argv.includes('--open')) {
      const [command, ...args] = { win32: ['cmd', '/c', 'start', ''], darwin: ['open'] }[process.platform] || ['xdg-open'];
      run(command, [...args, url]).catch(() => {}); // the address is on the screen too
    }
  });
  server.on('error', e => {
    if (e.code === 'EADDRINUSE' && !process.env.PORT && port < 3010) return start(port + 1);
    console.error(e.code === 'EADDRINUSE' ? `Port ${port} is already in use. Set PORT to another number.` : e.message);
    process.exit(1);
  });
}
start(Number(PORT));
