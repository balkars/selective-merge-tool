// ============================================
// Last screen — the branch is there, now open the pull request
// ============================================
const { useState: useSuccessState } = window.React;

function SuccessScreen({ source, target, workingBranch, included, changedFiles, result, onStartAnother }) {
  const [copied, setCopied] = useSuccessState(false);
  if (!result) return null;

  const { url, host, pushed, backupBranch, moved, count } = result;
  const request = host ? host.request : "pull request";
  const files = changedFiles.filter(f => included.has(f.id));
  const added = files.reduce((n, f) => n + (f.add || 0), 0);
  const removed = files.reduce((n, f) => n + (f.del || 0), 0);
  const copy = () => navigator.clipboard.writeText(url || workingBranch).then(() => {
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  }).catch(() => {});

  return (
    <div className="screen">
      <div className="success-screen">
        <div className="success-card">
          <div className="success-head">
            <div className="success-check"><Icon.CheckCircle size={28} /></div>
            <div style={{ minWidth: 0 }}>
              <h1>{pushed ? `Now open the ${request}` : "The branch is ready"}</h1>
              <div className="sub" style={{ marginTop: 8, overflowWrap: "anywhere" }}>
                <span className="mono" style={{ color: "var(--blue)" }}>{workingBranch}</span> is {pushed ? `on ${host ? host.title : "the server"}` : "in your repository"},
                with {window.plural(count, "file")} from <span className="mono" style={{ color: "var(--ink-2)" }}>{source}</span> on
                top of <span className="mono" style={{ color: "var(--purple)" }}>{target}</span>.
                {!url && pushed && ` Open the ${request} on ${host ? host.title : "your server"} yourself.`}
                {!pushed && ` This repository has no server to push to, so merge the branch yourself when it is ready.`}
              </div>
            </div>
          </div>

          <div className="success-pr-link" style={{ flexWrap: "wrap", cursor: "default" }}>
            <div className="pr-info" style={{ flex: "1 0 100%", minWidth: 0 }}>
              <div className="title">{url ? `${workingBranch} into ${target}` : workingBranch}</div>
              {url && <div className="url" style={{ overflowWrap: "anywhere" }}>{url.replace(/^https?:\/\//, "").replace(/\?.*/, "")}</div>}
            </div>
            <button className="btn btn-sm" onClick={copy}>
              {copied ? <Icon.Check size={12} /> : <Icon.Copy size={12} />}
              {copied ? "Copied" : url ? "Copy link" : "Copy branch name"}
            </button>
            {url && (
              <button className="btn btn-sm btn-primary" onClick={() => window.open(url, "_blank", "noopener")}>
                <Icon.ExternalLink size={12} />
                Open the {request} on {host.title}
              </button>
            )}
          </div>

          <div className="success-stats" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
            <div className="stat"><div className="val blue">{count}</div><div className="lbl">Files</div></div>
            <div className="stat"><div className="val green">+{added}</div><div className="lbl">Lines added</div></div>
            <div className="stat"><div className="val red">−{removed}</div><div className="lbl">Lines removed</div></div>
          </div>

          {(moved || backupBranch) && (
            <div style={{ padding: "18px 36px", borderBottom: "1px solid var(--hairline)", fontSize: 12.5, lineHeight: 1.6, color: "var(--ink-2)", overflowWrap: "anywhere" }}>
              {moved && (
                <div style={{ display: "flex", gap: 10, marginBottom: backupBranch ? 8 : 0 }}>
                  <Icon.AlertTriangle size={14} style={{ color: "var(--amber)", flexShrink: 0, marginTop: 3 }} />
                  <span>{target} got new commits while you were reviewing. If they changed the same files, the {request} will show a conflict.</span>
                </div>
              )}
              {backupBranch && <div>{target} is backed up as <span className="mono" style={{ color: "var(--ink)" }}>{backupBranch}</span>.</div>}
            </div>
          )}

          <div className="success-foot">
            <div style={{ fontSize: 11.5, color: "var(--muted)", display: "flex", alignItems: "center", gap: 6 }}>
              <Icon.Shield size={12} />
              <span><span className="mono">{target}</span> itself is unchanged.</span>
            </div>
            <div className="right">
              <button className="btn" onClick={onStartAnother}>
                <Icon.Refresh size={13} />
                Start another merge
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

window.SuccessScreen = SuccessScreen;
