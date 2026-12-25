// ============================================
// "Did I forget a file?" — shown at the top of the Create PR screen
// ============================================
const { useState: useFFState, useEffect: useFFEffect, useRef: useFFRef } = window.React;

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// Runs the check when the screen opens and again whenever the selection changes.
// state: { status: "checking" | "done" | "failed", result, error }
function useForgottenFiles(commits, files) {
  const [state, setState] = useFFState({ status: "checking" });
  const [attempt, setAttempt] = useFFState(0);
  const paths = files.map(f => f.path).sort();
  const key = paths.join("\n");

  useFFEffect(() => {
    let current = true;
    setState({ status: "checking" });
    window.api("POST", "/api/forgotten-files", { source: commits.from, target: commits.into, files: paths })
      .then(result => current && setState({ status: "done", result }))
      .catch(err => current && setState({ status: "failed", error: err.message }));
    return () => { current = false; };
  }, [commits.from, commits.into, key, attempt]);

  return { ...state, retry: () => setAttempt(n => n + 1) };
}

// Why a file is needed, in one line, from the first place that needs it.
function whyNeeded(file, source, target) {
  const w = file.why[0];
  const name = <span className="mono" style={{ color: "var(--ink-2)" }}>{w.name}</span>;
  if (w.stays && w.file === file.path) {
    return <>The version on {target} still uses {name} (line {w.line}), which your selection removes.</>;
  }
  const more = file.references > 1 ? ` and ${plural(file.references - 1, "more place")}` : "";
  return (
    <>
      {w.name && <>{name}: </>}used in <span className="mono">{w.file}:{w.line}</span>{more}.
      {" "}This file is {file.change === "add" ? `only on ${source}` : `different on ${source}`}.
    </>
  );
}

function FileRow({ file, source, target, onAdd }) {
  return (
    <div style={{
      display: "flex", alignItems: "center", gap: 10,
      padding: "8px 12px", borderRadius: 6, background: "var(--bg-2)",
    }}>
      <div className={`change-dot ${file.change}`} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div className="mono" style={{ fontSize: 12.5, color: "var(--ink)", overflowWrap: "anywhere" }}>
          {file.path}
          {file.change === "del" && <span style={{ color: "var(--red)" }}> · deleted on {source}</span>}
        </div>
        <div style={{ fontSize: 11.5, color: "var(--muted)", marginTop: 2, overflowWrap: "anywhere" }}>
          {whyNeeded(file, source, target)}
          {file.protected && <span style={{ color: "var(--amber)" }}> In a protected folder, so check it before adding.</span>}
        </div>
      </div>
      <button className="btn btn-sm" onClick={() => onAdd([file])} aria-label={`Add ${file.path}`}>
        <Icon.Plus size={12} /> Add
      </button>
    </div>
  );
}

function Fact({ warn, children }) {
  return (
    <div style={{ display: "flex", gap: 10, fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.6 }}>
      {warn
        ? <Icon.AlertTriangle size={14} style={{ color: "var(--amber)", flexShrink: 0, marginTop: 3 }} />
        : <Icon.Info size={14} style={{ color: "var(--muted)", flexShrink: 0, marginTop: 3 }} />}
      <div style={{ minWidth: 0, overflowWrap: "anywhere" }}>{children}</div>
    </div>
  );
}

function ForgottenFiles({ check, source, target, onAdd, disabled }) {
  const [showAll, setShowAll] = useFFState(false);
  const { status, result: r, error, retry } = check;
  const files = r ? r.files : [];
  const left = r ? r.left : [];
  const safe = files.filter(f => !f.protected);
  const shown = showAll ? files : files.slice(0, 6);
  const notRead = r ? Object.entries(r.skipped).map(([ending, n]) => plural(n, `${ending} file`)).join(", ") : "";

  return (
    <div style={{
      background: "var(--surface)", borderRadius: "var(--r-md)", padding: 16,
      border: `1px solid ${files.length || left.length ? "var(--amber)" : "var(--hairline)"}`,
      opacity: disabled ? 0.6 : 1, pointerEvents: disabled ? "none" : "auto",
    }}>
      <div className="aside-head" style={{ marginBottom: 12 }}>
        <Icon.Layers size={11} />
        Did you forget a file?
      </div>

      <div aria-live="polite" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {status === "checking" && (
          <Fact>Checking that the selected files will work on {target}. In a large repository this can take a minute.</Fact>
        )}

        {status === "failed" && (
          <Fact warn>
            Couldn't check: {error}. You can still push the branch.{" "}
            <button className="btn btn-sm" onClick={retry} style={{ marginLeft: 6 }}>Try again</button>
          </Fact>
        )}

        {status === "done" && files.length > 0 && (
          <>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <div style={{ flex: 1, fontSize: 13.5, color: "var(--ink)", lineHeight: 1.5 }}>
                This PR would leave {plural(r.broken, "broken reference")} on {target}.
                Adding {files.length === 1 ? "this file" : `these ${files.length} files`} fixes {left.length ? "what can be fixed" : r.broken === 1 ? "it" : "them"}.
              </div>
              {safe.length > 1 && (
                <button className="btn btn-primary btn-sm" onClick={() => onAdd(safe)}>
                  Add {safe.length === files.length ? "all " : ""}{safe.length} files
                </button>
              )}
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {shown.map(f => <FileRow key={f.path} file={f} source={source} target={target} onAdd={onAdd} />)}
              {files.length > 6 && (
                <button className="btn btn-ghost btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => setShowAll(v => !v)}>
                  {showAll ? "Show fewer" : `Show all ${files.length} files`}
                </button>
              )}
            </div>
          </>
        )}

        {status === "done" && left.length > 0 && (
          <Fact warn>
            {plural(left.length, "reference")} would stay broken on {target}, because {source} has the same problem:{" "}
            <span className="mono">{left.slice(0, 3).map(b => `${b.file}:${b.line} (${b.name})`).join(", ")}</span>
            {left.length > 3 && ` and ${left.length - 3} more`}. Fix {left.length === 1 ? "it" : "them"} on {source} first.
          </Fact>
        )}

        {status === "done" && files.length === 0 && left.length === 0 && r.checked > 0 && r.unread === 0 && (
          <div style={{ display: "flex", gap: 10, fontSize: 12.5, color: "var(--ink-2)" }}>
            <Icon.CheckCircle size={14} style={{ color: "var(--green)", flexShrink: 0, marginTop: 2 }} />
            <span>No forgotten files. Everything {plural(r.checked, "selected file")} import{r.checked === 1 ? "s" : ""} from this repo will be on {target}.</span>
          </div>
        )}

        {status === "done" && r.checked === 0 && files.length === 0 && left.length === 0 && (
          <Fact>Nothing to check: this only reads Python, JavaScript and TypeScript.</Fact>
        )}

        {status === "done" && r.settings.map(v => (
          <Fact key={v.name} warn={!v.set}>
            New setting <span className="mono" style={{ color: "var(--ink)" }}>{v.name}</span>, read in{" "}
            <span className="mono">{v.file}:{v.line}</span>.{" "}
            {v.set ? <>It appears in <span className="mono">{v.set}</span>.</> : <>No config file in this PR or on {target} mentions it, so make sure it is set there.</>}
          </Fact>
        ))}

        {status === "done" && r.migrations.length > 0 && (
          <Fact>
            {plural(r.migrations.length, "new database migration")} on {source} {r.migrations.length === 1 ? "is" : "are"} not in this PR:{" "}
            <span className="mono">{r.migrations.slice(0, 3).join(", ")}</span>
            {r.migrations.length > 3 && ` and ${r.migrations.length - 3} more`}. Check whether this code needs {r.migrations.length === 1 ? "it" : "them"}.
          </Fact>
        )}

        {status === "done" && notRead && <Fact warn>Not checked, because this can't read them: {notRead}.</Fact>}
        {status === "done" && r.unclear.length > 0 && (
          <Fact warn>Couldn't understand <span className="mono">{r.unclear.slice(0, 3).join(", ")}</span>{r.unclear.length > 3 && ` and ${r.unclear.length - 3} more`}, so {r.unclear.length === 1 ? "it was" : "they were"} not checked.</Fact>
        )}
        {status === "done" && r.unread > 0 && (
          <Fact warn>This clone doesn't have {plural(r.unread, "file")}, so this may have missed something. A full clone has them all.</Fact>
        )}

        {status === "done" && (
          <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
            It follows imports. It doesn't run the code, so still test the PR.
          </div>
        )}
      </div>
    </div>
  );
}

Object.assign(window, { useForgottenFiles, ForgottenFiles, Fact, plural });
