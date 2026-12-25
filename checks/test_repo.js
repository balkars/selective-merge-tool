// node checks/test_repo.js — the Git part, on real repositories made for the test
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');

const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'merge tool ')));
process.on('exit', () => fs.rmSync(root, { recursive: true, force: true }));
Object.assign(process.env, {
  GIT_CONFIG_GLOBAL: path.join(root, 'gitconfig'), GIT_CONFIG_NOSYSTEM: '1',
});
fs.writeFileSync(process.env.GIT_CONFIG_GLOBAL, '[user]\n\tname = Someone\n\temail = someone@example.com\n[init]\n\tdefaultBranch = main\n[protocol "file"]\n\tallow = always\n');
const repo = require('../repo'); // after the settings above, because it hands them on to Git

const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', env: process.env, stdio: ['ignore', 'pipe', 'pipe'] }).trim();
const write = (dir, files) => {
  for (const [name, content] of Object.entries(files)) {
    const file = path.join(dir, name);
    if (content === null) { fs.rmSync(file); continue; }
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, content);
  }
};
const save = (dir, message, files) => { write(dir, files); git(dir, 'add', '-A'); git(dir, 'commit', '-q', '-m', message); };
const image = Buffer.from([0x89, 0x50, 0, 1, 2, 0xff, 0xfe, 13, 10]);

let count = 0;
/** A repository with the branches uat and production. */
function make() {
  const dir = path.join(root, `project ${++count}`);
  fs.mkdirSync(dir);
  git(dir, 'init', '-q', '-b', 'production');
  save(dir, 'Start', { 'src/pay.py': 'def pay():\n    return 1\n', 'src/old.py': 'x = 1\n', 'src/run.sh': 'echo 1\n', 'README.md': 'hello\n', 'deploy/prod.yml': 'a: 1\n' });
  git(dir, 'checkout', '-q', '-b', 'uat');
  save(dir, 'New tax', { 'src/pay.py': 'import tax\ndef pay():\n    return tax.rate()\n', 'src/[id] é.py': 'y = 2\n', 'src/logo.png': image, 'src/bom.cs': '\ufeffclass A {}\r\n', 'src/old.py': null, 'README.md': 'hello you\n' });
  fs.chmodSync(path.join(dir, 'src/run.sh'), 0o755);
  git(dir, 'update-index', '--chmod=+x', 'src/run.sh');
  git(dir, 'commit', '-q', '-m', 'Make it runnable');
  return dir;
}
/** The same, pushed to a server (a bare repository). */
function hosted() {
  const dir = make(), server = path.join(root, `server ${count}.git`);
  git(dir, 'clone', '-q', '--bare', dir, server);
  git(server, 'config', 'uploadpack.allowFilter', 'true');
  git(server, 'config', 'uploadpack.allowAnySHA1InWant', 'true');
  git(dir, 'remote', 'add', 'origin', server);
  git(dir, 'fetch', '-q', 'origin');
  return { dir, server };
}
const plan = async (r, more = {}) => ({
  source: r, target: r, from: await repo.commitOf(r, 'uat'), into: await repo.commitOf(r, 'production'), targetName: 'production',
  picked: ['src/pay.py', 'src/logo.png', 'src/bom.cs', 'src/[id] é.py', 'src/old.py', 'src/run.sh'],
  branch: 'merge/one', message: 'Tax\n\nBody # not a comment\n', backup: true, ...more,
});
const tree = (dir, commit) => new Map(git(dir, '-c', 'core.quotePath=false', 'ls-tree', '-r', commit).split('\n').map(l => l.split('\t').reverse()));

function rightCommit(dir, commit) {
  const got = tree(dir, commit), uat = tree(dir, 'uat'), production = tree(dir, 'production');
  for (const f of ['src/pay.py', 'src/logo.png', 'src/bom.cs', 'src/[id] é.py', 'src/run.sh']) assert.equal(got.get(f), uat.get(f), f);
  assert.match(got.get('src/run.sh'), /^100755/);
  assert.equal(got.has('src/old.py'), false);
  assert.equal(got.get('README.md'), production.get('README.md'), 'a file that was not picked');
  assert.equal(got.size, 7);
  assert.equal(git(dir, 'log', '-1', '--format=%P|%an|%B', commit), `${git(dir, 'rev-parse', 'production')}|Someone|Tax\n\nBody # not a comment`);
}

test('a folder without a server: makes the branch, and leaves your work alone', async () => {
  const dir = make();
  write(dir, { 'src/pay.py': 'half done\n', 'staged.txt': 'staged\n' });
  git(dir, 'add', 'staged.txt');
  const before = [git(dir, 'status', '--porcelain=v1', '-b'), git(dir, 'rev-parse', 'HEAD', 'uat', 'production')];
  const r = await repo.open(`"${dir}"`); // Windows copies paths with quotes
  assert.deepEqual([r.remote, r.host, r.name], [null, null, path.basename(dir)]);
  assert.deepEqual((await repo.branches(r)).map(b => b.name).sort(), ['production', 'uat']);
  const done = await repo.publish(await plan(r));
  rightCommit(dir, 'merge/one');
  assert.deepEqual([done.count, done.moved, done.url, done.commit], [6, false, null, git(dir, 'rev-parse', 'merge/one')]);
  assert.equal(git(dir, 'rev-parse', done.backupBranch), git(dir, 'rev-parse', 'production'));
  assert.deepEqual([git(dir, 'status', '--porcelain=v1', '-b'), git(dir, 'rev-parse', 'HEAD', 'uat', 'production')], before);
  await assert.rejects(repo.publish(await plan(r)), /Nothing was created. A branch called 'merge\/one' already exists/);
  assert.match((await repo.publish(await plan(r, { branch: 'merge/two' }))).backupBranch, /_2$/);
});

test('a folder with a server: pushes only the new branches', async () => {
  const { dir, server } = hosted();
  const r = await repo.open(dir);
  const done = await repo.publish(await plan(r));
  rightCommit(server, 'merge/one');
  assert.equal(git(server, 'rev-parse', done.backupBranch), git(server, 'rev-parse', 'production'));
  assert.equal(git(dir, 'branch', '--list', 'merge/*', 'backup/*'), '');
  git(dir, 'fsck', '--connectivity-only');
});

test('what is only on this computer is offered as a source', async () => {
  const { dir, server } = hosted();
  save(dir, 'Not pushed', { 'src/new.py': 'z = 1\n' });
  git(dir, 'branch', 'mine');
  git(dir, 'branch', '-f', 'production', 'production'); // the same as on the server
  const r = await repo.open(dir), names = (await repo.branches(r)).map(b => b.name);
  assert.deepEqual(names.sort(), ['mine (local)', 'production', 'uat', 'uat (local)']);
  assert.equal(await repo.commitOf(r, 'uat (local)'), git(dir, 'rev-parse', 'uat'));
  assert.notEqual(await repo.commitOf(r, 'uat'), git(dir, 'rev-parse', 'uat'));
  await assert.rejects(repo.commitOf(r, 'nowhere'), /no branch 'nowhere'/);

  git(server, 'branch', '-D', 'uat');
  await repo.refresh(r);
  assert.deepEqual((await repo.branches(r)).map(b => b.name).sort(), ['mine (local)', 'production', 'uat (local)'], 'deleted on the server');
  assert.ok(git(dir, 'rev-parse', 'origin/uat'), 'nothing is pruned in your clone');
});

test('an address: works from a partial copy, and pushes back', async () => {
  const { server } = hosted();
  const r = await repo.open(`file://${server}`);
  try {
    assert.equal(r.partial, true);
    const { from, into } = await plan(r);
    const files = await repo.files(r, from);
    assert.deepEqual([...(await repo.read(r, from, [files.get('src/logo.png').id])).values()][0], image);
    assert.deepEqual((await repo.lineCounts(r.dir, into, from, ['src'])).get('src/pay.py'), [2, 1]);
    rightCommit(server, (await repo.publish(await plan(r))).commit);
    git(server, 'update-ref', 'refs/heads/later', 'uat');
    r.fetched = 0;
    await Promise.all([repo.refresh(r), repo.refresh(r)]);
    assert.ok((await repo.branches(r)).some(b => b.name === 'later'));
  } finally { fs.rmSync(r.dir, { recursive: true, force: true }); }
});

test('from one repository into another that shares nothing with it', async () => {
  const a = make(), { dir: b, server } = hosted();
  git(a, 'checkout', '-q', '--orphan', 'fresh');
  save(a, 'Unrelated', { 'src/pay.py': 'other = 1\n', 'src/only.bin': image });
  const [s, t] = [await repo.open(a), await repo.open(b)];
  const { dir } = await repo.together(s, t);
  try {
    const from = await repo.commitOf(s, 'fresh'), into = await repo.commitOf(t, 'production');
    assert.match((await repo.lineDiff(dir, into, from, 'src/pay.py')).lines.map(l => l.code || '').join('\n'), /other = 1/);
    const done = await repo.publish({ source: s, target: t, from, into, targetName: 'production', picked: ['src/pay.py', 'src/only.bin'], branch: 'merge/x', message: 'X', backup: false });
    assert.equal(done.backupBranch, null);
    assert.equal(git(server, 'show', 'merge/x:src/pay.py'), 'other = 1');
    git(server, 'fsck', '--connectivity-only');
    save(a, 'Big', { 'big.bin': 'version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 1\n' });
    await assert.rejects(repo.publish({ source: s, target: t, from: await repo.commitOf(s, 'fresh'), into, targetName: 'production', picked: ['big.bin'], branch: 'merge/y', message: 'Y', backup: false }), /Git LFS/);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('someone pushes to the target while you review', async () => {
  const { dir, server } = hosted();
  const r = await repo.open(dir), p = await plan(r);
  const other = path.join(root, `other ${count}`);
  git(root, 'clone', '-q', '-b', 'production', server, other);
  save(other, 'Hotfix', { 'hotfix.txt': '1\n' });
  git(other, 'push', '-q', 'origin', 'production');
  const done = await repo.publish(p);
  assert.equal(done.moved, true);
  assert.equal(git(server, 'rev-parse', done.backupBranch), git(server, 'rev-parse', 'production'), 'the backup is what is there now');
  assert.equal(git(server, 'rev-parse', `${done.commit}^`), p.into, 'the new branch starts from what was reviewed');
});

test('it stops before creating anything when something is wrong', async () => {
  const { dir, server } = hosted();
  const r = await repo.open(dir), before = git(server, 'for-each-ref');
  await assert.rejects(repo.publish(await plan(r, { picked: ['src/pay.py', 'nope.py'] })), /Nothing was created. 1 of 2 files are on neither branch: nope.py/);
  await assert.rejects(repo.publish(await plan(r, { picked: ['deploy/prod.yml'] })), /already the same/);
  await assert.rejects(repo.publish(await plan(r, { branch: 'a..b' })), /can't be a branch name/);
  await assert.rejects(repo.publish(await plan(r, { branch: '--force' })), /can't be a branch name/);
  await assert.rejects(repo.publish(await plan(r, { branch: 'uat' })), /already exists/);
  assert.equal(git(server, 'for-each-ref'), before);
  fs.writeFileSync(path.join(server, 'hooks', 'pre-receive'), '#!/bin/sh\necho "Branch names need a ticket number"\nexit 1\n', { mode: 0o755 });
  await assert.rejects(repo.publish(await plan(r)), /could not be pushed: pre-receive hook declined. Branch names need a ticket number/);
  assert.equal(git(server, 'for-each-ref'), before);
});

test('what can be opened, and what it says when it can\'t', async () => {
  const dir = make(), parent = path.dirname(dir);
  assert.equal((await repo.open(path.join(dir, 'src'))).dir, dir, 'a folder inside a repository');
  await assert.rejects(repo.open(parent), e => /Choose one/.test(e.message) && e.inside.includes(dir));
  await assert.rejects(repo.open(path.join(root, 'nothing')), /There is no folder/);
  await assert.rejects(repo.open(path.join(dir, 'README.md')), /is a file/);
  await assert.rejects(repo.open('  '), /Enter a folder/);
  await assert.rejects(repo.open('https://me:secret@github.com/a/b.git'), e => /Leave the password/.test(e.message) && !/secret/.test(e.message));
  await assert.rejects(repo.open('ext::sh -c touch% /tmp/x'), /There is no folder/);
  await assert.rejects(repo.open('--upload-pack=touch /tmp/x'), /There is no folder/);
  await assert.rejects(repo.open(`file://${root}/none.git`), /not appear to be a git repository|does not exist/);
  assert.equal(repo.withoutSecrets("fatal: 'https://me:secret@host/a.git/'"), "fatal: 'https://host/a.git/'");
});

test('binary files, permissions and single files with odd names', async () => {
  const dir = make(), r = await repo.open(dir);
  const [from, into] = [await repo.commitOf(r, 'uat'), await repo.commitOf(r, 'production')];
  assert.match((await repo.lineDiff(dir, into, from, 'src/logo.png')).note, /binary/);
  assert.match((await repo.lineDiff(dir, into, from, 'src/run.sh')).note, /permissions/);
  assert.deepEqual((await repo.lineDiff(dir, into, from, 'src/[id] é.py')).lines.map(l => [l.type, l.la, l.lb, l.code]).slice(1), [['add', null, 1, 'y = 2']]);
  assert.deepEqual((await repo.log(r, from, { file: 'src/[id] é.py' })).map(c => c.message), ['New tax']);
  assert.deepEqual((await repo.log(r, from, { top: 5 })).map(c => c.message), ['Make it runnable', 'New tax', 'Start']);
});

test('links for every host', () => {
  const link = address => { const h = repo.hostOf(address); return h && [h.title, h.name, h.propose('merge/a b', 'prod')]; };
  const github = ['GitHub', 'you/app', 'https://github.com/you/app/compare/prod...merge/a%20b?expand=1'];
  for (const a of ['https://github.com/you/app.git', 'https://me@github.com/you/app', 'git@github.com:you/app.git', 'ssh://git@github.com:22/you/app.git', 'git@github-work:you/app.git']) assert.deepEqual(link(a), github, a);
  assert.deepEqual(link('git@gitlab.company.com:team/sub/app.git'), ['GitLab', 'team/sub/app', 'https://gitlab.company.com/team/sub/app/-/merge_requests/new?merge_request%5Bsource_branch%5D=merge%2Fa%20b&merge_request%5Btarget_branch%5D=prod']);
  assert.equal(link('git@bitbucket.org:you/app.git')[2], 'https://bitbucket.org/you/app/pull-requests/new?source=merge%2Fa%20b&dest=prod');
  const azure = ['Azure DevOps', 'My App', 'https://dev.azure.com/org/My%20Project/_git/My%20App/pullrequestcreate?sourceRef=merge%2Fa%20b&targetRef=prod'];
  for (const a of ['https://org@dev.azure.com/org/My%20Project/_git/My%20App', 'git@ssh.dev.azure.com:v3/org/My%20Project/My%20App', 'https://org.visualstudio.com/DefaultCollection/My%20Project/_git/My%20App']) assert.deepEqual(link(a), azure, a);
  const aws = ['AWS CodeCommit', 'app', 'https://eu-west-1.console.aws.amazon.com/codesuite/codecommit/repositories/app/pull-requests/new/refs/heads/prod/.../refs/heads/merge/a b?region=eu-west-1'];
  for (const a of ['https://git-codecommit.eu-west-1.amazonaws.com/v1/repos/app', 'ssh://KEY@git-codecommit.eu-west-1.amazonaws.com/v1/repos/app', 'codecommit::eu-west-1://profile@app']) assert.deepEqual(link(a), aws, a);
  assert.deepEqual(link('https://git.example.com/a/b.git'), ['git.example.com', 'a/b', null]);
  for (const a of ['', '/srv/git/app.git', 'D:\\code\\app', 'C:/code/app', '../app', 'file:///srv/app.git']) assert.equal(link(a), null, a);
});
