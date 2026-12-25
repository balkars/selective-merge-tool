// ============================================
// In-app Wiki / Help — how to run & use the tool
// ============================================
const { useState: useHelpState } = window.React;

const HELP_SECTIONS = [
  { id: "overview",  label: "Overview" },
  { id: "run",       label: "Running the app" },
  { id: "connect",   label: "Choosing a repository" },
  { id: "workflow",  label: "The merge workflow" },
  { id: "system",    label: "What changes in the system" },
  { id: "ships",     label: "What else would ship" },
  { id: "forgotten", label: "Forgotten files" },
  { id: "verify",    label: "Verifying changes" },
  { id: "notes",     label: "Notes & safety" },
];

function CodeBlock({ children }) {
  return (
    <pre style={{
      margin: "8px 0 0", padding: "10px 12px",
      background: "var(--surface)", border: "1px solid var(--hairline)",
      borderRadius: "var(--r-md)", overflowX: "auto",
      fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink)",
      lineHeight: 1.6, whiteSpace: "pre",
    }}>{children}</pre>
  );
}

function Kbd({ children }) {
  return (
    <span className="mono" style={{
      padding: "1px 6px", borderRadius: 5,
      background: "var(--surface-3)", border: "1px solid var(--hairline-strong)",
      fontSize: 12, color: "var(--blue)",
    }}>{children}</span>
  );
}

function HelpSection({ title, children }) {
  return (
    <section style={{ marginBottom: 28 }}>
      <h2 style={{
        fontSize: 15, fontWeight: 600, color: "var(--ink)",
        margin: "0 0 10px", display: "flex", alignItems: "center", gap: 8,
      }}>{title}</h2>
      <div style={{ fontSize: 13, color: "var(--ink-2)", lineHeight: 1.7 }}>
        {children}
      </div>
    </section>
  );
}

function Step({ n, children }) {
  return (
    <div style={{ display: "flex", gap: 10, marginBottom: 8 }}>
      <div style={{
        flexShrink: 0, width: 20, height: 20, borderRadius: "50%",
        background: "var(--blue-soft)", color: "var(--blue)",
        display: "flex", alignItems: "center", justifyContent: "center",
        fontSize: 11, fontWeight: 700,
      }}>{n}</div>
      <div style={{ paddingTop: 1 }}>{children}</div>
    </div>
  );
}

function HelpScreen({ onClose }) {
  const [active, setActive] = useHelpState("overview");

  const scrollTo = (id) => {
    setActive(id);
    const el = document.getElementById(`help-${id}`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div style={{
      width: "min(880px, 92vw)", maxHeight: "88vh",
      background: "var(--surface-2)", border: "1px solid var(--hairline-strong)",
      borderRadius: "var(--r-lg)", boxShadow: "0 24px 80px rgba(0,0,0,0.6)",
      display: "flex", flexDirection: "column", overflow: "hidden",
    }}>
      {/* Header */}
      <div style={{
        display: "flex", alignItems: "center", gap: 10,
        padding: "16px 20px", borderBottom: "1px solid var(--hairline)",
        background: "var(--surface-3)",
      }}>
        <Icon.Book size={18} style={{ color: "var(--blue)" }} />
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)" }}>
            Selective Merge Tool — Wiki
          </div>
          <div style={{ fontSize: 12, color: "var(--muted)" }}>
            How to run and use the tool
          </div>
        </div>
        <button className="btn btn-ghost btn-sm" onClick={onClose} style={{ height: 28 }}>
          <Icon.Plus size={14} style={{ transform: "rotate(45deg)" }} />
          Close
        </button>
      </div>

      <div style={{ display: "flex", flex: 1, minHeight: 0 }}>
        {/* Sidebar nav */}
        <div style={{
          width: 200, flexShrink: 0, padding: "14px 10px",
          borderRight: "1px solid var(--hairline)", background: "var(--surface)",
          overflowY: "auto",
        }}>
          {HELP_SECTIONS.map(s => (
            <div key={s.id}
              onClick={() => scrollTo(s.id)}
              style={{
                padding: "7px 12px", borderRadius: "var(--r-md)",
                fontSize: 13, cursor: "pointer", marginBottom: 2,
                color: active === s.id ? "var(--blue)" : "var(--ink-2)",
                background: active === s.id ? "var(--blue-soft)" : "transparent",
                fontWeight: active === s.id ? 600 : 400,
              }}>
              {s.label}
            </div>
          ))}
        </div>

        {/* Content */}
        <div style={{ flex: 1, overflowY: "auto", padding: "22px 28px" }}>
          <div id="help-overview">
            <HelpSection title="What this tool does">
              <p style={{ margin: "0 0 10px" }}>
                It lets you move <strong>only the files and folders you choose</strong> from one
                branch (<span className="mono" style={{ color: "var(--blue)" }}>source branch</span>) into
                another (<span className="mono" style={{ color: "var(--purple)" }}>target branch</span>),
                instead of merging everything.
              </p>
              <p style={{ margin: "0 0 10px" }}>
                This replaces the manual workflow of keeping two local checkouts and hand-copying
                folders. You pick folders, review a side-by-side diff of exactly what differs between
                the branches, then it pushes the selected files as one commit on a new branch, ready
                for a pull request into the target.
              </p>
              <p style={{ margin: 0 }}>
                It is <strong>deterministic code</strong>, with no AI. It only uses Git, so it works
                with every host: GitHub, GitLab, Bitbucket, AWS CodeCommit, Azure DevOps, your own
                server, or no server at all.
              </p>
            </HelpSection>
          </div>

          <div id="help-run">
            <HelpSection title="Running the app">
              <p style={{ margin: "0 0 10px" }}>You need <strong>Node.js</strong> and <strong>Git</strong> installed. From the project folder:</p>
              <Step n={1}>
                Install dependencies (first time only):
                <CodeBlock>npm install</CodeBlock>
              </Step>
              <Step n={2}>
                Start the server:
                <CodeBlock>{"npm start\n# or, for auto-reload during development:\nnpm run dev"}</CodeBlock>
              </Step>
              <Step n={3}>
                Open the app in your browser at <Kbd>http://localhost:3000</Kbd>
              </Step>
              <p style={{ margin: "10px 0 0", color: "var(--muted)" }}>
                The server runs Git on this computer and serves these pages. The default port is <span className="mono">3000</span>;
                override with a <span className="mono">PORT</span> environment variable.
              </p>
            </HelpSection>
          </div>

          <div id="help-connect">
            <HelpSection title="Choosing a repository">
              <p style={{ margin: "0 0 10px" }}>
                Enter one of these, or pick one that was found next to this tool. You can change it later
                with <span style={{ color: "var(--ink)" }}>Repository</span> at the top.
              </p>
              <ul style={{ margin: "0 0 10px", paddingLeft: 18 }}>
                <li><strong>A folder</strong> on this computer, such as <span className="mono">D:\\code\\my-app</span>. This is the fastest. It fetches from the host first, like <span className="mono">git fetch</span>.</li>
                <li><strong>A Git address</strong>, such as <span className="mono">https://github.com/you/my-app.git</span> or <span className="mono">git@gitlab.com:you/my-app.git</span>. The first time, it downloads the history into the <span className="mono">.cache</span> folder of this tool.</li>
              </ul>
              <p style={{ margin: "0 0 10px" }}>
                It signs in the way Git does on this computer, so there is no token to create. If Git can't
                sign in, run <span className="mono">git fetch</span> in that folder once in a terminal, and try again.
              </p>
              <p style={{ margin: 0 }}>
                The branch to merge into can also be in another repository, even on another host.
              </p>
            </HelpSection>
          </div>

          <div id="help-workflow">
            <HelpSection title="The merge workflow">
              <p style={{ margin: "0 0 12px" }}>The wizard has four steps:</p>
              <Step n={1}>
                <strong>Branches</strong> — choose the source (merge from) and target (merge into)
                branches, and name the working branch that will be created.
              </Step>
              <Step n={2}>
                <strong>Folders</strong> — pick which top-level folders to include. Only changes inside
                the selected folders are considered. Protected folders are excluded by default.
              </Step>
              <Step n={3}>
                <strong>Diff</strong> — review a side-by-side diff of every file that differs between
                the branches in those folders. Left is the target (current), right is the source
                (incoming). Uncheck any file to leave it out of the PR.
              </Step>
              <Step n={4}>
                <strong>Create PR</strong> — see what changes in the system, what else would ship and whether a file was forgotten, then set
                the title and description. The tool pushes the selected files as one commit on a new branch.
                The last screen links to your host's page for a new pull request, with both branches filled in.
                There you choose the reviewers.
              </Step>
            </HelpSection>
          </div>

          <div id="help-system">
            <HelpSection title="What this changes in the system">
              <p style={{ margin: "0 0 10px" }}>
                When you open <strong>Create PR</strong>, Topdown compares the target branch with and without your
                files. It lists new connections between services, changed copies, CPUs and memory, new routes and
                new tables, and what stays behind on the source branch.
              </p>
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                <li><strong>See it on the map</strong> opens your whole system, with the changed services and the new connections in green. Click a building to look inside, or press <Kbd>W</Kbd> to see how it is deployed.</li>
                <li>It reads Docker Compose, Kubernetes, Helm, Terraform and CloudFormation files, and the code of most languages.</li>
                <li>Do you already have a Topdown plan in <span className="mono">.topdown/plan.json</span>? Then it uses your names and parts.</li>
                <li>The map contains your code and stays on this computer. Real passwords from <span className="mono">.env</span> files are blanked.</li>
              </ul>
            </HelpSection>
          </div>

          <div id="help-ships">
            <HelpSection title="What else would ship?">
              <p style={{ margin: "0 0 10px" }}>
                A file is released whole, with every change in it. When you open <strong>Create PR</strong>,
                the tool reads the Git history and lists the changes your files carry, who made them, and
                which are only partly in the PR. It warns you when the PR would undo a change that only the
                target branch has.
              </p>
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                <li>It works for every language, because it reads history and not code.</li>
                <li>"1 of 4 files" means that the rest of that change stays behind. Open it to see which files, and add them if they are yours.</li>
                <li>It only advises. You can push the branch whatever it finds.</li>
                <li>It needs Python 3.9 or newer on the computer that runs the tool. Without it, the panel says it couldn't check.</li>
              </ul>
            </HelpSection>
          </div>

          <div id="help-forgotten">
            <HelpSection title="Did you forget a file?">
              <p style={{ margin: "0 0 10px" }}>
                When you open <strong>Create PR</strong>, the tool checks that the files you picked
                will work on the target branch. It lists files you left behind, with the line that
                needs each one, and <strong>Add</strong> puts them in the PR. It also points out new
                settings the code reads and new database migrations that aren't in the PR.
              </p>
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                <li>It reads Python, JavaScript and TypeScript. Other files, such as C# and SQL, are listed as not checked.</li>
                <li>It follows imports. It doesn't run the code or judge its logic, so still test the PR.</li>
                <li>It only advises. You can push the branch whatever it finds.</li>
                <li>It needs Python 3.9 or newer on the computer that runs the tool. Without it, the panel says it couldn't check.</li>
              </ul>
            </HelpSection>
          </div>

          <div id="help-verify">
            <HelpSection title="Verifying changes">
              <p style={{ margin: "0 0 10px" }}>
                In the Diff step, each file's header shows a <strong>commit badge</strong> (e.g.{" "}
                <span className="mono" style={{ color: "var(--blue)" }}>43c7044</span>). This is the
                most recent commit that touched that file on the source branch.
              </p>
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                <li><strong>Hover</strong> the badge to see the commit message, author, and date.</li>
                <li><strong>Click</strong> it to open that commit where the repository is hosted.</li>
              </ul>
            </HelpSection>
          </div>

          <div id="help-notes">
            <HelpSection title="Notes & safety">
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                <li>Nothing is pushed until the last button. Everything before it only reads.</li>
                <li>It never overwrites a branch and never touches the target branch. It only adds a new branch, and a backup branch if you want one.</li>
                <li>In a folder of yours, it leaves your files, your staged changes and the branch you are on as they are. The new commit ships exactly the files you reviewed.</li>
                <li>It stores no password or token. Older versions kept an Azure DevOps token in <span className="mono">.env</span>. Nothing reads it any more, so you can delete that line and revoke the token.</li>
                <li>Protected folders (deployment/infra/env-type paths) are excluded from selection by default so you don't accidentally promote environment config.</li>
              </ul>
            </HelpSection>
          </div>
        </div>
      </div>
    </div>
  );
}

window.HelpScreen = HelpScreen;
