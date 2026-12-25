// ============================================
// "What else would ship?" — shown at the top of the Create PR screen
// ============================================
const { useState: useWSState, useEffect: useWSEffect } = window.React;

// Same life as useForgottenFiles: runs when the screen opens and whenever the selection changes.
function useWhatShips(source, target, files) {
  const [state, setState] = useWSState({ status: "checking" });
  const [attempt, setAttempt] = useWSState(0);
  const paths = files.map(f => f.path).sort();
  const key = paths.join("\n");

  useWSEffect(() => {
    let current = true;
    setState({ status: "checking" });
    window.api("POST", "/api/what-ships", { source, target, files: paths })
      .then(result => current && setState({ status: "done", result }))
      .catch(err => current && setState({ status: "failed", error: err.message }));
    return () => { current = false; };
  }, [source, target, key, attempt]);

  return { ...state, retry: () => setAttempt(n => n + 1) };
}

const changeName = c => `${c.title}${c.number ? ` (#${c.number})` : ""}`;
const changeWho = c => `${c.who.join(", ")}, ${new Date(c.when + "T12:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;

function PathList({ title, paths }) {
  return (
    <div style={{ minWidth: 0, flex: "1 1 240px" }}>
      <div style={{ fontSize: 11.5, color: "var(--muted)", marginBottom: 4 }}>{title}</div>
      {paths.slice(0, 12).map(p => (
        <div key={p} className="mono" style={{ fontSize: 11.5, color: "var(--ink-2)", lineHeight: 1.7, overflowWrap: "anywhere" }}>{p}</div>
      ))}
      {paths.length > 12 && <div style={{ fontSize: 11.5, color: "var(--muted)" }}>and {paths.length - 12} more</div>}
    </div>
  );
}

function ChangeRow({ change, onAdd }) {
  const [open, setOpen] = useWSState(false);
  const total = change.files.length + change.missing.length;
  const addable = change.missing.filter(f => !f.protected);
  return (
    <div style={{ borderRadius: 6, background: "var(--bg-2)" }}>
      <button
        onClick={() => setOpen(v => !v)}
        aria-expanded={open}
        style={{
          display: "flex", alignItems: "center", gap: 10, width: "100%", padding: "8px 12px",
          background: "none", border: 0, textAlign: "left", cursor: "pointer", color: "inherit", font: "inherit",
        }}
      >
        <Icon.ChevronDown size={12} style={{ color: "var(--muted)", flexShrink: 0, transform: open ? "none" : "rotate(-90deg)" }} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 13, color: "var(--ink)", overflowWrap: "anywhere" }}>{changeName(change)}</div>
          <div style={{ fontSize: 11.5, color: "var(--muted)", marginTop: 2 }}>{changeWho(change)}</div>
        </div>
        <span style={{ fontSize: 12, color: change.missing.length ? "var(--amber)" : "var(--green)", whiteSpace: "nowrap" }}>
          {change.missing.length ? `${change.files.length} of ${total} files` : total === 1 ? "its only file" : `all ${total} files`}
        </span>
      </button>
      {open && (
        <div style={{ padding: "2px 12px 12px 34px" }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 16 }}>
            <PathList title="In this PR" paths={change.files} />
            {change.missing.length > 0 && <PathList title="Not in this PR" paths={change.missing.map(f => f.path)} />}
          </div>
          {addable.length > 0 && (
            <button className="btn btn-sm" style={{ marginTop: 10 }} onClick={() => onAdd(addable)}>
              <Icon.Plus size={12} /> Add the other {addable.length === 1 ? "file" : `${addable.length} files`}
            </button>
          )}
          {addable.length < change.missing.length && (
            <div style={{ fontSize: 11.5, color: "var(--amber)", marginTop: 8 }}>
              {window.plural(change.missing.length - addable.length, "file")} in a protected folder {change.missing.length - addable.length === 1 ? "is" : "are"} left out. Add {change.missing.length - addable.length === 1 ? "it" : "them"} yourself if needed.
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function WhatShips({ check, source, target, onAdd, disabled }) {
  const [showAll, setShowAll] = useWSState(false);
  const { status, result: r, error, retry } = check;
  const { Fact, plural } = window;
  const changes = r ? r.changes : [];
  const partly = changes.filter(c => c.missing.length);
  const shown = showAll ? changes : changes.slice(0, 5);

  return (
    <div style={{
      background: "var(--surface)", borderRadius: "var(--r-md)", padding: 16,
      border: `1px solid ${r && r.undoes.length ? "var(--amber)" : "var(--hairline)"}`,
      opacity: disabled ? 0.6 : 1, pointerEvents: disabled ? "none" : "auto",
    }}>
      <div className="aside-head" style={{ marginBottom: 12 }}>
        <Icon.GitCommit size={11} />
        What else would ship?
      </div>

      <div aria-live="polite" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {status === "checking" && (
          <Fact>Reading the history of {source} and {target}. The first time takes longer, because it downloads the history.</Fact>
        )}

        {status === "failed" && (
          <Fact warn>
            Couldn't check: {error}. You can still raise the PR.{" "}
            <button className="btn btn-sm" onClick={retry} style={{ marginLeft: 6 }}>Try again</button>
          </Fact>
        )}

        {status === "done" && r.undoes.slice(0, 5).map(c => (
          <Fact key={c.id} warn>
            <span style={{ color: "var(--ink)" }}>Undoes a change that only {target} has:</span> {changeName(c)}, by {changeWho(c)}, in{" "}
            <span className="mono">{c.files.slice(0, 3).join(", ")}</span>{c.files.length > 3 && ` and ${c.files.length - 3} more`}.
            {" "}If you need it, bring it to {source} first.
          </Fact>
        ))}
        {status === "done" && r.undoes.length > 5 && <Fact warn>It undoes {r.undoes.length - 5} more changes that only {target} has.</Fact>}

        {status === "done" && changes.length > 0 && (
          <>
            <div style={{ fontSize: 13.5, color: "var(--ink)", lineHeight: 1.5 }}>
              {r.files === 1 ? "This file carries" : `These ${r.files} files carry`} {plural(changes.length, "change")}.
              {partly.length > 0
                ? ` ${partly.length === changes.length ? (changes.length === 1 ? "It is" : "All are") : partly.length === 1 ? "1 is" : `${partly.length} are`} only partly in this PR.`
                : changes.length === 1 ? " It is complete." : " All are complete."}
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {shown.map(c => <ChangeRow key={c.id} change={c} onAdd={onAdd} />)}
              {changes.length > 5 && (
                <button className="btn btn-ghost btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => setShowAll(v => !v)}>
                  {showAll ? "Show fewer" : `Show all ${changes.length} changes`}
                </button>
              )}
            </div>
          </>
        )}

        {status === "done" && r.twice.length > 0 && (
          <Fact>
            Both branches have the same fix, written differently, in <span className="mono">{r.twice.slice(0, 3).join(", ")}</span>
            {r.twice.length > 3 && ` and ${r.twice.length - 3} more`}. The version from {source} would replace the one on {target}.
          </Fact>
        )}
        {status === "done" && r.incomplete && <Fact warn>Part of the history is missing, so this list may be wrong in places.</Fact>}

        {status === "done" && r.unexplained.length > 0 && (
          <Fact>
            The history doesn't explain why {plural(r.unexplained.length, "file")} differ{r.unexplained.length === 1 ? "s" : ""}:{" "}
            <span className="mono">{r.unexplained.slice(0, 3).join(", ")}</span>{r.unexplained.length > 3 && ` and ${r.unexplained.length - 3} more`}.
          </Fact>
        )}

        {status === "done" && partly.length > 0 && (
          <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
            A file ships whole, with every change in it. If one of these isn't ready, hold back the files it is in.
          </div>
        )}
      </div>
    </div>
  );
}

Object.assign(window, { useWhatShips, WhatShips });
