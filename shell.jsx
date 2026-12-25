// ============================================
// Shared layout components: TitleBar, AppBar, StatusBar
// ============================================
const { useState: useStateShell, useEffect: useEffectShell } = window.React;

const STEPS = [
  { id: "branches", num: 1, label: "Branches",  icon: "Branch" },
  { id: "folders",  num: 2, label: "Folders",   icon: "Folder" },
  { id: "diff",     num: 3, label: "Diff",      icon: "FileCode" },
  { id: "pr",       num: 4, label: "Create PR", icon: "GitPullRequest" }
];

// "owner/app", or "owner/app → owner/other" when there are two
function repoLabel(settings) {
  const { source, target } = settings || {};
  if (!source || source.error) return "no repository yet";
  return !target || target.at === source.at ? source.name : `${source.name} → ${target.name}`;
}

function TitleBar({ settings, onSettings, onHelp }) {
  return (
    <div className="titlebar">
      <div className="titlebar-title">
        <span>Selective Merge Tool</span>
        <span className="sep">·</span>
        <span style={{ fontFamily: "var(--font-mono)", color: "var(--ink-2)" }}>
          {repoLabel(settings)}
        </span>
      </div>
      <div className="titlebar-right">
        {onHelp && (
          <button className="btn btn-ghost btn-sm" onClick={onHelp}
            style={{ height: 24, padding: "0 8px" }}>
            <Icon.Book size={13} />
            Wiki
          </button>
        )}
        {onSettings && (
          <button className="btn btn-ghost btn-sm" onClick={onSettings}
            style={{ height: 24, padding: "0 8px" }}>
            <Icon.Settings size={13} />
            Repository
          </button>
        )}
      </div>
    </div>
  );
}

function AppBar({ step, setStep, completedSteps, settings, onSettings }) {
  return (
    <div className="appbar">
      <div className="appbar-brand">
        <div className="logo-mark">&#x21C4;</div>
        <span>SelectiveMerge</span>
        <span className="name-sub">for any Git repository</span>
      </div>

      <div className="steps">
        {STEPS.map((s, i) => {
          const isActive = step === s.id;
          const isDone = completedSteps.includes(s.id);
          return (
            <React.Fragment key={s.id}>
              <div
                className={`step ${isActive ? "active" : ""} ${isDone ? "done" : ""}`}
                onClick={() => (isDone || isActive) && setStep(s.id)}
              >
                <div className="step-num">
                  {isDone && !isActive ? <Icon.Check size={11} /> : s.num}
                </div>
                <span>{s.label}</span>
              </div>
              {i < STEPS.length - 1 && <div className="step-sep" />}
            </React.Fragment>
          );
        })}
      </div>

      <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 10 }}>
        <button className="repo-pill" onClick={onSettings} title="Choose another repository" style={{ cursor: "pointer" }}>
          <span className="dot" />
          <span>{repoLabel(settings)}</span>
        </button>
      </div>
    </div>
  );
}

function StatusBar({ step, settings }) {
  const [time, setTime] = useStateShell(() => new Date());
  useEffectShell(() => {
    const id = setInterval(() => setTime(new Date()), 30000);
    return () => clearInterval(id);
  }, []);
  const hh = String(time.getHours()).padStart(2, "0");
  const mm = String(time.getMinutes()).padStart(2, "0");
  const source = settings?.source;
  const at = !source || source.error ? "" : source.folder || source.url;

  return (
    <div className="statusbar">
      <div className="sb-item">
        {at && <div className="sb-dot" />}
        <span>{at || "choose a repository to start"}</span>
      </div>
      <div className="sb-item right">
        <span>{STEPS.some(s => s.id === step) && `step ${STEPS.findIndex(s => s.id === step) + 1} of ${STEPS.length}`}</span>
      </div>
      <div className="sb-item">
        <span>{hh}:{mm}</span>
      </div>
    </div>
  );
}

window.repoLabel = repoLabel;
window.TitleBar = TitleBar;
window.AppBar = AppBar;
window.StatusBar = StatusBar;
window.STEPS = STEPS;
