// ============================================
// Screen 4 — Push the branch for the pull request
// ============================================
const { useState: usePRState, useMemo: usePRMemo } = window.React;

// Date stamp matching the repo's backup convention, e.g. "11JUN2026".
function backupStamp(d = new Date()) {
  const months = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];
  return `${String(d.getDate()).padStart(2, '0')}${months[d.getMonth()]}${d.getFullYear()}`;
}

function PRCreationScreen({
  source, target, commits, workingBranch, setWorkingBranch, settings,
  included, changedFiles, onAddFiles,
  prTitle, setPRTitle, prDesc, setPRDesc,
  backupEnabled, setBackupEnabled,
  publish, onPublished, onBack
}) {
  const backupName = `backup/${target}_${backupStamp()}`;
  const into = settings.target || {};
  const where = into.host ? into.host.title : into.url || "this repository"; // where the branch goes
  const onlyHere = !into.url;
  const request = into.host ? into.host.request : "pull request";
  const includedFiles = changedFiles.filter(f => included.has(f.id));
  const totalAdd = includedFiles.reduce((s, f) => s + (f.add || 0), 0);
  const totalDel = includedFiles.reduce((s, f) => s + (f.del || 0), 0);

  const system = window.useSystemChange(commits, target, includedFiles);
  const ships = window.useWhatShips(commits, includedFiles);
  const undoes = ships.result ? ships.result.undoes.length : 0;
  const forgotten = window.useForgottenFiles(commits, includedFiles);
  const missing = forgotten.result ? forgotten.result.files.length : 0;
  const cannotFix = forgotten.result ? forgotten.result.left.length : 0;
  const protectedFiles = includedFiles.filter(f => /^(deploy|infra|env|\.github)\//.test(f.path)).length;

  const [creating, setCreating] = usePRState(false);
  const [failure, setFailure]   = usePRState("");

  const start = async () => {
    setCreating(true);
    setFailure("");
    try {
      onPublished(await publish());
    } catch (err) {
      setFailure(err.message || "The branch could not be pushed");
      setCreating(false);
    }
  };

  // Pre-flight checks
  const checks = usePRMemo(() => [
    backupEnabled
      ? { ok: true,   label: `${target} will be backed up to ${backupName}` }
      : { ok: "warn", label: `No backup — ${target} has no restore point if the merge goes wrong` },
    protectedFiles
      ? { ok: "warn", label: `${protectedFiles} file${protectedFiles !== 1 ? "s" : ""} from a protected folder in selection` }
      : { ok: true,   label: "No protected folders in selection" },
    ...(undoes
      ? [{ ok: "warn", label: `Undoes ${undoes} change${undoes !== 1 ? "s" : ""} that only ${target} has — see the top of this page` }]
      : []),
    ...(missing
      ? [{ ok: "warn", label: `${missing} file${missing !== 1 ? "s" : ""} may be forgotten — see the top of this page` }]
      : []),
    ...(cannotFix
      ? [{ ok: "warn", label: `${cannotFix} reference${cannotFix !== 1 ? "s" : ""} would stay broken — see the top of this page` }]
      : []),
    ...(includedFiles.some(f => f.path.includes("package.json"))
      ? [{ ok: "warn", label: "package.json modified — review lockfile changes before merging" }]
      : [])
  ], [included.size, includedFiles, protectedFiles, undoes, missing, cannotFix, backupEnabled, target, backupName]);

  return (
    <div className="screen">
      <div className="screen-header">
        <div>
          <h1>{onlyHere ? "Create the branch" : `Create the ${request}`}</h1>
          <div className="sub">
            This makes a new branch from <span className="mono" style={{ color: "var(--purple)" }}>{target}</span> with
            the {included.size} selected file{included.size !== 1 ? "s" : ""} from <span className="mono" style={{ color: "var(--blue)" }}>{source}</span>
            {onlyHere ? ". " : <> and pushes it to {where}, where you open the {request}. </>}
            Nothing touches <span className="mono" style={{ color: "var(--purple)" }}>{target}</span> itself.
          </div>
        </div>
      </div>

      <div className="screen-body">
        <div className="pr-screen">
          <div className="pr-main">
            <window.SystemChange check={system} source={source} target={target} disabled={creating} />
            <window.WhatShips check={ships} source={source} target={target} onAdd={onAddFiles} disabled={creating} />
            <window.ForgottenFiles check={forgotten} source={source} target={target} onAdd={onAddFiles} disabled={creating} />

            <div className="pr-form">
              <div className="field-group">
                <label className="field-label">
                  <Icon.GitPullRequest size={12} /> Title
                </label>
                <input
                  className="pr-title-input"
                  value={prTitle}
                  onChange={e => setPRTitle(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label">
                  <Icon.File size={12} /> Description
                  <span style={{ marginLeft: "auto", fontSize: 11, color: "var(--muted)", fontWeight: 400 }}>
                    Saved as the commit message, which most hosts copy into the {request}
                  </span>
                </label>
                <textarea
                  className="pr-description"
                  value={prDesc}
                  onChange={e => setPRDesc(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label">
                  <Icon.Branch size={12} /> Branch flow
                </label>
                <div className="pr-branches">
                  <div className="pr-branch-pill">
                    <div className="ic"><Icon.Branch size={14} /></div>
                    <div className="info" style={{ flex: 1 }}>
                      <label className="lbl" htmlFor="new-branch">New branch</label>
                      <input id="new-branch" className="branch-name-input" value={workingBranch} spellCheck={false}
                        onChange={e => setWorkingBranch(e.target.value)} disabled={creating} />
                    </div>
                  </div>
                  <div className="arrow">
                    <Icon.ArrowRight size={16} />
                  </div>
                  <div className="pr-branch-pill target locked">
                    <div className="ic"><Icon.Branch size={14} /></div>
                    <div className="info">
                      <div className="lbl" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        Goes into
                      </div>
                      <div className="nm">{target}</div>
                    </div>
                  </div>
                </div>
              </div>

              <div className="field-group">
                <label className="field-label">
                  <Icon.Shield size={12} /> Safety backup
                </label>
                <div
                  onClick={() => setBackupEnabled(b => !b)}
                  style={{
                    display: "flex", alignItems: "center", gap: 12,
                    padding: "12px 14px", cursor: "pointer",
                    background: "var(--surface)",
                    border: `1px solid ${backupEnabled ? "var(--blue)" : "var(--hairline)"}`,
                    borderRadius: "var(--r-md)",
                  }}
                >
                  <div className={`tree-checkbox ${backupEnabled ? "checked" : ""}`} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, color: "var(--ink)", marginBottom: 2 }}>
                      Back up <span className="mono" style={{ color: "var(--purple)" }}>{target}</span> as well
                    </div>
                    <div style={{ fontSize: 11.5, color: "var(--muted)" }}>
                      {backupEnabled
                        ? <>Creates <span className="mono" style={{ color: "var(--blue)" }}>{backupName}</span> from the current tip — a restore point if the merge needs reverting.</>
                        : <>No restore point will be created for <span className="mono">{target}</span>.</>}
                    </div>
                  </div>
                </div>
              </div>

            </div>

            {/* Pre-flight checks */}
            <div style={{
              background: "var(--surface)",
              border: "1px solid var(--hairline)",
              borderRadius: "var(--r-md)",
              padding: 16
            }}>
              <div className="aside-head" style={{ marginBottom: 12 }}>
                <Icon.Shield size={11} />
                Pre-flight checks
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {checks.map((c, i) => (
                  <div key={i} style={{
                    display: "flex", alignItems: "center", gap: 10,
                    padding: "8px 12px", borderRadius: 6,
                    background: c.ok === "warn" ? "var(--amber-soft)" : "var(--bg-2)",
                    fontSize: 12.5
                  }}>
                    {c.ok === true && <Icon.CheckCircle size={14} style={{ color: "var(--green)" }} />}
                    {c.ok === "warn" && <Icon.AlertTriangle size={14} style={{ color: "var(--amber)" }} />}
                    <span style={{ color: c.ok === "warn" ? "var(--ink)" : "var(--ink-2)" }}>{c.label}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* RIGHT ASIDE */}
          <div className="pr-aside">
            <div className="aside-section">
              <div className="aside-head">
                <Icon.FileCode size={11} />
                Files in this PR
                <span style={{ marginLeft: "auto", fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--blue)" }}>
                  {included.size}
                </span>
              </div>
              <div className="file-summary-list">
                {includedFiles.slice(0, 20).map(f => (
                  <div key={f.id} className="file-summary-row" title={f.path}>
                    <div className={`change-dot ${f.change}`} />
                    <span className="name">{f.path}</span>
                    <div className="diff-stat">
                      {f.add > 0 && <span className="add">+{f.add}</span>}
                      {f.del > 0 && <span className="del">−{f.del}</span>}
                    </div>
                  </div>
                ))}
                {includedFiles.length > 20 && (
                  <div style={{ fontSize: 11, color: "var(--muted)", padding: "6px 0 0" }}>
                    …and {includedFiles.length - 20} more
                  </div>
                )}
              </div>
            </div>

            <div className="aside-section">
              <div className="aside-head">
                <Icon.Layers size={11} />
                Impact
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <div className="summary-stat">
                  <div className="lbl">Files</div>
                  <div className="val">{included.size}</div>
                </div>
                <div className="summary-stat">
                  <div className="lbl">Net change</div>
                  <div className="val" style={{ fontSize: 16 }}>
                    <span style={{ color: "var(--green)" }}>+{totalAdd}</span>
                    {" / "}
                    <span style={{ color: "var(--red)" }}>−{totalDel}</span>
                  </div>
                </div>
                <div className="summary-stat">
                  <div className="lbl">Added</div>
                  <div className="val green">{includedFiles.filter(f => f.change === "add").length}</div>
                </div>
                <div className="summary-stat">
                  <div className="lbl">Removed</div>
                  <div className="val red">{includedFiles.filter(f => f.change === "del").length}</div>
                </div>
              </div>
            </div>

            <div className="aside-section">
              <div className="aside-head">
                <Icon.Info size={11} />
                What runs
              </div>
              <ol style={{ margin: 0, padding: "0 0 0 18px", fontSize: 12, color: "var(--muted)", lineHeight: 1.7, overflowWrap: "anywhere" }}>
                <li>One commit on top of <span className="mono" style={{ color: "var(--purple)" }}>{target}</span>, with the {included.size} selected file{included.size !== 1 ? "s" : ""}</li>
                {backupEnabled && <li>New branch <span className="mono" style={{ color: "var(--ink-2)" }}>{backupName}</span></li>}
                <li>New branch <span className="mono" style={{ color: "var(--blue)" }}>{workingBranch}</span></li>
                {!onlyHere && <li><span className="mono" style={{ color: "var(--ink-2)" }}>git push</span> to {where}</li>}
              </ol>
              <div style={{ fontSize: 12, color: "var(--muted)", lineHeight: 1.6, marginTop: 10 }}>
                It never overwrites a branch, and it leaves your working folder as it is.
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="screen-footer">
        <div className="left">
          {!creating && failure && (
            <div role="alert" style={{ display: "flex", gap: 10, fontSize: 13, lineHeight: 1.5, color: "var(--ink)", maxWidth: 760, maxHeight: 120, overflowY: "auto", overflowWrap: "anywhere" }}>
              <Icon.AlertTriangle size={15} style={{ color: "var(--red)", flexShrink: 0, marginTop: 2 }} />
              {failure}
            </div>
          )}
          {!creating && !failure && (
            <div className="summary">
              <strong>{included.size}</strong> files ·
              <span style={{ color: "var(--green)", marginLeft: 6 }}>+{totalAdd}</span>
              <span style={{ margin: "0 4px", color: "var(--muted-2)" }}>·</span>
              <span style={{ color: "var(--red)" }}>−{totalDel}</span>
            </div>
          )}
          {creating && (
            <div className="summary" style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span style={{
                width: 8, height: 8, borderRadius: "50%",
                background: "var(--amber)",
                boxShadow: "0 0 0 3px var(--amber-soft)",
                animation: "pulse 1s ease-in-out infinite",
                display: "inline-block"
              }} />
              <span>{onlyHere ? "Creating the branch…" : `Pushing to ${where}…`}</span>
            </div>
          )}
        </div>
        <div className="right">
          <button className="btn" onClick={onBack} disabled={creating}>
            <Icon.ArrowLeft size={14} />
            Back
          </button>
          <button className="btn btn-primary" onClick={start} disabled={creating || included.size === 0 || !workingBranch.trim()}>
            {creating ? "Working…" : (
              <>
                <Icon.GitPullRequest size={14} />
                {onlyHere ? "Create the branch" : "Push the branch"}
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}

window.PRCreationScreen = PRCreationScreen;
