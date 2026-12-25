<p align="center">
  <img src="images/create-pr.png" width="960" alt="The Create PR step. One file is released from uat to master. The page shows a new connection from cart to user, a new route, a payment change that stays behind, and the two changes that the file carries.">
</p>

<h1 align="center">Selective Merge Tool</h1>

<p align="center"><b>Release only the files you choose, and see what that does to your system.</b></p>

<p align="center"><sub>GitHub or any other Git host · No token, no account, no AI · Runs on your machine</sub></p>

Some files should never reach production: deployment settings, half-finished work, someone else's feature. A normal merge takes everything. This tool takes the files you pick, shows you what they bring along and what they leave behind, and pushes them as one new branch, ready for a pull request.

## Start

```bash
git clone https://github.com/balkars/selective-merge-tool.git
cd selective-merge-tool
npm install
npm start -- --open
```

On Windows, double-click `start.cmd` instead. You need Node.js 18, Git 2.31 and Python 3.9, or newer.

## Use

1. **Choose a repository:** a folder on your computer, or an address on GitHub, GitLab, Bitbucket, AWS CodeCommit, Azure DevOps or your own server. It signs in the way your own `git fetch` does.
2. **Branches:** where the files come from, and where they go.
3. **Folders and diff:** pick folders, compare side by side, and untick what should stay behind.
4. **Create PR:** see the three checks below, then push. One click opens the pull request page of your host with both branches filled in.

The two branches can also be in two repositories, even on different hosts.

## Before you push

### What this changes in the system

New connections between services, changed copies, CPUs and memory, new routes and new tables, each with its file and line. It also shows what stays behind, such as a table that your code already uses but whose migration you didn't pick.

**See it on the map** opens the release in [Topdown](https://github.com/balkars/skills): your whole system, with the changed services and new connections lit up.

<img src="images/map.png" width="960" alt="A map of the shop with every service as a building. Cart is lit up in green, with a green arrow to user: the new connection.">

### What else would ship?

A file is released whole, with every change in it. This lists those changes, who made them, and which are only partly in your selection. It warns you when your version would undo a fix that only production has.

### Did you forget a file?

If your files need something that you didn't pick, this names the file and the line that needs it, and adds it with one click. For Python, JavaScript and TypeScript.

## Your work stays safe

- It ships exactly the files you reviewed, even when someone pushes in the meantime.
- It never overwrites a branch, and it only adds new ones. You can have it back up the target branch too.
- Your files, your staged changes and the branch you are on stay as they are.
- Your code stays on your computer. Real passwords from `.env` files are blanked on the map.
- Only your computer can open the tool. Set `HOST=0.0.0.0` only on a network you trust, because it has no login and pushes as you.

## From the command line

The same checks for a script or a pipeline. They exit with 1 when something would break.

```bash
# files or folders, taken whole from uat
python checks/gitcheck.py --into production --from uat --files src/pay src/tax.py

# commits, as if you cherry-picked them
python checks/gitcheck.py --into release/1.2 --from main --commits 4f2c1aa 9be0d13
```

`--commits` needs Git 2.42. Run the tests with `npm test`.

## License

[Apache 2.0](LICENSE). `topdown/` is a copy of [Topdown](https://github.com/balkars/skills), with a few changes for this tool, under [MIT](topdown/LICENSE.txt). The pictures show [Robot Shop](https://github.com/instana/robot-shop) by Instana, under Apache 2.0.
