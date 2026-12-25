# Selective Merge Tool

> Move **only the files and folders you choose** from one Azure DevOps branch into another — instead of merging everything.

A focused web tool for **selective, file-level promotion between branches** (e.g. `UAT → PRODUCTION`). Pick the folders you want, review a side-by-side diff of exactly what differs, then it creates a working branch, pushes the selected files in a single commit, and opens a Pull Request — all against the live Azure DevOps REST API.

No AI, no surprises: it's **deterministic code** that talks only to Azure DevOps over HTTPS.



---

## Why

Some branches always carry files you _never_ want to promote — deployment manifests, environment config, infra. A normal merge drags everything along, so teams fall back to keeping two local checkouts and **hand-copying folders** between them.

This tool replaces that manual copy-paste workflow with a guided, reviewable, auditable process.

---

## Features

- **Folder-scoped diffs** — choose which top-level folders to consider; everything else is ignored.
- **True side-by-side review** — see every file that differs between the branches, line by line, before anything is pushed.
- **Cherry-pick at the file level** — uncheck any file to leave it out of the Pull Request.
- **What else would ship?** — a file brings every change in it, not only yours. The tool lists the changes your files carry, which are only partly included, and which fixes on the target they would undo. [How it works](#what-else-would-ship)
- **Did you forget a file?** — before the PR is raised, the tool checks that the files you picked will work on the target branch, names any file you left behind, and adds it with one click. [What it checks](#did-you-forget-a-file)
- **Commit attribution** — each file shows the last commit that touched it on the source branch. Hover for the message/author/date, click to **open the commit in Azure DevOps** and verify the change at the source.
- **One-commit PR** — creates a fresh working branch off the target tip, pushes the selected files in a single commit, and opens a PR with your chosen title, description, and reviewers.
- **Protected folders** — deployment/infra/env-type paths are excluded from selection by default so environment config isn't promoted by accident.
- **In-app Wiki** — run and usage instructions are built into the UI.
- **Read-only until the end** — nothing is written to your repo until you explicitly create the PR. It never force-pushes and never touches the target branch directly.

---

## How it works

```
Branches  →  Folders  →  Diff  →  Create PR  →  Success
```

1. **Branches** — pick the source (merge _from_) and target (merge _into_) branches, and name the working branch.
2. **Folders** — select which folders to include; only changes inside them are considered.
3. **Diff** — review a side-by-side diff (left = target/current, right = source/incoming). Uncheck files to exclude them.
4. **Create PR** — see what else would ship and whether a file was forgotten, then set title, description, and reviewers. The tool creates the working branch, pushes the selected files in one commit, and opens the PR.
5. **Success** — links straight to the new Pull Request.



---

## What else would ship?

A file is released whole. If a colleague changed the same file, their work ships with yours, finished or not. If someone fixed the file directly on production, your version replaces their fix. Tests rarely notice either one, because the code still runs.

When you open **Create PR**, the tool reads the Git history and shows:

- **Every change your files carry**: its title, pull request number, who made it and when.
- **Which changes are only partly included**, such as "1 of 4 files". That is someone else's work riding along, or a file of yours that you forgot. One click adds the rest.
- **Changes that only the target has** and that this PR would undo.

What an earlier partial release already took is not listed again, and a fix that was made on both branches is not reported as undone.

It works for every language, because it reads history and not code. It only advises: it never adds or removes anything by itself.

**Good to know**

- A change is a merged pull request, or a single commit when there was none. It recognises how Azure DevOps, GitHub, GitLab and Bitbucket write merges.
- If a whole branch was squashed into one commit, it can only show that one commit.
- It needs **Git 2.31** and **Python 3.9** or newer on the computer that runs the tool. Without them, the panel says it couldn't check and everything else works.
- It keeps a copy of the history (commit messages and file names) in `.cache/` in this folder, and downloads single files only when it has to compare two fixes. Delete the folder whenever you like.

The check is in [`checks/ships.py`](checks/ships.py).

---

## Did you forget a file?

Picking files by hand has one big risk: the code you promote needs a file you didn't pick. It looks fine in the diff and breaks on the target branch.

When you open **Create PR**, the tool works out what the target branch will look like after the merge and looks for:

| It finds | Example |
| --- | --- |
| Something your files use that only the source branch has | `pay.py` calls `rate()`, but the new `tax.py` isn't selected |
| Something your selection removes that other files still use | You promote a rename in `util.ts`, but `report.ts` still uses the old name |
| Django migrations that must run first | `0103` is selected, `0102` is not |
| New settings | The code now reads `TAX_API_URL`, and no config file mentions it |
| New database migrations that aren't in the PR | Listed so you can decide |

For the first three it lists the files to add, with the line that needs each one, including files that those files need. It never adds anything by itself, and you can always raise the PR anyway.

**What it doesn't do**

- It reads Python, JavaScript and TypeScript (with Vue and Svelte). Other languages, such as C# and SQL, are listed as not checked.
- It follows imports. It doesn't run the code or judge its logic, and it misses names that are only put together at runtime. Still test the PR.

It needs **Python 3.9 or newer** on the computer that runs the tool, with nothing to install. Without it, the panel says it couldn't check and everything else works. The code is read in memory and goes nowhere else, and the check skips real `.env` files.

### On any Git repository

Both checks run on any Git repository, from the command line:

```bash
# files or folders, taken whole from uat
python checks/gitcheck.py --into production --from uat --files src/pay src/tax.py

# commits, as if you cherry-picked them
python checks/gitcheck.py --into release/1.2 --from main --commits 4f2c1aa 9be0d13

# a branch that already has the changes
python checks/gitcheck.py --into release/1.2 --from main --result hotfix-refund
```

Add `--repo` for a repository in another folder and `--json` for other programs. It exits with 1 when something would break and 2 when it can't tell, so it can stop a pipeline. It changes nothing in the repository and uses no network. `--commits` needs Git 2.40 or newer.

The check is in [`checks/forgotten.py`](checks/forgotten.py). Run its tests with `npm test`.

---

## Tech stack

| Layer    | What                                                                 |
| -------- | -------------------------------------------------------------------- |
| Backend  | Node.js + Express — proxies the Azure DevOps REST API (`axios`)      |
| Diffing  | [`diff`](https://www.npmjs.com/package/diff) (`structuredPatch`)     |
| File check | Python standard library, started by the server when needed           |
| Frontend | React 18 + Babel Standalone (in-browser, no build step)              |
| Config   | `dotenv` — credentials stored in a local `.env`                      |

There is **no build pipeline** — JSX is compiled in the browser by Babel Standalone, which keeps the project trivial to run and hack on.

---

## Getting started

### Prerequisites

- **Node.js** (16+ recommended)
- **Python** 3.9+ and **Git** 2.31+ (optional, for the checks on [what else would ship](#what-else-would-ship) and [forgotten files](#did-you-forget-a-file))
- An **Azure DevOps Personal Access Token (PAT)** with:
  - **Code** → Read & Write
  - **Pull Request** → Read & Write

### Install & run

```bash
git clone <your-repo-url>
cd repo
npm install

# start the server
npm start
# or, with auto-reload during development:
npm run dev
```

Then open **http://localhost:3000**.

The default port is `3000`; override it with the `PORT` environment variable.

The tool only answers on your own computer, because it has no login and acts with your access token. To share it on a network you trust, set `HOST=0.0.0.0`.

### Connect

On first run you'll be prompted for your connection details (later editable via **Settings**):

| Field             | Value                                                              |
| ----------------- | ----------------------------------------------------------------- |
| Organization URL  | `https://dev.azure.com/<org>` &nbsp;_(do **not** include project)_ |
| Project           | Your Azure DevOps project name                                    |
| Repository        | The Git repository name                                           |
| Personal Access Token | A PAT with the scopes listed above                            |

Click **Test connection**, then **Save**. Credentials are written to a local `.env` file and are never sent anywhere except the Azure DevOps REST API.

---

## Configuration

Settings are persisted to `.env` in the project root:

```env
AZURE_ORG_URL=https://dev.azure.com/your-org
AZURE_PROJECT=YourProject
AZURE_REPO=YourRepo
AZURE_PAT=your-personal-access-token
PORT=3000
```

>  Use [`.env.example`](.env.example) as a template.


## License

Licensed under the **Apache License 2.0** — see [`LICENSE`](LICENSE).

```
Copyright 2026 Balkar Singh

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
```
