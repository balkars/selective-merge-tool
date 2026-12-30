# API reference

The backend (`server.js`) listens on `PORT`, or 3000 if it isn't set. It calls
the Azure DevOps REST API with the credentials saved in `.env`. All routes
return JSON.

Unless noted, a failed request returns status 500 with `{ "error": "..." }`.

## Settings

### `GET /api/settings`
Returns the saved connection. The token itself is never returned.

| Field | Meaning |
|---|---|
| `org` | Azure DevOps organization URL |
| `project` | Project name |
| `repo` | Repository name |
| `patMasked` | The token's last 4 characters, padded with dots |
| `hasCredentials` | `true` when all four values are set |

### `POST /api/settings`
Saves the connection to `.env` and applies it to the running process.
Other lines in the `KEY=value` form are kept.

Body: `org`, `project`, `repo`, `pat`. Returns `{ "ok": true }`.

### `POST /api/test-connection`
Tries the credentials in the body without saving them. Takes the same body as
`POST /api/settings`.

- Success: `{ "ok": true, "message": "Connected ..." }`
- Failure: status 400 with `{ "ok": false, "error": "..." }`. Statuses 302, 401,
  403 and 404 from Azure DevOps each have their own message.

## Branches and files

### `GET /api/branches`
Lists branches. The first 15 include details of their latest commit. The rest
have `when` set to `?`.

| Field | Meaning |
|---|---|
| `name` | Branch name, without `refs/heads/` |
| `commit`, `commitId` | Short and full commit ID |
| `author` | Author of the latest commit |
| `when` | Relative time, such as `3h ago` |
| `stale` | `true` when the latest commit is over 30 days old |

### `GET /api/branch-commits`
Lists the latest commits on one branch.

| Query | Default | Meaning |
|---|---|---|
| `branch` | `source-branch` | Branch to read |
| `top` | `8` | Number of commits, at most 50 |

Each commit has `id`, `shortId`, `message` (first line only), `author` and
`date`.

### `GET /api/tree`
Returns the full folder tree of a branch. Query: `branch`.

Each node has `name` and `type` (`folder` or `file`). Folders also have
`children`, and `count` when they hold files. The top-level names `deploy`,
`infra`, `env` and `.github` are marked `protected`.

## Comparing branches

These routes take `source` (default `source-branch`) and `target` (default
`target-branch`).

### `GET /api/diff`
Lists files that differ between the two branches. It asks Azure DevOps for up to
500 changes. The optional `folders` query is a comma-separated list of folders
to keep.

Each file has `id`, `path`, `selected` and `change`, which is `add`, `mod` or
`del`. Renames are reported as `mod`. `add` and `del` line counts are always 0
here. Use `/api/file-diff` for real counts.

### `GET /api/commit-log`
Lists commits on `source` that are not on `target`, with the files each one
changed. Accepts `folders`, as above.

| Field | Meaning |
|---|---|
| `commits` | At most 50 commits, each with its `files` |
| `commonCommit` | The commit where the branches split, or `null` |
| `divergenceDate` | Date of that commit, or `null` |
| `aheadCount`, `behindCount` | Commits only on source, and only on target |
| `totalCommits` | Commits found, up to 200 |
| `truncated` | `true` when more than 50 were found |

### `GET /api/file-diff`
Returns the line-by-line diff of one file.

| Query | Meaning |
|---|---|
| `path` | File path, without a leading slash |
| `change` | `add`, `mod` (default) or `del` |

Returns `diffLines`, the `add` and `del` line counts, and `commit`, the latest
commit that touched the file. For a deleted file, `commit` comes from `target`.

## Pull requests

### `GET /api/reviewers`
Lists members of the project's first team. If they can't be loaded, it still
returns status 200, with an empty list and a `warning`.

### `POST /api/create-pr`
Creates a branch from `target`, copies the chosen files from `source` onto it in
one commit, and opens a pull request.

| Body field | Meaning |
|---|---|
| `source`, `target` | Branch to copy from, and branch to merge into |
| `workingBranch` | Name of the new branch |
| `files` | List of `{ path, change }` |
| `prTitle`, `prDesc` | Pull request title and description |
| `reviewers` | Optional list of `{ id }` |

Returns `ok`, `prId`, `prUrl`, `workingBranch` and `filesCount`. A file whose
content can't be fetched is skipped, so compare `filesCount` with the number of
files you sent.
