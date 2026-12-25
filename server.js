// ============================================================
// Selective Merge Tool — Express backend
// Proxies Azure DevOps REST API, stores settings in .env
// ============================================================
const express = require('express');
const axios   = require('axios');
const fs      = require('fs');
const path    = require('path');
const crypto  = require('crypto');
const Diff    = require('diff');

const { run, findPython } = require('./checks/python');

require('dotenv').config();

const app = express();
app.use(express.json({ limit: '50mb' }));
// No-cache for dev: always serve fresh JSX/CSS
app.use((req, res, next) => {
  if (req.path.endsWith('.jsx') || req.path.endsWith('.js') || req.path.endsWith('.css')) {
    res.setHeader('Cache-Control', 'no-store');
  }
  next();
});
app.use(express.static(__dirname, { dotfiles: 'ignore' })); // without this, files inside .git and .cache are served

// ─── Env helpers ──────────────────────────────────────────────
function getSettings() {
  const legacy = {
    org:     process.env.AZURE_ORG_URL  || '',
    project: process.env.AZURE_PROJECT  || '',
    repo:    process.env.AZURE_REPO     || '',
    pat:     process.env.AZURE_PAT      || '',
  };
  return {
    source: {
      org:     process.env.SOURCE_ORG_URL  || legacy.org,
      project: process.env.SOURCE_PROJECT  || legacy.project,
      repo:    process.env.SOURCE_REPO     || legacy.repo,
      pat:     process.env.SOURCE_PAT      || legacy.pat,
    },
    target: {
      org:     process.env.TARGET_ORG_URL  || legacy.org,
      project: process.env.TARGET_PROJECT  || legacy.project,
      repo:    process.env.TARGET_REPO     || legacy.repo,
      pat:     process.env.TARGET_PAT      || legacy.pat,
    },
  };
}

function saveSettings({ source, target }) {
  const envPath = path.join(__dirname, '.env');
  let existing = {};
  try {
    fs.readFileSync(envPath, 'utf8').split('\n').forEach(line => {
      const m = line.match(/^([^=]+)=(.*)$/);
      if (m) existing[m[1].trim()] = m[2].trim();
    });
  } catch {}
  if (source) {
    Object.assign(existing, {
      SOURCE_ORG_URL: source.org, SOURCE_PROJECT: source.project,
      SOURCE_REPO: source.repo, SOURCE_PAT: source.pat,
    });
    process.env.SOURCE_ORG_URL = source.org; process.env.SOURCE_PROJECT = source.project;
    process.env.SOURCE_REPO = source.repo;   process.env.SOURCE_PAT = source.pat;
  }
  if (target) {
    Object.assign(existing, {
      TARGET_ORG_URL: target.org, TARGET_PROJECT: target.project,
      TARGET_REPO: target.repo, TARGET_PAT: target.pat,
    });
    process.env.TARGET_ORG_URL = target.org; process.env.TARGET_PROJECT = target.project;
    process.env.TARGET_REPO = target.repo;   process.env.TARGET_PAT = target.pat;
  }
  fs.writeFileSync(envPath, Object.entries(existing).map(([k,v]) => `${k}=${v}`).join('\n') + '\n');
}

function parseOrgName(org) {
  return (org || '')
    .replace(/^https?:\/\/dev\.azure\.com\//, '')
    .replace(/\/.*$/, '')
    .trim();
}

// ─── Azure API client factory ─────────────────────────────────
function makeClient(settings) {
  const { org, project, repo, pat } = settings;
  const orgName = parseOrgName(org);
  const auth = Buffer.from(`:${pat}`).toString('base64');
  const baseURL = `https://dev.azure.com/${orgName}/${encodeURIComponent(project)}/_apis/git/repositories/${encodeURIComponent(repo)}/`;
  const client = axios.create({
    baseURL,
    headers: { Authorization: `Basic ${auth}`, 'Content-Type': 'application/json', Accept: 'application/json' },
    params:  { 'api-version': '7.0' },
  });
  return { client, orgName, project, repo };
}

/** Org-scoped client for listing projects / repos (PAT discovery). */
function makeOrgClient(org, pat) {
  const orgName = parseOrgName(org);
  if (!orgName) throw Object.assign(new Error('Organization URL is required'), { status: 400 });
  if (!pat) throw Object.assign(new Error('PAT is required'), { status: 400 });
  const auth = Buffer.from(`:${pat}`).toString('base64');
  const client = axios.create({
    baseURL: `https://dev.azure.com/${orgName}/`,
    headers: { Authorization: `Basic ${auth}`, 'Content-Type': 'application/json', Accept: 'application/json' },
    params: { 'api-version': '7.0' },
    maxRedirects: 0,
  });
  return { client, orgName };
}

function mapAdoAuthError(err, fallback) {
  const status = err.response?.status || err.status;
  if (status === 302) return 'Organization not found — check your org URL';
  if (status === 401) return 'Unauthorized — check your PAT and its scopes';
  if (status === 403) return 'Forbidden — PAT may lack the required scopes';
  if (status === 404) return 'Not found — check organization / project name';
  return err.response?.data?.message || err.message || fallback;
}

// ─── Utilities ────────────────────────────────────────────────
function relativeTime(date) {
  if (!date) return '?';
  const d = date instanceof Date ? date : new Date(date);
  if (isNaN(d)) return '?';
  const diff = Date.now() - d.getTime();
  const mins  = Math.floor(diff / 60000);
  const hours = Math.floor(diff / 3600000);
  const days  = Math.floor(diff / 86400000);
  const weeks = Math.floor(days / 7);
  const months= Math.floor(days / 30);
  if (mins < 1)  return 'just now';
  if (mins < 60) return `${mins}m ago`;
  if (hours < 24) return `${hours}h ago`;
  if (days < 7)  return `${days}d ago`;
  if (weeks < 4) return `${weeks}w ago`;
  return `${months}mo ago`;
}

function getInitials(name) {
  return (name || 'U').split(/\s+/).map(p => p[0] || '').join('').toUpperCase().slice(0, 2);
}

// Date stamp matching the repo's existing backup convention, e.g. "11JUN2026".
function backupDateStamp(d = new Date()) {
  const months = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];
  const dd = String(d.getDate()).padStart(2, '0');
  return `${dd}${months[d.getMonth()]}${d.getFullYear()}`;
}

// Pick a backup ref name that doesn't collide with an existing one. Returns the
// branch name without the "refs/heads/" prefix, e.g. "backup/PRODUCTION_11JUN2026".
async function resolveBackupName(client, target) {
  const base = `backup/${target}_${backupDateStamp()}`;
  let existing = new Set();
  try {
    const r = await client.get('refs', { params: { filter: `heads/${base}` } });
    existing = new Set((r.data.value || []).map(x => x.name));
  } catch { /* treat as no collisions */ }
  if (!existing.has(`refs/heads/${base}`)) return base;
  for (let n = 2; ; n++) {
    const candidate = `${base}_${n}`;
    if (!existing.has(`refs/heads/${candidate}`)) return candidate;
  }
}

// Retry when Azure DevOps is busy (429, 5xx) or the connection drops.
async function withRetry(call, tries = 4) {
  for (let n = 1; ; n++) {
    try {
      return await call();
    } catch (e) {
      const status = e.response?.status;
      if (n >= tries || (status && status !== 429 && status < 500)) throw e;
      const wait = Number(e.response?.headers?.['retry-after']) || n;
      await new Promise(done => setTimeout(done, Math.min(wait, 30) * 1000));
    }
  }
}

// path -> git blob id, for every file on a branch.
async function fetchBlobIds(client, branch) {
  const r = await withRetry(() => client.get('items', {
    params: {
      scopePath: '/',
      recursionLevel: 'Full',
      'versionDescriptor.version': branch,
      'versionDescriptor.versionType': 'branch',
    },
  }));
  return new Map((r.data.value || []).filter(i => !i.isFolder).map(i => [i.path.replace(/^\//, ''), i.objectId]));
}

// One file, byte for byte, fetched by its git blob id. Reading it as text would damage
// images and drop the BOM of .NET files. The id is a hash of the content, so check it.
async function fetchBlob(client, blobId) {
  if (!blobId) throw new Error('not found on the branch');
  const r = await withRetry(() => client.get(`blobs/${blobId}`, {
    params: { '$format': 'octetstream' },
    headers: { Accept: 'application/octet-stream' },
    responseType: 'arraybuffer',
  }));
  const bytes = Buffer.from(r.data);
  const got = crypto.createHash('sha1').update(`blob ${bytes.length}\0`).update(bytes).digest('hex');
  if (got !== blobId) throw new Error('content did not match the branch');
  return bytes;
}

const PROTECTED = new Set(['deploy', 'infra', 'env', '.github']);

function buildTree(items, repoName) {
  const root = { name: repoName, type: 'folder', children: [] };
  const nodeMap = new Map([['', root]]);

  const sorted = (items || [])
    .filter(i => i.path && i.path !== '/')
    .sort((a, b) => a.path.length - b.path.length);

  for (const item of sorted) {
    const clean  = item.path.replace(/^\//, '');
    const parts  = clean.split('/');
    const name   = parts[parts.length - 1];
    const parentKey = parts.slice(0, -1).join('/');
    const parent = nodeMap.get(parentKey);
    if (!parent) continue;

    const node = {
      name,
      type: item.isFolder ? 'folder' : 'file',
      protected: PROTECTED.has(name) && parts.length === 1,
    };
    if (item.isFolder) {
      node.children = [];
      node.expanded  = parts.length <= 2;
      nodeMap.set(clean, node);
    }
    if (!parent.children) parent.children = [];
    parent.children.push(node);
  }

  // Count files in each folder
  function countFiles(node) {
    if (node.type === 'file') return 1;
    let total = 0;
    for (const c of (node.children || [])) total += countFiles(c);
    if (node !== root && total > 0) node.count = total;
    return total;
  }
  countFiles(root);
  return root;
}

// ─── Did I forget a file? ─────────────────────────────────────
// checks/forgotten.py reads the code. Everything below only gets it the files:
// from Azure DevOps into memory, never onto the disk.
const READS_CODE = /\.(pyi?|[cm]?[jt]s|[jt]sx|vue|svelte)$/i;
const READS_CONFIG = /(^|\/)((ts|js)config[^/]*\.json|package\.json|[^/]*Dockerfile[^/]*|\.env\.(example|sample|template|dist))$|\.(ya?ml|toml|ini|cfg|tf)$/i;
const NEVER_READS = /(^|\/)(node_modules|bower_components|dist|vendor|locales?|\.yarn)\/|\.min\.[cm]?js$|-lock\.ya?ml$/i;
const readsFile = p => (READS_CODE.test(p) || READS_CONFIG.test(p)) && !NEVER_READS.test(p);

// Many files at once, as zips. The number of files allowed in one call isn't documented,
// so when a batch is refused, try it in halves.
async function fetchZips(client, blobIds) {
  if (!blobIds.length) return [];
  if (blobIds.length > 400) {
    const zips = [];
    for (let i = 0; i < blobIds.length; i += 400) zips.push(...await fetchZips(client, blobIds.slice(i, i + 400)));
    return zips;
  }
  try {
    const r = await withRetry(() => client.post('blobs', blobIds, {
      headers: { Accept: 'application/zip' },
      responseType: 'arraybuffer',
    }));
    return [Buffer.from(r.data)];
  } catch (e) {
    const status = e.response?.status;
    if (!status || status === 401 || status === 403 || status === 429 || status >= 500) throw e;
    if (blobIds.length === 1) return []; // the checker reports it as a file it couldn't read
    const half = Math.ceil(blobIds.length / 2);
    return [...await fetchZips(client, blobIds.slice(0, half)), ...await fetchZips(client, blobIds.slice(half))];
  }
}

// Kept between checks, so checking again after adding a file only fetches what is new.
const fetched = { ids: new Set(), zips: [], bytes: 0 };

async function findForgottenFiles(source, target, picked) {
  const [command, ...args] = await findPython();
  const settings = getSettings();
  const sc = makeClient(settings.source).client;
  const tc = makeClient(settings.target).client;
  const [sourceIds, targetIds] = await Promise.all([fetchBlobIds(sc, source), fetchBlobIds(tc, target)]);
  const wantedFrom = ids => new Set([...ids].filter(([p]) => readsFile(p)).map(([, id]) => id));
  const fromSource = wantedFrom(sourceIds);
  const fromTarget = wantedFrom(targetIds);

  if (fetched.bytes > 300e6) Object.assign(fetched, { ids: new Set(), zips: [], bytes: 0 });
  const missing = ids => [...ids].filter(id => !fetched.ids.has(id));
  for (const [client, ids] of [[sc, missing(fromSource)], [tc, missing([...fromTarget].filter(id => !fromSource.has(id)))]]) {
    for (const zip of await fetchZips(client, ids)) {
      fetched.zips.push(zip);
      fetched.bytes += zip.length;
    }
    ids.forEach(id => fetched.ids.add(id));
  }

  const head = {
    source: Object.fromEntries(sourceIds), target: Object.fromEntries(targetIds), picked,
    wanted: [...new Set([...fromSource, ...fromTarget])], zips: fetched.zips.map(z => z.length),
  };
  const script = path.join(__dirname, 'checks', 'forgotten.py');
  const result = JSON.parse(await run(command, [...args, '-I', script], [JSON.stringify(head) + '\n', ...fetched.zips], 120));
  result.unread.forEach(id => fetched.ids.delete(id)); // ask for these again next time
  return {
    ...result,
    unread: result.unread.length,
    files: result.files.map(f => ({ ...f, protected: PROTECTED.has(f.path.split('/')[0]) })),
  };
}

// ─── What else would ship? ────────────────────────────────────
// checks/ships.py reads Git history. That works the same for every Git host, so this keeps a
// local copy of the history of the two branches: commits and file names, not the code.
// Only the address and the sign-in below are Azure's.
const HISTORY = path.join(__dirname, '.cache', 'history');

function gitRemote({ org, project, repo, pat }) {
  return {
    url: `https://dev.azure.com/${parseOrgName(org)}/${encodeURIComponent(project)}/_git/${encodeURIComponent(repo)}`,
    header: `Authorization: Basic ${Buffer.from(`:${pat}`).toString('base64')}`,
  };
}

let historyQueue = Promise.resolve(); // one at a time, because they share the copy
const historyRead = new Map();        // branch pair → when it was last fetched

function findWhatShips(source, target, picked) {
  const answer = historyQueue.then(async () => {
    const [command, ...args] = await findPython();
    const settings = getSettings();
    const remotes = { source: gitRemote(settings.source), target: gitRemote(settings.target) };

    // The token goes to Git in its environment, so it is never on disk or in a command line.
    const headers = [...new Map(Object.values(remotes).map(r => [`http.${r.url}.extraHeader`, r.header]))];
    const env = { GIT_TERMINAL_PROMPT: '0', GCM_INTERACTIVE: 'never', GIT_CONFIG_COUNT: String(headers.length + 1),
      GIT_CONFIG_KEY_0: 'credential.helper', GIT_CONFIG_VALUE_0: '' };
    headers.forEach(([key, value], i) => { env[`GIT_CONFIG_KEY_${i + 1}`] = key; env[`GIT_CONFIG_VALUE_${i + 1}`] = value; });

    const name = crypto.createHash('sha1').update(remotes.source.url + '\n' + remotes.target.url).digest('hex').slice(0, 12);
    const folder = path.join(HISTORY, name);
    const git = (seconds, ...a) => run('git', ['-C', folder, ...a], [], seconds, env)
      .catch(e => {
        if (e.code === 'ENOENT') throw new Error('it needs Git on this computer');
        if (/could not read Username|Authentication failed|returned error: 40[13]/.test(e.message)) {
          throw new Error('Azure DevOps refused the sign-in. Check that the token is valid and can read code');
        }
        throw e;
      });
    const branches = { source, target };
    const key = [name, source, target].join('\n');
    if (!(Date.now() - historyRead.get(key) < 60000 && fs.existsSync(path.join(folder, 'HEAD')))) { // adding a file and checking again shouldn't fetch again
      fs.mkdirSync(folder, { recursive: true });
      await git(30, 'init', '--quiet', '--bare');
      for (const side of ['source', 'target']) {
        await git(30, 'config', `remote.${side}.url`, remotes[side].url);
        await git(900, 'fetch', '--quiet', '--no-tags', '--filter=blob:none', side, `+refs/heads/${branches[side]}:refs/${side}/${branches[side]}`);
      }
      historyRead.set(key, Date.now());
    }

    const ask = { repo: folder, into: `refs/target/${target}`, from: `refs/source/${source}`, files: picked, online: true };
    const script = path.join(__dirname, 'checks', 'ships.py');
    const result = JSON.parse(await run(command, [...args, '-I', script], [JSON.stringify(ask)], 180, env));
    const flag = f => ({ ...f, protected: PROTECTED.has(f.path.split('/')[0]) });
    return { ...result, changes: result.changes.map(c => ({ ...c, missing: c.missing.map(flag) })) };
  });
  historyQueue = answer.catch(() => {});
  return answer;
}

function computeDiff(oldText, newText) {
  if (typeof oldText !== 'string') oldText = '';
  if (typeof newText !== 'string') newText = '';

  const patch = Diff.structuredPatch('target', 'source', oldText, newText, '', '', { context: 3 });
  const result = [];

  for (const hunk of (patch.hunks || [])) {
    result.push({
      type: 'hunk',
      a: `@@ -${hunk.oldStart},${hunk.oldLines} +${hunk.newStart},${hunk.newLines} @@`,
      ctx: '',
    });
    let la = hunk.oldStart;
    let lb = hunk.newStart;
    for (const line of hunk.lines) {
      const m = line[0], code = line.slice(1);
      if (m === ' ')      { result.push({ type: 'ctx', la, lb, code }); la++; lb++; }
      else if (m === '-') { result.push({ type: 'del', la, lb: null, code }); la++; }
      else if (m === '+') { result.push({ type: 'add', la: null, lb, code }); lb++; }
    }
  }

  if (result.length === 0 && oldText === newText && oldText) {
    // No changes - show a few context lines
    const lines = oldText.split('\n').slice(0, 5);
    lines.forEach((code, i) => result.push({ type: 'ctx', la: i+1, lb: i+1, code }));
  }

  return result;
}

// ─── Routes ───────────────────────────────────────────────────

// GET /api/settings
app.get('/api/settings', (_req, res) => {
  const s = getSettings();
  const maskPat = p => p ? p.slice(-4).padStart(Math.min(p.length, 16), '•') : '';
  const ok = side => !!(side.org && side.project && side.repo && side.pat);
  res.json({
    source: { org: s.source.org, project: s.source.project, repo: s.source.repo, patMasked: maskPat(s.source.pat), hasCredentials: ok(s.source) },
    target: { org: s.target.org, project: s.target.project, repo: s.target.repo, patMasked: maskPat(s.target.pat), hasCredentials: ok(s.target) },
    hasCredentials: ok(s.source) && ok(s.target),
  });
});

// POST /api/settings
app.post('/api/settings', (req, res) => {
  try {
    if (req.body.source || req.body.target) {
      saveSettings(req.body);
    } else {
      // legacy flat format
      const cfg = { org: req.body.org, project: req.body.project, repo: req.body.repo, pat: req.body.pat };
      saveSettings({ source: cfg, target: cfg });
    }
    res.json({ ok: true });
  } catch (err) { res.status(500).json({ error: err.message }); }
});

// POST /api/test-connection
app.post('/api/test-connection', async (req, res) => {
  try {
    const { client } = makeClient(req.body);
    // maxRedirects:0 so 302 (invalid org) throws instead of being silently followed
    const r = await client.get('refs', {
      params: { filter: 'heads/', $top: 5 },
      maxRedirects: 0,
    });
    // Validate the response looks like an Azure DevOps JSON response
    if (!r.data || typeof r.data !== 'object' || (!Array.isArray(r.data.value) && r.data.count === undefined)) {
      throw new Error('Unexpected response — check org URL, project, and repo name');
    }
    const count = r.data.count ?? r.data.value?.length ?? 0;
    res.json({ ok: true, message: `Connected — ${count} branch${count !== 1 ? 'es' : ''} found` });
  } catch (err) {
    res.status(400).json({ ok: false, error: mapAdoAuthError(err, 'Connection failed') });
  }
});

// POST /api/ado/projects — list projects the PAT can access in an org
app.post('/api/ado/projects', async (req, res) => {
  try {
    const { client } = makeOrgClient(req.body.org, req.body.pat);
    const r = await client.get('_apis/projects', {
      params: { $top: 500, stateFilter: 'wellFormed' },
    });
    const projects = (r.data.value || [])
      .map(p => ({ id: p.id, name: p.name }))
      .sort((a, b) => a.name.localeCompare(b.name));
    res.json({ projects });
  } catch (err) {
    console.error('POST /api/ado/projects:', err.response?.data || err.message);
    res.status(400).json({ error: mapAdoAuthError(err, 'Failed to list projects') });
  }
});

// POST /api/ado/repos — list git repos in a project the PAT can access
app.post('/api/ado/repos', async (req, res) => {
  try {
    const project = (req.body.project || '').trim();
    if (!project) return res.status(400).json({ error: 'Project is required' });
    const { client } = makeOrgClient(req.body.org, req.body.pat);
    const r = await client.get(`${encodeURIComponent(project)}/_apis/git/repositories`);
    const repos = (r.data.value || [])
      .map(repo => ({ id: repo.id, name: repo.name }))
      .sort((a, b) => a.name.localeCompare(b.name));
    res.json({ repos });
  } catch (err) {
    console.error('POST /api/ado/repos:', err.response?.data || err.message);
    res.status(400).json({ error: mapAdoAuthError(err, 'Failed to list repositories') });
  }
});

// GET /api/branches
app.get('/api/branches', async (req, res) => {
  const { side = 'source' } = req.query;
  try {
    const s = getSettings();
    const { client } = makeClient(side === 'target' ? s.target : s.source);
    const refsResp = await client.get('refs', { params: { filter: 'heads/' } });
    const refs = refsResp.data.value || [];

    // Get last commit for top 15 branches
    const branches = await Promise.all(refs.slice(0, 15).map(async ref => {
      const name = ref.name.replace('refs/heads/', '');
      let commit = ref.objectId.slice(0, 7);
      let commitId = ref.objectId;
      let author = ref.creator?.uniqueName?.split('@')[0] || ref.creator?.displayName || 'unknown';
      let when = '?';
      let stale = false;

      try {
        const cr = await client.get('commits', {
          params: {
            'searchCriteria.itemVersion.version': name,
            'searchCriteria.itemVersion.versionType': 'branch',
            '$top': 1,
          },
        });
        const c = cr.data.value?.[0];
        if (c) {
          commit   = c.commitId.slice(0, 7);
          commitId = c.commitId;
          author   = c.author?.name || c.committer?.name || author;
          const d  = new Date(c.author?.date || c.committer?.date);
          when     = relativeTime(d);
          stale    = (Date.now() - d.getTime()) > 30 * 24 * 60 * 60 * 1000;
        }
      } catch {}

      return { name, commit, commitId, author, when, stale };
    }));

    // Append remaining branches without commit detail
    for (const ref of refs.slice(15)) {
      branches.push({
        name: ref.name.replace('refs/heads/', ''),
        commit: ref.objectId.slice(0, 7),
        commitId: ref.objectId,
        author: ref.creator?.displayName || 'unknown',
        when: '?',
        stale: false,
      });
    }

    res.json({ branches });
  } catch (err) {
    console.error('GET /api/branches:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// GET /api/branch-commits?branch=source-branch&top=8&side=source
app.get('/api/branch-commits', async (req, res) => {
  const { branch = 'main', top = 8, side = 'source' } = req.query;
  try {
    const s = getSettings();
    const { client } = makeClient(side === 'target' ? s.target : s.source);
    const r = await client.get('commits', {
      params: {
        'searchCriteria.itemVersion.version': branch,
        'searchCriteria.itemVersion.versionType': 'branch',
        '$top': Math.min(parseInt(top) || 8, 50),
      },
    });
    const commits = (r.data.value || []).map(c => ({
      id: c.commitId,
      shortId: c.commitId.slice(0, 7),
      message: (c.comment || '').split('\n')[0].trim(),
      author: c.author?.name || c.committer?.name || 'Unknown',
      date: c.author?.date || c.committer?.date || '',
    }));
    res.json({ commits });
  } catch (err) {
    console.error('GET /api/branch-commits:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// GET /api/tree?branch=source-branch&side=source
app.get('/api/tree', async (req, res) => {
  const { branch = 'main', side = 'source' } = req.query;
  try {
    const s = getSettings();
    const { client, repo } = makeClient(side === 'target' ? s.target : s.source);
    const r = await client.get('items', {
      params: {
        scopePath: '/',
        recursionLevel: 'Full',
        'versionDescriptor.version': branch,
        'versionDescriptor.versionType': 'branch',
      },
    });
    const tree = buildTree(r.data.value, repo);
    res.json({ tree });
  } catch (err) {
    console.error('GET /api/tree:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// GET /api/diff?source=source-branch&target=target-branch&folders=src,lib
app.get('/api/diff', async (req, res) => {
  const { source = 'main', target = 'main', folders } = req.query;
  try {
    const s = getSettings();
    const { client: sc } = makeClient(s.source);
    const { client: tc } = makeClient(s.target);
    const norm = v => (v || '').trim().toLowerCase();
    const sameRepo = norm(s.source.org) === norm(s.target.org) && norm(s.source.project) === norm(s.target.project) && norm(s.source.repo) === norm(s.target.repo);

    function mapChangeType(ct) {
      if (typeof ct === 'number') {
        if (ct & 2) return 'mod'; if (ct & 1) return 'add'; if (ct & 4) return 'del'; if (ct & 8) return 'mod'; return 'mod';
      }
      const st = String(ct).toLowerCase();
      if (st.includes('edit')) return 'mod'; if (st.includes('delete')) return 'del'; if (st.includes('add')) return 'add'; return 'mod';
    }

    let files = [];

    if (sameRepo) {
      // Fast path: Azure diffs/commits within same repo
      const PAGE = 1000, MAX = 50000;
      let allChanges = [];
      for (let skip = 0; skip < MAX; skip += PAGE) {
        const r = await sc.get('diffs/commits', {
          params: { baseVersion: target, baseVersionType: 'branch', targetVersion: source, targetVersionType: 'branch', diffCommonCommit: false, '$top': PAGE, '$skip': skip },
        });
        const batch = r.data.changes || [];
        allChanges = allChanges.concat(batch);
        if (batch.length < PAGE) break;
      }
      let changes = allChanges.filter(c => !c.item?.isFolder);
      if (folders) {
        const fl = folders.split(',').map(f => f.trim()).filter(Boolean);
        if (fl.length) changes = changes.filter(c => { const p = (c.item?.path||'').replace(/^\//,''); return fl.some(f => p === f || p.startsWith(f+'/')); });
      }
      files = changes.map((c, i) => ({ id: `f${i+1}`, path: (c.item?.path||'').replace(/^\//,''), change: mapChangeType(c.changeType), add: 0, del: 0, selected: true }));
    } else {
      // Cross-repo: compare file trees using git blob SHA (objectId) — same content = same SHA
      const fl = (folders || '').split(',').map(f => f.trim()).filter(Boolean);
      if (!fl.length) return res.status(400).json({ error: 'Select at least one folder before comparing cross-repo branches.' });

      const fetchItems = async (client, branch, folderPaths) => {
        const all = [];
        for (const fp of folderPaths) {
          try {
            const r = await client.get('items', { params: { scopePath: '/'+fp, recursionLevel: 'Full', 'versionDescriptor.version': branch, 'versionDescriptor.versionType': 'branch' } });
            all.push(...(r.data.value||[]).filter(i => !i.isFolder));
          } catch { /* folder absent on this side */ }
        }
        return all;
      };

      const [srcItems, tgtItems] = await Promise.all([fetchItems(sc, source, fl), fetchItems(tc, target, fl)]);
      const srcMap = new Map(srcItems.map(i => [i.path.replace(/^\//,''), i.objectId]));
      const tgtMap = new Map(tgtItems.map(i => [i.path.replace(/^\//,''), i.objectId]));
      let idx = 1;
      for (const [p, sid] of srcMap) {
        if (!tgtMap.has(p)) files.push({ id: `f${idx++}`, path: p, change: 'add', add: 0, del: 0, selected: true });
        else if (tgtMap.get(p) !== sid) files.push({ id: `f${idx++}`, path: p, change: 'mod', add: 0, del: 0, selected: true });
      }
      for (const [p] of tgtMap) {
        if (!srcMap.has(p)) files.push({ id: `f${idx++}`, path: p, change: 'del', add: 0, del: 0, selected: true });
      }
    }

    res.json({ files, crossRepo: !sameRepo });
  } catch (err) {
    console.error('GET /api/diff:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// GET /api/commit-log?source=source-branch&target=target-branch&folders=src,lib
app.get('/api/commit-log', async (req, res) => {
  const { source = 'main', target = 'main', folders } = req.query;
  try {
    const { client } = makeClient(getSettings().source);
    const fl = folders ? folders.split(',').map(f => f.trim()).filter(Boolean) : [];

    // 1. Get divergence info (aheadCount, commonCommit) from diffs/commits
    let commonCommit = null, aheadCount = 0, behindCount = 0;
    try {
      const diffResp = await client.get('diffs/commits', {
        params: {
          baseVersion: target,
          baseVersionType: 'branch',
          targetVersion: source,
          targetVersionType: 'branch',
        },
      });
      commonCommit = diffResp.data.commonCommit || null;
      aheadCount = diffResp.data.aheadCount || 0;
      behindCount = diffResp.data.behindCount || 0;
    } catch (e) {
      console.warn('diffs/commits failed, falling back:', e.message);
    }

    // 2. Get actual commits on source that are not on target
    const commitsResp = await client.get('commits', {
      params: {
        'searchCriteria.itemVersion.version': source,
        'searchCriteria.itemVersion.versionType': 'branch',
        'searchCriteria.compareVersion.version': target,
        'searchCriteria.compareVersion.versionType': 'branch',
        '$top': 200,
      },
    });
    const rawCommits = commitsResp.data.value || [];
    if (!aheadCount) aheadCount = rawCommits.length;

    // 3. Resolve common ancestor date
    let divergenceDate = null;
    if (commonCommit) {
      try {
        const baseResp = await client.get(`commits/${commonCommit}`);
        divergenceDate = baseResp.data.author?.date || baseResp.data.committer?.date || null;
      } catch { /* ignore */ }
    }

    // 4. Fetch file changes per commit (parallel, capped at 50 for performance)
    const sliced = rawCommits.slice(0, 50);
    const commitDetails = await Promise.all(sliced.map(async (commit) => {
      let files = [];
      try {
        const changesResp = await client.get(`commits/${commit.commitId}/changes`);
        const changes = (changesResp.data.changes || []).filter(c => !c.item?.isFolder);
        files = changes
          .map(c => ({
            path: (c.item?.path || '').replace(/^\//, ''),
            change: (() => {
              const ct = c.changeType;
              if (typeof ct === 'number') {
                if (ct & 2) return 'mod';
                if (ct & 1) return 'add';
                if (ct & 4) return 'del';
                if (ct & 8) return 'mod';
                return 'mod';
              }
              const s = String(ct).toLowerCase();
              if (s.includes('edit')) return 'mod';
              if (s.includes('delete')) return 'del';
              if (s.includes('add')) return 'add';
              return 'mod';
            })(),
          }))
          .filter(f => f.path);

        if (fl.length) {
          files = files.filter(f => fl.some(folder => f.path === folder || f.path.startsWith(folder + '/')));
        }
      } catch { /* skip if commit details unavailable */ }

      return {
        id: commit.commitId,
        shortId: commit.commitId.slice(0, 7),
        message: commit.comment || '',
        author: commit.author?.name || commit.committer?.name || 'Unknown',
        email: commit.author?.email || '',
        date: commit.author?.date || commit.committer?.date || '',
        files,
        fileCount: files.length,
      };
    }));

    // Only include commits that touched the requested folders (if folders specified)
    const filtered = fl.length
      ? commitDetails.filter(c => c.fileCount > 0)
      : commitDetails;

    res.json({
      commits: filtered,
      divergenceDate,
      commonCommit,
      aheadCount,
      behindCount,
      totalCommits: rawCommits.length,
      truncated: rawCommits.length > 50,
    });
  } catch (err) {
    console.error('GET /api/commit-log:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// GET /api/file-diff?path=src/foo.ts&source=source-branch&target=target-branch&change=mod
app.get('/api/file-diff', async (req, res) => {
  const { path: filePath, source = 'main', target = 'main', change = 'mod' } = req.query;
  try {
    const s = getSettings();
    const { client: sc, orgName: sOrg, project: sProj, repo: sRepo } = makeClient(s.source);
    const { client: tc, orgName: tOrg, project: tProj, repo: tRepo } = makeClient(s.target);

    const fetchText = async (client, branch) => {
      try {
        const r = await client.get('items', {
          params: {
            path: '/'+filePath,
            'versionDescriptor.version': branch,
            'versionDescriptor.versionType': 'branch',
            '$format': 'text',
          },
          headers: { Accept: 'text/plain' }, responseType: 'text',
        });
        return typeof r.data === 'string' ? r.data : JSON.stringify(r.data, null, 2);
      } catch { return ''; }
    };

    const fetchLastCommit = async () => {
      const isDeleted = change === 'del';
      const client = isDeleted ? tc : sc;
      const branch = isDeleted ? target : source;
      const orgName = isDeleted ? tOrg : sOrg;
      const project = isDeleted ? tProj : sProj;
      const repo    = isDeleted ? tRepo : sRepo;
      try {
        const r = await client.get('commits', {
          params: {
            'searchCriteria.itemPath': '/'+filePath,
            'searchCriteria.itemVersion.version': branch,
            'searchCriteria.itemVersion.versionType': 'branch',
            'searchCriteria.historyMode': 'fullHistorySimplifyMerges',
            'searchCriteria.showOldestCommitsFirst': false,
            '$top': 20,
          },
        });
        const ct = x => Math.max(Date.parse(x.author?.date||0)||0, Date.parse(x.committer?.date||0)||0);
        const c = (r.data.value||[]).slice().sort((a,b)=>ct(b)-ct(a))[0];
        if (!c) return null;
        return {
          id: c.commitId, shortId: c.commitId.slice(0,7),
          message: (c.comment||'').split('\n')[0].trim(),
          author: c.author?.name || c.committer?.name || 'Unknown',
          date: c.author?.date || c.committer?.date || '',
          branch,
          url: `https://dev.azure.com/${orgName}/${encodeURIComponent(project)}/_git/${encodeURIComponent(repo)}/commit/${c.commitId}`,
        };
      } catch { return null; }
    };

    const [targetContent, sourceContent, commit] = await Promise.all([
      change === 'add' ? Promise.resolve('') : fetchText(tc, target),
      change === 'del' ? Promise.resolve('') : fetchText(sc, source),
      fetchLastCommit(),
    ]);
    const diffLines = computeDiff(targetContent, sourceContent);
    res.json({ diffLines, commit, add: diffLines.filter(l=>l.type==='add').length, del: diffLines.filter(l=>l.type==='del').length });
  } catch (err) {
    console.error('GET /api/file-diff:', err.message);
    res.status(500).json({ error: err.message });
  }
});

// GET /api/reviewers
app.get('/api/reviewers', async (req, res) => {
  const s = getSettings();
  const orgName = parseOrgName(s.target.org);
  const auth = Buffer.from(`:${s.target.pat}`).toString('base64');
  const COLORS = ['#4D8BFF', '#A371F7', '#3FB950', '#F4A300', '#F85149', '#5B8DFF'];

  try {
    const teamsResp = await axios.get(
      `https://dev.azure.com/${orgName}/_apis/projects/${encodeURIComponent(s.target.project)}/teams?api-version=7.0`,
      { headers: { Authorization: `Basic ${auth}` } }
    );
    const team = teamsResp.data.value?.[0];
    if (!team) return res.json({ reviewers: [] });

    const membersResp = await axios.get(
      `https://dev.azure.com/${orgName}/_apis/projects/${encodeURIComponent(s.target.project)}/teams/${team.id}/members?api-version=7.0`,
      { headers: { Authorization: `Basic ${auth}` } }
    );

    const reviewers = (membersResp.data.value || []).map((m, idx) => {
      const identity = m.identity || m;
      return {
        id:         identity.id || identity.descriptor || String(idx),
        name:       identity.displayName || 'Team Member',
        role:       team.name,
        initials:   getInitials(identity.displayName),
        color:      COLORS[idx % COLORS.length],
        uniqueName: identity.uniqueName || '',
      };
    });

    res.json({ reviewers });
  } catch (err) {
    console.error('GET /api/reviewers:', err.response?.data?.message || err.message);
    res.json({ reviewers: [], warning: 'Could not fetch team members' });
  }
});

// POST /api/forgotten-files — what else has to be in this PR for its code to work?
// Only advice: when it can't be worked out, the UI says so and the PR can still be raised.
app.post('/api/forgotten-files', async (req, res) => {
  const { source, target, files = [] } = req.body;
  try {
    res.json(await findForgottenFiles(source, target, files));
  } catch (err) {
    console.error('POST /api/forgotten-files:', err.response?.status || '', err.message);
    res.status(500).json({ error: err.response ? mapAdoAuthError(err) : err.message });
  }
});

// POST /api/what-ships — which changes do these files carry, and what would they undo? Only advice too.
app.post('/api/what-ships', async (req, res) => {
  const { source, target, files = [] } = req.body;
  try {
    res.json(await findWhatShips(source, target, files));
  } catch (err) {
    console.error('POST /api/what-ships:', err.message);
    res.status(500).json({ error: err.message });
  }
});

// POST /api/create-pr
app.post('/api/create-pr', async (req, res) => {
  const { source, target, workingBranch, files, prTitle, prDesc, reviewers: reviewerList = [], backup = true } = req.body;

  try {
    const { client, orgName, project, repo } = makeClient(getSettings().target);
    const sc = makeClient(getSettings().source).client;

    // 1. Get target branch tip OID
    const refsR = await client.get('refs', { params: { filter: `heads/${target}` } });
    const targetRef = (refsR.data.value || []).find(r => r.name === `refs/heads/${target}`);
    if (!targetRef) throw new Error(`Branch '${target}' not found`);
    const targetOid = targetRef.objectId;

    // 1a. Read every selected file before creating anything. If one can't be read
    // exactly, stop here: a PR must never be missing a file the user selected.
    const changes = [];
    const failed = [];
    const ids = files.some(f => f.change !== 'del') ? await fetchBlobIds(sc, source) : new Map();
    for (const file of files) {
      if (file.change === 'del') {
        changes.push({ changeType: 'delete', item: { path: '/' + file.path } });
        continue;
      }
      try {
        const bytes = await fetchBlob(sc, ids.get(file.path));
        changes.push({
          changeType: file.change === 'add' ? 'add' : 'edit',
          item: { path: '/' + file.path },
          newContent: { content: bytes.toString('base64'), contentType: 'base64encoded' },
        });
      } catch (e) {
        failed.push(`${file.path} (${e.response?.status ? `HTTP ${e.response.status}` : e.message})`);
      }
    }
    if (failed.length) {
      const list = failed.slice(0, 5).join(', ') + (failed.length > 5 ? ` and ${failed.length - 5} more` : '');
      throw new Error(`Nothing was created. ${failed.length} of ${files.length} files could not be read from '${source}': ${list}`);
    }
    if (changes.length === 0) throw new Error('No files selected');

    // 1b. Snapshot the target branch BEFORE anything else, so there is always a
    // restore point for branch B at the moment the merge was raised.
    let backupBranch = null;
    if (backup) {
      backupBranch = await resolveBackupName(client, target);
      const bk = await client.post('refs', [
        { name: `refs/heads/${backupBranch}`, oldObjectId: '0000000000000000000000000000000000000000', newObjectId: targetOid }
      ]);
      const upd = bk.data?.value?.[0];
      if (upd && upd.success === false) {
        throw new Error(`Failed to create backup branch '${backupBranch}': ${upd.updateStatus || 'unknown error'}`);
      }
    }

    // 2. Create working branch
    await client.post('refs', [
      { name: `refs/heads/${workingBranch}`, oldObjectId: '0000000000000000000000000000000000000000', newObjectId: targetOid }
    ]);

    // 3. Push all changes in one commit
    await client.post('pushes', {
      refUpdates: [{ name: `refs/heads/${workingBranch}`, oldObjectId: targetOid }],
      commits: [{
        comment: `[Selective Merge] ${files.length} files from ${source}\n\nGenerated by Selective Merge Tool`,
        changes,
      }],
    });

    // 4. Create PR
    const prR = await client.post('pullrequests', {
      title:         prTitle,
      description:   prDesc,
      sourceRefName: `refs/heads/${workingBranch}`,
      targetRefName: `refs/heads/${target}`,
      reviewers:     reviewerList.map(r => ({ id: r.id })),
    });

    const prId = prR.data.pullRequestId;
    const prUrl = `https://dev.azure.com/${orgName}/${encodeURIComponent(project)}/_git/${encodeURIComponent(repo)}/pullrequest/${prId}`;

    res.json({ ok: true, prId, prUrl, workingBranch, filesCount: changes.length, backupBranch });
  } catch (err) {
    console.error('POST /api/create-pr:', err.response?.data || err.message);
    res.status(500).json({ error: err.response?.data?.message || err.message });
  }
});

// ─── Start ─────────────────────────────────────────────────────
const PORT = process.env.PORT || 3000;
// Only reachable from this computer by default: there is no login, and the server
// acts with your access token. Set HOST=0.0.0.0 to share it on a network you trust.
const HOST = process.env.HOST || '127.0.0.1';
app.listen(PORT, HOST, () => {
  const s = getSettings();
  console.log(`\n  Selective Merge Tool  http://localhost:${PORT}`);
  if (!s.source.org || !s.source.pat) {
    console.log(`  First-run: open the app and enter your Azure DevOps credentials.\n`);
  } else {
    console.log(`  Source: ${s.source.org} / ${s.source.project} / ${s.source.repo}`);
    console.log(`  Target: ${s.target.org} / ${s.target.project} / ${s.target.repo}\n`);
  }
});
