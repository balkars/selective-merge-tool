// ============================================
// Screen 1 — Branch Setup with commit previews
// ============================================
const { useState: useBranchState, useRef: useBranchRef, useEffect: useBranchEffect } = window.React;

function BranchDropdown({ value, onSelect, branches, loading }) {
  const [open, setOpen] = useBranchState(false);
  const [q, setQ]       = useBranchState("");
  const wrapRef = useBranchRef(null);

  useBranchEffect(() => {
    const onClick = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  const filtered = branches.filter(b => b.name.toLowerCase().includes(q.toLowerCase()));

  return (
    <div style={{ position: "relative" }} ref={wrapRef}>
      <div className={`branch-select ${open ? "open" : ""}`} onClick={() => !loading && setOpen(o => !o)}>
        <div className="branch-icon">
          <Icon.Branch size={14} />
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 2, flex: 1, minWidth: 0 }}>
          <div className="branch-name">{value || (loading ? "" : "Choose a branch")}</div>
          <div style={{ fontSize: 11, color: "var(--muted)", fontFamily: "var(--font-mono)" }}>
            {loading ? "Loading branches…" : (() => {
              const b = branches.find(x => x.name === value);
              return b ? `${b.commit} · ${b.author} · ${b.when}` : "—";
            })()}
          </div>
        </div>
        <Icon.ChevronUpDown size={14} className="chev" />
      </div>

      {open && (
        <div className="dropdown">
          <div className="dropdown-search">
            <input autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder="Filter branches…" />
          </div>
          <div className="dropdown-list">
            {filtered.length === 0 && (
              <div style={{ padding: "12px 16px", color: "var(--muted)", fontSize: 12 }}>
                No branches match
              </div>
            )}
            {filtered.map(b => (
              <div
                key={b.name}
                className={`dropdown-item ${b.name === value ? "selected" : ""}`}
                onClick={() => { onSelect(b.name); setOpen(false); }}
              >
                <Icon.Branch size={12} className="ic" />
                <span>{b.name}</span>
                <span className="stale">{b.when}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function CommitPreview({ branch, side }) {
  const [commits, setCommits] = useBranchState([]);
  const [loading, setLoading] = useBranchState(false);
  const prevBranch = useBranchRef(null);

  useBranchEffect(() => {
    if (!branch || branch === prevBranch.current) return;
    prevBranch.current = branch;
    setLoading(true);
    const sideParam = side ? `&side=${side}` : '';
    window.api("GET", `/api/branch-commits?branch=${encodeURIComponent(branch)}&top=6${sideParam}`)
      .then(data => setCommits(data.commits || []))
      .catch(() => setCommits([]))
      .finally(() => setLoading(false));
  }, [branch, side]);

  const formatRelative = (iso) => {
    if (!iso) return '';
    const days = Math.floor((Date.now() - new Date(iso)) / 86400000);
    if (days === 0) return 'today';
    if (days === 1) return 'yesterday';
    if (days < 7) return `${days}d ago`;
    if (days < 30) return `${Math.floor(days / 7)}w ago`;
    return `${Math.floor(days / 30)}mo ago`;
  };

  return (
    <div style={{
      marginTop: 8,
      padding: "10px 12px",
      background: "var(--bg-2)",
      borderRadius: "var(--r-md)",
      border: "1px solid var(--hairline)",
    }}>
      <div style={{
        fontSize: 10, fontWeight: 600, letterSpacing: "0.1em",
        textTransform: "uppercase", color: "var(--muted)",
        marginBottom: 8, display: "flex", alignItems: "center", gap: 6,
      }}>
        <Icon.Clock size={10} />
        Recent commits
      </div>
      {loading && (
        <div style={{ fontSize: 11, color: "var(--muted)", padding: "4px 0" }}>Loading…</div>
      )}
      {!loading && commits.length === 0 && (
        <div style={{ fontSize: 11, color: "var(--muted)", padding: "4px 0" }}>No commits found</div>
      )}
      {!loading && commits.map(c => (
        <div key={c.id} style={{
          display: "grid",
          gridTemplateColumns: "50px 1fr auto",
          gap: 8,
          padding: "5px 0",
          borderBottom: "1px solid var(--hairline)",
          fontSize: 11,
          alignItems: "center",
        }}>
          <span className="mono" style={{ color: "var(--muted)", fontSize: 10 }}>{c.shortId}</span>
          <span style={{
            color: "var(--ink-2)",
            overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
          }}>{c.message}</span>
          <span style={{ color: "var(--muted-2)", fontSize: 10, whiteSpace: "nowrap" }}>
            {formatRelative(c.date)}
          </span>
        </div>
      ))}
    </div>
  );
}

function RepoBadge({ repo }) {
  if (!repo) return null;
  return (
    <div style={{ marginTop: 6, fontSize: 11, color: "var(--muted)", fontFamily: "var(--font-mono)", overflowWrap: "anywhere" }}>
      {repo.name}{repo.host && ` · ${repo.host.title}`}
    </div>
  );
}

function BranchSetupScreen({ source, target, setSource, setTarget, workingBranch, setWorkingBranch, sourceBranches, targetBranches, branchesLoading, note, onRefresh, onContinue, settings }) {
  const tb = (targetBranches || []).find(b => b.name === target);

  const from = settings?.source, into = settings?.target;
  const crossRepo = !!(from && into && from.at !== into.at);
  const same = !crossRepo && source && source === target;

  return (
    <div className="screen">
      <div className="screen-header">
        <div>
          <h1>Select branches to merge</h1>
          <div className="sub">
            Source branch is read; target branch is the merge destination. A working branch is created
            from the target tip. Nothing touches {target ? <span className="mono">{target}</span> : "the target"} until your pull request is approved.
          </div>
        </div>
        <div className="actions">
          <button className="btn btn-sm" onClick={onRefresh} disabled={branchesLoading}>
            <Icon.Refresh size={12} />
            {branchesLoading ? "Refreshing…" : "Refresh"}
          </button>
        </div>
      </div>

      <div className="screen-body">
        <div className="branch-screen">
          <div className="branch-main">
            <div>
              <div className="branch-flow">
                <div className="branch-card source">
                  <div className="card-head">
                    <div style={{ width: 8, height: 8, borderRadius: 2, background: "var(--blue)" }} />
                    Source · merge from
                  </div>
                  <BranchDropdown
                    value={source}
                    onSelect={setSource}
                    branches={sourceBranches || []}
                    loading={branchesLoading}
                  />
                  <RepoBadge repo={from} />
                  <CommitPreview branch={source} side="source" />
                </div>

                <div className="arrow">
                  <div className="chip">
                    <Icon.Merge size={12} />
                    {crossRepo ? "cross-repo merge" : "selective merge"}
                  </div>
                </div>

                <div className="branch-card target">
                  <div className="card-head">
                    <div style={{ width: 8, height: 8, borderRadius: 2, background: "var(--purple)" }} />
                    Target · merge into
                  </div>
                  <BranchDropdown
                    value={target}
                    onSelect={setTarget}
                    branches={targetBranches || []}
                    loading={branchesLoading}
                  />
                  <RepoBadge repo={into} />
                  <CommitPreview branch={target} side="target" />
                </div>
              </div>
            </div>

            <div className="working-branch">
              <div className="icon-box">
                <Icon.Branch size={16} />
              </div>
              <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 4 }}>
                <div className="lbl">Working branch (auto-generated, editable)</div>
                <input
                  className="branch-name-input"
                  value={workingBranch}
                  onChange={e => setWorkingBranch(e.target.value)}
                />
              </div>
              <div style={{
                fontSize: 11, color: "var(--muted)", fontFamily: "var(--font-mono)",
                padding: "6px 10px", background: "var(--bg-2)", borderRadius: 6,
                border: "1px solid var(--hairline)"
              }}>
                branched from <span style={{ color: "var(--purple)" }}>{target ? `${target}@${tb?.commit || "tip"}` : "the target"}</span>
              </div>
            </div>
          </div>

          <div className="branch-aside">
            <div>
              <div className="aside-head">
                <Icon.Info size={11} />
                How it works
              </div>
              <ol style={{
                margin: 0, padding: "0 0 0 18px",
                fontSize: 12, color: "var(--muted)", lineHeight: 1.7
              }}>
                <li>Select folders to include</li>
                <li>Review side-by-side diff</li>
                <li>Push the selected files as one new branch</li>
                <li>Open the pull request{target && <> into <span className="mono" style={{ color: "var(--ink-2)" }}>{target}</span></>}</li>
              </ol>
            </div>

            <div>
              <div className="aside-head">
                <Icon.Branch size={11} />
                Branches
              </div>
              <div style={{ fontSize: 12, color: "var(--muted)", lineHeight: 1.6 }}>
                {branchesLoading ? (
                  <span style={{ color: "var(--amber)" }}>Loading branches…</span>
                ) : (
                  <>
                    {crossRepo
                      ? `${(sourceBranches || []).length} to merge from, ${(targetBranches || []).length} to merge into`
                      : `${(targetBranches || []).length} in ${into ? into.name : "this repository"}`}
                    {(sourceBranches || []).some(b => b.name.endsWith(" (local)")) && (
                      <div>"(local)" means that this computer has commits the host doesn't.</div>
                    )}
                    {note && <div style={{ color: "var(--amber)", marginTop: 8 }}>{note}. Showing the branches as they were when this computer last fetched them.</div>}
                  </>
                )}
              </div>
            </div>

            {crossRepo && (
              <div style={{
                padding: "10px 12px",
                background: "color-mix(in srgb, var(--amber) 10%, transparent)",
                border: "1px solid color-mix(in srgb, var(--amber) 40%, transparent)",
                borderRadius: 6,
                fontSize: 12,
                color: "var(--amber)",
                lineHeight: 1.5,
              }}>
                <div style={{ fontWeight: 600, marginBottom: 4, display: "flex", alignItems: "center", gap: 5 }}>
                  <Icon.Info size={11} /> Two repositories
                </div>
                <div style={{ color: "var(--muted)" }}>
                  The files come from {from.name} and the new branch goes to {into.name}.
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="screen-footer">
        <div className="left">
          <div className="summary">
            {same ? "Choose two different branches" : (
              <>
                <span className="mono" style={{ color: "var(--blue)" }}>{source}</span>
                {source && target && <span style={{ margin: "0 6px", color: "var(--muted-2)" }}>→</span>}
                <span className="mono" style={{ color: "var(--purple)" }}>{target}</span>
              </>
            )}
          </div>
        </div>
        <div className="right">
          <button className="btn btn-primary" onClick={onContinue} disabled={branchesLoading || !source || !target || same}>
            Choose folders
            <Icon.ArrowRight size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}

window.BranchSetupScreen = BranchSetupScreen;
