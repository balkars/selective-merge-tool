// ============================================
// "What this changes in the system" — Topdown, at the top of the Create PR screen
// ============================================
const { useState: useSCState, useEffect: useSCEffect } = window.React;

// Same life as useForgottenFiles: runs when the screen opens and whenever the selection changes.
function useSystemChange(commits, target, files) {
  const [state, setState] = useSCState({ status: "checking" });
  const [attempt, setAttempt] = useSCState(0);
  const paths = files.map(f => f.path).sort();
  const key = paths.join("\n");

  useSCEffect(() => {
    let current = true;
    const stop = new AbortController(); // it is a lot of work in a large project, so don't let it finish for nothing
    setState({ status: "checking" });
    window.api("POST", "/api/system", { source: commits.from, target: commits.into, targetName: target, files: paths }, stop.signal)
      .then(result => current && setState({ status: "done", result }))
      .catch(err => current && setState({ status: "failed", error: err.message }));
    return () => { current = false; stop.abort(); };
  }, [commits.from, commits.into, key, attempt]);

  return { ...state, retry: () => setAttempt(n => n + 1) };
}

const LABEL = {
  connection: { new: "New connection", gone: "Connection gone", changed: "Connection changed" },
  size: { new: "New in the deployment", gone: "Gone from the deployment", changed: "Size changed" },
  call: { new: "New call", gone: "Call gone" },
  route: { new: "New route", gone: "Route gone" },
  table: { new: "New table", gone: "Table gone" },
};
const COLOR = { new: "var(--green)", gone: "var(--red)", changed: "var(--amber)" };

function SystemRow({ row }) {
  const detail = row.what === "changed" ? `${row.was || "no size"} → ${row.value || "no size"}` : row.what === "gone" ? row.was : row.value;
  return (
    <div style={{ display: "flex", alignItems: "baseline", gap: 12, padding: "8px 12px", borderRadius: 6, background: "var(--bg-2)" }}>
      <span style={{ flex: "0 0 150px", fontSize: 11.5, color: COLOR[row.what] }}>{LABEL[row.kind][row.what]}</span>
      <div style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>
        <span style={{ fontSize: 13, color: "var(--ink)", fontFamily: row.kind === "route" ? "var(--font-mono)" : "inherit" }}>{row.name}</span>
        {detail && <span style={{ fontSize: 12, color: "var(--ink-2)", marginLeft: 8 }}>{detail}</span>}
        {row.in.length > 0 && <span style={{ fontSize: 11.5, color: "var(--muted)", marginLeft: 8 }}>{row.in.join(", ")}</span>}
      </div>
      <span className="mono" style={{ fontSize: 11, color: "var(--muted)", textAlign: "right", maxWidth: "38%", overflowWrap: "anywhere" }}>{row.at}</span>
    </div>
  );
}

function SystemRows({ rows, first }) {
  const [all, setAll] = useSCState(false);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      {(all ? rows : rows.slice(0, first)).map((r, i) => <SystemRow key={i} row={r} />)}
      {rows.length > first && (
        <button className="btn btn-ghost btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => setAll(v => !v)}>
          {all ? "Show fewer" : first ? `Show all ${rows.length}` : `Show ${rows.length === 1 ? "it" : "them"}`}
        </button>
      )}
    </div>
  );
}

function SystemChange({ check, source, target, disabled }) {
  const { status, result: r, error, retry } = check;
  const { Fact, plural } = window;
  const used = r && r.behind ? r.behind.filter(x => x.used) : [];
  const near = r && r.behind ? r.behind.filter(x => x.near && !x.used) : [];
  const far = r && r.behind ? r.behind.filter(x => !x.near) : [];

  return (
    <div style={{
      background: "var(--surface)", borderRadius: "var(--r-md)", padding: 16, border: "1px solid var(--hairline)",
      opacity: disabled ? 0.6 : 1, pointerEvents: disabled ? "none" : "auto",
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12, minHeight: 28 }}>
        <div className="aside-head" style={{ margin: 0, flex: 1 }}>
          <Icon.Layers size={11} />
          What this changes in the system
        </div>
        {status === "done" && r.map && (
          <a className="btn btn-sm btn-primary" href={r.map} target="_blank" rel="noopener" style={{ textDecoration: "none" }}>
            <Icon.ExternalLink size={12} /> See it on the map
          </a>
        )}
      </div>

      <div aria-live="polite" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {status === "checking" && <Fact>Topdown is reading both versions of the system. In a large repository this can take a minute.</Fact>}

        {status === "failed" && (
          <Fact warn>
            Couldn't check: {error}. You can still push the branch.{" "}
            <button className="btn btn-sm" onClick={retry} style={{ marginLeft: 6 }}>Try again</button>
          </Fact>
        )}

        {status === "done" && (r.changes.length > 0 ? <SystemRows rows={r.changes} first={6} />
          : r.skipped.length > 0 ? null : r.read || r.deployed ? (
            <div style={{ display: "flex", gap: 10, fontSize: 12.5, color: "var(--ink-2)" }}>
              <Icon.CheckCircle size={14} style={{ color: "var(--green)", flexShrink: 0, marginTop: 2 }} />
              <span>The system on {target} keeps the same connections, sizes, routes and tables.</span>
            </div>
          ) : <Fact>There is no code or deployment file here that Topdown reads.</Fact>)}

        {status === "done" && r.skipped.length > 0 && (
          <Fact warn>
            {r.changes.length === 0 && "No other change to the system. "}
            Look at {r.skipped.length === 1 ? "this deployment file" : "these deployment files"} yourself, because Topdown doesn't compare {r.skipped.length === 1 ? "it" : "them"}:{" "}
            <span className="mono">{r.skipped.slice(0, 4).join(", ")}</span>{r.skipped.length > 4 && ` and ${r.skipped.length - 4} more`}.
          </Fact>
        )}
        {status === "done" && used.length > 0 && (
          <>
            <Fact warn>
              <span style={{ color: "var(--ink)" }}>The released code mentions {used.length === 1 ? "a new table" : `${used.length} new tables`} that {used.length === 1 ? "stays" : "stay"} behind on {source}.</span>{" "}
              Add the migration, or make sure {target} already has {used.length === 1 ? "it" : "them"}.
            </Fact>
            <SystemRows rows={used} first={4} />
          </>
        )}
        {status === "done" && near.length > 0 && (
          <>
            <Fact warn>
              <span style={{ color: "var(--ink)" }}>Stays behind on {source}:</span> {near.length === 1 ? "a change" : `${near.length} changes`} to the same parts of the system. Check whether this release needs {near.length === 1 ? "it" : "them"}.
            </Fact>
            <SystemRows rows={near} first={4} />
          </>
        )}
        {status === "done" && far.length > 0 && (
          <div>
            <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 4 }}>
              {plural(far.length, "other system change")} on {source} {far.length === 1 ? "is" : "are"} not in this release.
            </div>
            <SystemRows rows={far} first={0} />
          </div>
        )}
        {status === "done" && r.behind === null && <Fact>This is a large project, so what stays behind on {source} was not compared.</Fact>}
        {status === "done" && r.unread > 0 && (
          <Fact warn>This clone doesn't have {plural(r.unread, "file")}, so this may have missed something. A full clone has them all.</Fact>
        )}
      </div>
    </div>
  );
}

Object.assign(window, { useSystemChange, SystemChange });
