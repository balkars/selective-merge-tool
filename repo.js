// Everything this tool does with a repository. It only uses Git, so it works the same wherever the
// repository is hosted, and it signs in the way your own `git fetch` does. No host's API, no tokens.
//
// A repository is a folder on this computer or a Git address. For an address it keeps a copy in
// .cache/repos: the whole history, and the content of a file only once it is needed.
// In a folder of yours it never touches your files, your index or the branch you are on.
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { run } = require('./checks/python');

const CACHE = path.join(__dirname, '.cache');
const PLAIN = ['log.showSignature=false', 'color.ui=false', 'core.quotePath=false'].flatMap(x => ['-c', x]);
const short = text => crypto.createHash('sha1').update(text).digest('hex').slice(0, 12);
const withoutSecrets = text => text.replace(/\/\/[^/@\s]+@/g, '//'); // https://name:token@host

function git(dir, args, { env, ...options } = {}) {
  return run('git', ['-C', dir, ...PLAIN, ...args], {
    seconds: 120, ...options,
    env: { GIT_TERMINAL_PROMPT: '0', GIT_OPTIONAL_LOCKS: '0', LANGUAGE: 'en', ...env },
  }).catch(e => { throw explain(e, dir); });
}
const text = async (...args) => (await git(...args)).toString('utf8');
const line = async (...args) => (await text(...args)).trim();
const exactly = { env: { GIT_LITERAL_PATHSPECS: '1' } }; // a file may be called "[id].tsx"

/** Git's own words, or better ones for what people run into most. */
function explain(e, dir) {
  if (e.code === 'ENOENT') return new Error('Git is not installed on this computer, or not on its PATH');
  const said = withoutSecrets(e.said || e.message);
  const better =
    /dubious ownership/.test(said)
      ? `Git doesn't trust this folder, because another user owns it. If it is yours, run: git config --global --add safe.directory "${dir.replace(/\\/g, '/')}"` :
    /could not read (Username|Password)|Authentication failed|returned error: 40[13]|Permission denied \(|terminal prompts disabled|Host key verification failed/i.test(said)
      ? 'Git could not open this repository. Check the address. If it is right, sign in once with "git clone" or "git fetch" in a terminal, and try again' :
    /took longer than/.test(said)
      ? 'Git got no answer in time. It may be waiting for you to sign in: run "git fetch" once in a terminal, and try again' :
    /Could not resolve host|Failed to connect|Connection refused|Connection timed out|Network is unreachable/i.test(said)
      ? 'The host of this repository could not be reached. Check the address and your connection' :
    /empty ident|Please tell me who you are|unable to auto-detect email/i.test(said)
      ? 'Git doesn\'t know who you are. Run: git config --global user.name "Your Name" and git config --global user.email you@example.com' :
    /\(stale info\)|\(already exists\)|reference already exists/.test(said)
      ? 'a branch with that name already exists. Give the new branch another name' : '';
  if (better) return Object.assign(new Error(better), { said });
  const lines = said.split('\n').map(l => l.trim()).filter(Boolean);
  const refused = lines.filter(l => /^! \[/.test(l)).map(l => (l.match(/\((.*)\)$/) || [])[1]).filter(Boolean);
  const host = refused.length ? lines.filter(l => /^remote:/.test(l)).map(l => l.slice(7).trim()).filter(Boolean) : [];
  const why = lines.filter(l => /^(fatal|error):/.test(l)).map(l => l.replace(/^(fatal|error):\s*/, ''));
  return Object.assign(new Error([...new Set([...refused, ...host])].join('. ').slice(0, 500) || why[0] || lines.pop() || 'Git failed'), { said, exit: e.exit });
}

// ─── Opening a repository ─────────────────────────────────────

// https://…, ssh://…, git@host:owner/repo.git, codecommit::region://repo. "D:\code" is a folder.
const isAddress = at => /^(https?|ssh|git|file):\/\//i.test(at) || /^codecommit::?[\w-]*:?\/\//i.test(at) ||
  (/^[\w.-]+(@[\w.-]+)?:(?![\\:])\S/.test(at) && !/^[a-z]:/i.test(at) && !at.startsWith('-'));

const isRepo = folder => fs.existsSync(path.join(folder, '.git')) ||
  ['HEAD', 'objects', 'refs'].every(x => fs.existsSync(path.join(folder, x)));

/** The repositories directly inside a folder. */
function reposIn(folder) {
  try {
    return fs.readdirSync(folder, { withFileTypes: true })
      .filter(e => (e.isDirectory() || e.isSymbolicLink()) && !e.name.startsWith('.') && isRepo(path.join(folder, e.name)))
      .map(e => path.join(folder, e.name)).sort((a, b) => a.localeCompare(b));
  } catch { return []; }
}

const opened = new Map();

/** {at, dir, remote, url, partial, name, host}. Throws with `inside` when it is a folder of repositories. */
async function open(given) {
  const at = (given || '').trim().replace(/^(["'])(.*)\1$/, '$2').trim(); // Windows copies a path with quotes
  if (!at) throw new Error('Enter a folder or a Git address');
  const known = opened.get(at);
  if (known && fs.existsSync(known.dir)) return known;
  const repo = isAddress(at) ? await openAddress(at) : await openFolder(at);
  repo.host = hostOf(repo.url);
  repo.name = repo.url && (repo.host ? repo.host.name : repo.url.replace(/[\\/]+$/, '').split(/[\\/:]/).pop().replace(/\.git$/, ''))
    || path.basename(repo.dir).replace(/\.git$/, '');
  opened.set(at, repo);
  return repo;
}

async function openAddress(at) {
  if (/^\w+:\/\/[^/@]*:[^/@]*@/.test(at)) {
    throw new Error('Leave the password or token out of the address. Git signs in by itself');
  }
  const dir = path.join(CACHE, 'repos', short(at));
  if (!fs.existsSync(path.join(dir, 'ready'))) {
    fs.rmSync(dir, { recursive: true, force: true }); // an attempt that didn't finish
    fs.mkdirSync(dir, { recursive: true });
    await git(dir, ['init', '--quiet', '--bare']);
    await git(dir, ['config', 'remote.origin.url', at]);
    await git(dir, ['config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*']);
    await git(dir, ['fetch', '--quiet', '--no-tags', '--filter=blob:none', 'origin'], { seconds: 3600 });
    fs.writeFileSync(path.join(dir, 'ready'), '');
  }
  const partial = await line(dir, ['config', '--default', 'false', '--get', 'remote.origin.promisor']) === 'true';
  return { at, dir, remote: 'origin', url: at, partial, copy: true, fetched: Date.now() };
}

async function openFolder(at) {
  const folder = path.resolve(at.replace(/^~(?=$|[\\/])/, os.homedir()));
  if (!fs.existsSync(folder)) throw new Error(`There is no folder ${folder}`);
  if (!fs.statSync(folder).isDirectory()) throw new Error(`${folder} is a file. Enter the folder of a repository`);
  let dir;
  try {
    dir = path.resolve(await line(folder, ['rev-parse', '--is-inside-work-tree']) === 'true'
      ? await line(folder, ['rev-parse', '--show-toplevel']) : await line(folder, ['rev-parse', '--absolute-git-dir']));
  } catch (e) {
    if (!/not a git repository/i.test(e.said || '')) throw e;
    const inside = reposIn(folder);
    throw Object.assign(new Error(inside.length ? 'This folder is not a repository, but it has some inside. Choose one'
      : `${folder} is not a Git repository`), { inside });
  }
  const remotes = (await text(dir, ['remote'])).split('\n').map(r => r.trim()).filter(Boolean);
  const remote = remotes.includes('origin') ? 'origin' : remotes[0] || null;
  const url = remote ? await line(dir, ['remote', 'get-url', remote]) : '';
  const partial = remote ? await line(dir, ['config', '--default', 'false', '--get', `remote.${remote}.promisor`]) === 'true' : false;
  return { at, dir, remote, url, partial, copy: false };
}

/** Where people look at this repository in a browser, if it is a host we know. Only used for links. */
function hostOf(address) {
  let m = /^codecommit::([\w-]+):\/\/(?:[^@]+@)?(.+)$/.exec(address || '');
  if (m) return codeCommit(m[1], m[2]);
  m = /^(?:\w+:\/\/)?(?:[^@/]+@)?([\w.-]+)(?::\d+(?=\/))?[:/](.+?)(?:\.git)?\/*$/.exec(address || '');
  if (!m || /^file:|^[a-z]:[\\/]|^[\\/.]/i.test(address)) return null;
  let [, host, where] = m;
  where = where.replace(/^\/+/, '');
  if (!host.includes('.')) host = ['github', 'gitlab'].filter(h => host.includes(h)).map(h => `${h}.com`)[0] || host; // a name from ~/.ssh/config
  const parts = where.split('/');
  const last = decodeURIComponent(parts[parts.length - 1]);

  if (/^git-codecommit\./.test(host)) return codeCommit(host.split('.')[1], last);
  if (/(^|\.)(dev\.azure|visualstudio)\.com$/.test(host)) {
    const old = /^([\w-]+)\.visualstudio\.com$/.exec(host);
    const [org, project] = /^v3\//.test(where) ? parts.slice(1) : old ? [old[1], ...parts.filter(p => p !== 'DefaultCollection')] : parts;
    const web = `https://dev.azure.com/${org}/${project === '_git' ? parts[parts.length - 1] : project}/_git/${parts[parts.length - 1]}`;
    return { title: 'Azure DevOps', name: last, web, request: 'pull request',
      commit: id => `${web}/commit/${id}`,
      propose: (from, into) => `${web}/pullrequestcreate?sourceRef=${encodeURIComponent(from)}&targetRef=${encodeURIComponent(into)}` };
  }
  const web = `https://${host}/${where}`;
  const branch = name => name.split('/').map(encodeURIComponent).join('/');
  if (/\/_git\//.test(where)) return { title: host, name: last, web, request: 'pull request', // Azure DevOps on a company's own server
    commit: id => `${web}/commit/${id}`, propose: (from, into) => `${web}/pullrequestcreate?sourceRef=${encodeURIComponent(from)}&targetRef=${encodeURIComponent(into)}` };
  if (/github/.test(host)) return { title: 'GitHub', name: where, web, request: 'pull request',
    commit: id => `${web}/commit/${id}`, propose: (from, into) => `${web}/compare/${branch(into)}...${branch(from)}?expand=1` };
  if (/gitlab/.test(host)) return { title: 'GitLab', name: where, web, request: 'merge request',
    commit: id => `${web}/-/commit/${id}`,
    propose: (from, into) => `${web}/-/merge_requests/new?merge_request%5Bsource_branch%5D=${encodeURIComponent(from)}&merge_request%5Btarget_branch%5D=${encodeURIComponent(into)}` };
  if (host === 'bitbucket.org') return { title: 'Bitbucket', name: where, web, request: 'pull request',
    commit: id => `${web}/commits/${id}`,
    propose: (from, into) => `${web}/pull-requests/new?source=${encodeURIComponent(from)}&dest=${encodeURIComponent(into)}` };
  if (/gitea|forgejo|codeberg/.test(host)) return { title: host, name: where, web, request: 'pull request',
    commit: id => `${web}/commit/${id}`, propose: (from, into) => `${web}/compare/${branch(into)}...${branch(from)}` };
  return { title: host, name: where, request: 'pull request', commit: () => null, propose: () => null }; // it may still say so when we push
}

function codeCommit(region, name) {
  const web = `https://${region}.console.aws.amazon.com/codesuite/codecommit/repositories/${encodeURIComponent(name)}`;
  return { title: 'AWS CodeCommit', name, web, request: 'pull request',
    commit: id => `${web}/commit/${id}?region=${region}`,
    propose: (from, into) => `${web}/pull-requests/new/refs/heads/${into}/.../refs/heads/${from}?region=${region}` };
}

// ─── Reading ──────────────────────────────────────────────────

/** Get what is new on the host. Calls that come together share one fetch. */
function refresh(repo) {
  if (!repo.remote || Date.now() - (repo.fetched || 0) < 5000) return Promise.resolve();
  repo.fetching = repo.fetching || Promise.all([
    git(repo.dir, ['fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head',
      ...(repo.copy ? ['--prune'] : []), repo.remote], { seconds: 900 }),
    branchesThere(repo),
  ])
    .then(([, there]) => { repo.fetched = Date.now(); repo.there = there; })
    .finally(() => { repo.fetching = null; });
  return repo.fetching;
}

const LOCAL = ' (local)'; // a branch name can't hold a space, so this is never part of a real one

/** Newest first: the branches on the host, then what this computer has and the host doesn't. */
async function branches(repo) {
  const under = repo.remote ? `refs/remotes/${repo.remote}/` : 'refs/heads/';
  const out = await text(repo.dir, ['for-each-ref', '--sort=-committerdate',
    '--format=%(refname)%00%(objectname)%00%(committerdate:iso-strict)%00%(authorname)%00%(symref)',
    'refs/heads/', ...(repo.remote ? [under] : [])]);
  const all = out.split('\n').filter(Boolean).map(l => l.split('\0'))
    .filter(([, , date, , symbolic]) => date && !symbolic)
    .map(([ref, commitId, date, author]) => ({ ref, commitId, commit: commitId.slice(0, 7), date, author }));
  const shared = all.filter(b => b.ref.startsWith(under)).map(b => ({ ...b, name: b.ref.slice(under.length) }))
    .filter(b => !repo.there || repo.there.has(b.name)); // a clone remembers branches that were deleted on the host
  if (!repo.remote || repo.copy) return shared;
  const onHost = new Map(shared.map(b => [b.name, b.commitId]));
  const mine = [];
  for (const b of all.filter(b => b.ref.startsWith('refs/heads/'))) {
    const name = b.ref.slice(11), there = onHost.get(name);
    const behind = there && (there === b.commitId ||
      await git(repo.dir, ['merge-base', '--is-ancestor', b.commitId, there]).then(() => true, () => false));
    if (!behind) mine.push({ ...b, name: name + LOCAL, local: true });
  }
  return [...shared, ...mine];
}

/** The commit that a branch name from branches(), or a full commit id, stands for. */
async function commitOf(repo, name) {
  const ref = /^[0-9a-f]{40}([0-9a-f]{24})?$/.test(name) ? name
    : name.endsWith(LOCAL) ? `refs/heads/${name.slice(0, -LOCAL.length)}`
      : repo.remote ? `refs/remotes/${repo.remote}/${name}` : `refs/heads/${name}`;
  try {
    return await line(repo.dir, ['rev-parse', '--verify', '--quiet', `${ref}^{commit}`]);
  } catch {
    throw new Error(`There is no branch '${name}' in ${repo.name}`);
  }
}

const trees = new Map(); // a commit never changes, so its list of files doesn't either

/** path → {mode, type, id} for every file of a commit. */
async function files(repo, commit) {
  const key = `${repo.dir}\n${commit}`;
  if (!trees.has(key)) {
    const found = new Map();
    for (const entry of (await text(repo.dir, ['ls-tree', '-r', '-z', '--full-tree', commit])).split('\0')) {
      const tab = entry.indexOf('\t');
      if (tab < 0) continue;
      const [mode, type, id] = entry.slice(0, tab).split(' ');
      found.set(entry.slice(tab + 1), { mode, type, id });
    }
    if (trees.size > 7) trees.delete(trees.keys().next().value);
    trees.set(key, found);
  }
  return trees.get(key);
}

/** Download the files of a commit that a partial copy lacks, all at once. Git by itself would ask for them one by one. */
function bring(repo, commit, ids) {
  if (!repo.partial) return Promise.resolve();
  const job = (repo.bringing || Promise.resolve()).then(async () => {
    const wanted = new Set(ids);
    if (!wanted.size) return;
    const listed = await text(repo.dir, ['rev-list', '--objects', '--missing=print', '--no-walk', commit]);
    const missing = listed.split('\n').filter(l => l[0] === '?').map(l => l.slice(1).split(' ')[0]).filter(id => wanted.has(id));
    if (!missing.length) return;
    await git(repo.dir, ['-c', 'fetch.negotiationAlgorithm=noop', 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head',
      '--no-recurse-submodules', '--filter=blob:none', '--stdin', repo.remote], { input: missing.join('\n') + '\n', seconds: 1800 });
  });
  repo.bringing = job.catch(() => {});
  return job;
}

/** id → the bytes of that file, for files of a commit. */
async function read(repo, commit, ids) {
  const ask = [...new Set(ids)], found = new Map();
  if (!ask.length) return found;
  await bring(repo, commit, ask);
  const out = await git(repo.dir, ['cat-file', '--batch'], { input: ask.join('\n') + '\n', seconds: 600 });
  for (let at = 0; at < out.length;) {
    const end = out.indexOf(10, at);
    const [id, type, size] = out.toString('latin1', at, end).split(' ');
    at = end + 1;
    if (type === 'missing') continue;
    found.set(id, out.subarray(at, at + Number(size)));
    at += Number(size) + 1;
  }
  return found;
}

/** The newest commits, or only those that changed one file. */
async function log(repo, commit, { top = 1, file } = {}) {
  const out = await text(repo.dir, ['log', '-z', `-${top}`, '--no-notes', '--format=%H%x1f%an%x1f%aI%x1f%s', commit, '--', ...(file ? [file] : [])], exactly);
  return out.split('\0').filter(Boolean).map(entry => {
    const [id, author, date, ...message] = entry.trim().split('\x1f');
    return { id, shortId: id.slice(0, 7), author, date, message: message.join(' '), url: (repo.host && repo.host.commit(id)) || null };
  });
}

/** One folder in which Git can see both repositories: their own, or a new one that borrows from both. */
async function together(a, b) {
  if (a.dir === b.dir) return { dir: a.dir, online: a.partial && a.copy };
  const dir = path.join(CACHE, 'pairs', short(`${a.dir}\n${b.dir}`));
  if (!fs.existsSync(path.join(dir, 'HEAD'))) {
    fs.mkdirSync(dir, { recursive: true });
    await git(dir, ['init', '--quiet', '--bare']);
  }
  const borrow = [], cut = [];
  for (const [side, repo] of [['a', a], ['b', b]]) {
    borrow.push(path.resolve(repo.dir, await line(repo.dir, ['rev-parse', '--git-path', 'objects'])).replace(/\\/g, '/'));
    const shallow = path.resolve(repo.dir, await line(repo.dir, ['rev-parse', '--git-path', 'shallow']));
    if (fs.existsSync(shallow)) cut.push(fs.readFileSync(shallow, 'utf8'));
    if (repo.partial) { // it may need an older version of a file
      await git(dir, ['config', `remote.${side}.url`, repo.url]);
      await git(dir, ['config', `remote.${side}.promisor`, 'true']);
      await git(dir, ['config', `remote.${side}.partialclonefilter`, 'blob:none']);
    }
  }
  fs.mkdirSync(path.join(dir, 'objects', 'info'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'objects', 'info', 'alternates'), borrow.join('\n') + '\n');
  if (cut.length) fs.writeFileSync(path.join(dir, 'shallow'), cut.join(''));
  return { dir, online: a.partial || b.partial };
}

/** path → [lines added, lines removed] between two commits. Binary files are left out. */
async function lineCounts(dir, from, to, folders) {
  const out = await text(dir, ['diff', '--numstat', '-z', '--no-renames', '--no-ext-diff', '--no-textconv', from, to, '--', ...folders],
    { ...exactly, seconds: 300 });
  return new Map(out.split('\0').filter(Boolean).map(entry => {
    const [added, removed, ...file] = entry.split('\t');
    return [file.join('\t'), [Number(added), Number(removed)]];
  }).filter(([, [added]]) => !Number.isNaN(added)));
}

/** The lines that differ in one file, ready for the screen. */
async function lineDiff(dir, from, to, file) {
  const out = await text(dir, ['diff', '-U3', '--no-renames', '--no-ext-diff', '--no-textconv', from, to, '--', file], exactly);
  const lines = [], all = out.split('\n');
  let left = 0, right = 0, started = false;
  for (const l of all) {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(l);
    if (hunk) {
      [left, right, started] = [Number(hunk[1]), Number(hunk[2]), true];
      lines.push({ type: 'hunk', a: hunk[0], ctx: '' });
    } else if (started) {
      const code = l.slice(1);
      if (l[0] === ' ') lines.push({ type: 'ctx', la: left++, lb: right++, code });
      else if (l[0] === '-') lines.push({ type: 'del', la: left++, lb: null, code });
      else if (l[0] === '+') lines.push({ type: 'add', la: null, lb: right++, code });
    }
  }
  const note = lines.length ? null : /^Binary files/m.test(out) ? 'This is a binary file, so there are no lines to compare.'
    : /^new mode/m.test(out) ? 'Only the permissions of this file differ.' : 'This file is empty.';
  return { lines, note };
}

// ─── Publishing ───────────────────────────────────────────────

const stamp = (d = new Date()) => String(d.getDate()).padStart(2, '0') +
  ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'][d.getMonth()] + d.getFullYear();

/** Names of the branches that exist right now where this repository is pushed to. */
async function branchesThere(repo) {
  const out = repo.remote
    ? await text(repo.dir, ['ls-remote', '--heads', repo.remote], { seconds: 180 })
    : await text(repo.dir, ['for-each-ref', '--format=%(objectname)%09%(refname)', 'refs/heads/']);
  return new Map(out.split('\n').filter(l => l.includes('\trefs/heads/')).map(l => l.trim().split('\trefs/heads/').reverse()));
}

/** Copy files between repositories that share nothing. Git checks every byte against its id. */
async function copyFiles(from, commit, to, ids) {
  if (!ids.length) return;
  const found = await read(from, commit, ids);
  const pointer = [...found.values()].some(b => b.length < 300 && b.toString('latin1', 0, 40).startsWith('version https://git-lfs'));
  if (pointer) throw new Error('Nothing was created. Some of these files are stored with Git LFS, and their content can\'t be moved to another repository this way');
  const pack = await git(from.dir, ['pack-objects', '--stdout', '-q'], { input: ids.join('\n') + '\n', seconds: 600 });
  await git(to.dir, ['unpack-objects', '-q'], { input: pack, seconds: 600 });
}

/**
 * Make one commit on top of `into` that takes the picked files whole from `from`, and push it as a new branch.
 * `into` and `from` are the commits that were reviewed, so what ships is what was seen.
 */
async function publish({ source, target, from, into, picked, branch, message, targetName, backup }) {
  const stop = why => new Error(`Nothing was created. ${why}`);
  const valid = branch && await git(target.dir, ['check-ref-format', '--branch', branch]).then(out => out.toString().trim() === branch, () => false);
  if (!valid) throw stop(`'${branch}' can't be a branch name`);

  const theirs = await files(source, from), ours = await files(target, into);
  const gone = [], put = [], unknown = [];
  for (const file of new Set(picked)) {
    if (theirs.has(file)) put.push([file, theirs.get(file)]);
    else if (ours.has(file)) gone.push(file);
    else unknown.push(file);
  }
  if ([...picked].some(f => f.includes('\uFFFD'))) throw stop('The name of one of these files is not valid text, so it can\'t be taken over safely');
  if (unknown.length) throw stop(`${unknown.length} of ${picked.length} files are on neither branch: ${unknown.slice(0, 5).join(', ')}`);
  if (!put.length && !gone.length) throw stop('No files are selected');

  // Ask the host before writing anything: a new branch must never land on one that exists.
  const there = await branchesThere(target);
  if (there.has(branch)) throw stop(`A branch called '${branch}' already exists. Give the new branch another name`);
  let backupBranch = null;
  if (backup) {
    const name = `backup/${targetName}_${stamp()}`;
    for (let n = 1; !backupBranch; n++) if (!there.has(n > 1 ? `${name}_${n}` : name)) backupBranch = n > 1 ? `${name}_${n}` : name;
  }
  const moved = there.has(targetName) && there.get(targetName) !== into;
  if (moved) { target.fetched = 0; await refresh(target); }

  if (source.dir !== target.dir) await copyFiles(source, from, target, [...new Set(put.filter(([, f]) => f.type === 'blob').map(([, f]) => f.id))]);

  // The commit is put together in an index of our own, so the one in the folder stays as it is.
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'selective-merge-'));
  let commit;
  try {
    const own = { env: { GIT_INDEX_FILE: path.join(scratch, 'index') } };
    const index = ['core.ignoreCase=false', 'core.splitIndex=false', 'core.fsmonitor=false', 'index.sparse=false'].flatMap(x => ['-c', x]);
    await git(target.dir, [...index, 'read-tree', into], own);
    const none = '0'.repeat(into.length);
    const entries = [...gone.map(f => `0 ${none}\t${f}\0`), ...put.map(([f, { mode, id }]) => `${mode} ${id}\t${f}\0`)];
    await git(target.dir, [...index, 'update-index', '-z', '--index-info'], { ...own, input: entries.join('') });
    const tree = await line(target.dir, [...index, 'write-tree', '--missing-ok'], own);
    const signed = await line(target.dir, ['config', '--type=bool', '--default', 'false', '--get', 'commit.gpgSign']) === 'true';
    commit = await line(target.dir, ['commit-tree', tree, '-p', into, ...(signed ? ['-S'] : []), '-F', '-'], { input: message });
  } catch (e) {
    throw stop(e.message);
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }

  // A pull request must never miss a file that was picked, or carry one that wasn't.
  const changed = (await text(target.dir, ['diff-tree', '-r', '-z', '--name-only', '--no-commit-id', '--no-renames', commit])).split('\0').filter(Boolean);
  const different = f => { const a = theirs.get(f), b = ours.get(f); return !a || !b || a.id !== b.id || a.mode !== b.mode; };
  const expected = [...new Set(picked)].filter(different);
  if (!expected.length) throw stop('These files are already the same on both branches');
  if (changed.length !== expected.length || expected.some(f => !changed.includes(f))) throw stop('The commit did not match the files you picked');

  const refs = [...(backupBranch ? [[moved ? there.get(targetName) : into, backupBranch]] : []), [commit, branch]];
  let said = '';
  if (target.remote) {
    // "force-with-lease" with nothing after the colon means: only if there is no such branch yet.
    await git(target.dir, ['push', ...refs.map(([, name]) => `--force-with-lease=refs/heads/${name}:`), target.remote,
      ...refs.map(([id, name]) => `${id}:refs/heads/${name}`)], { seconds: 1800, said: words => { said = words; } })
      .catch(e => { throw new Error(`The branch could not be pushed: ${e.message}`); });
  } else {
    await git(target.dir, ['update-ref', '--stdin'], { input: refs.map(([id, name]) => `create refs/heads/${name} ${id}\n`).join('') });
  }

  const host = target.host;
  const onHost = u => { try { return new URL(u).hostname === host.title; } catch { return false; } };
  const offered = host && (withoutSecrets(said).match(/https?:\/\/\S+/g) || []).find(u => /pull|merge_request|compare/.test(u) && onHost(u));
  return { commit, backupBranch, moved, count: changed.length, url: (host && host.propose(branch, targetName)) || offered || null };
}

module.exports = { open, reposIn, hostOf, refresh, branches, commitOf, files, bring, read, log, together, lineCounts, lineDiff, publish, withoutSecrets };
