// ============================================
// First screen — choose the repository (or two)
// ============================================
const { useState: useSettingsState, useEffect: useSettingsEffect } = window.React;

// One repository: type or paste where it is, or pick one from a list.
// value: what is in the field. repo: the opened repository, or null while there is none.
function RepoPicker({ label, color, value, repo, onValue, onRepo, found, autoFocus }) {
  const [state, setState] = useSettingsState({ busy: false, error: '', inside: [] });

  const open = async (at) => {
    onValue(at);
    onRepo(null);
    setState({ busy: true, error: '', inside: [] });
    try {
      onRepo(await window.api('POST', '/api/repo', { at }));
      setState({ busy: false, error: '', inside: [] });
    } catch (err) {
      setState({ busy: false, error: err.message, inside: err.inside || [] });
    }
  };

  const list = state.inside.length
    ? { title: state.error, repos: state.inside.map(at => ({ at, name: at.split(/[\\/]/).pop() })) }
    : !repo && !state.busy && found && found.repos.length ? { title: `Found in ${found.folder}`, repos: found.repos } : null;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <form onSubmit={e => { e.preventDefault(); if (value.trim() && !state.busy) open(value); }}>
        <label className="field-label" style={{ marginBottom: 8 }} htmlFor={`repo-${label}`}>
          <span style={{ width: 8, height: 8, borderRadius: 2, background: color }} /> {label}
        </label>
        <div style={{ display: 'flex', gap: 8 }}>
          <input id={`repo-${label}`} className="field-input mono" style={{ flex: 1, minWidth: 0 }} value={value} autoFocus={autoFocus}
            spellCheck={false} autoComplete="off"
            onChange={e => { onValue(e.target.value); onRepo(null); }}
            placeholder="D:\code\my-app   or   https://github.com/you/my-app.git" />
          <button className={`btn ${repo ? '' : 'btn-primary'}`} type="submit" disabled={!value.trim() || state.busy}>
            {state.busy ? 'Opening…' : repo ? 'Reload' : 'Open'}
          </button>
        </div>
      </form>

      <div aria-live="polite" style={{ fontSize: 12.5, lineHeight: 1.5, minHeight: 19 }}>
        {state.busy && <span style={{ color: 'var(--muted)' }}>Reading the branches. The first time, an address can take a few minutes, and Git may ask you to sign in.</span>}
        {state.error && !state.inside.length && <span style={{ color: 'var(--red)' }}>{state.error}</span>}
        {repo && (
          <span style={{ color: 'var(--ink-2)', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <Icon.CheckCircle size={14} style={{ color: 'var(--green)' }} />
            <strong style={{ color: 'var(--ink)' }}>{repo.name}</strong>
            {repo.branches !== undefined && <span>· {repo.branches} branch{repo.branches === 1 ? '' : 'es'}</span>}
            <span>· {repo.host ? repo.host.title : repo.url ? repo.url : 'only on this computer'}</span>
          </span>
        )}
        {repo && repo.note && <div style={{ color: 'var(--amber)', marginTop: 6 }}>{repo.note}. Showing what this computer has.</div>}
      </div>

      {list && (
        <div>
          <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 8, overflowWrap: 'anywhere' }}>{list.title}</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, maxHeight: 148, overflowY: 'auto' }}>
            {list.repos.map(r => (
              <button key={r.at} type="button" className="btn btn-sm" title={r.at} onClick={() => open(r.at)}>
                <Icon.Folder size={12} /> {r.name}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function SettingsScreen({ onConnected, mode = 'first-run', settings }) {
  const before = side => (settings && settings[side]) || null;
  const works = side => (before(side) && !before(side).error ? before(side) : null);
  const at = side => (before(side) ? before(side).at : '');

  const [source, setSource] = useSettingsState(at('source'));
  const [target, setTarget] = useSettingsState(at('target'));
  const [sourceRepo, setSourceRepo] = useSettingsState(works('source'));
  const [targetRepo, setTargetRepo] = useSettingsState(works('target'));
  const [two, setTwo] = useSettingsState(!!at('target') && at('target') !== at('source'));
  const [found, setFound] = useSettingsState(null);
  const [saving, setSaving] = useSettingsState(false);
  const [error, setError] = useSettingsState((before('source') || {}).error || (before('target') || {}).error || '');

  useSettingsEffect(() => { window.api('GET', '/api/repos').then(setFound).catch(() => {}); }, []);

  const ready = sourceRepo && (!two || targetRepo);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      await window.api('POST', '/api/settings', { source, target: two ? target : source });
      onConnected && onConnected('save');
    } catch (err) {
      setError(err.message);
    } finally { setSaving(false); }
  };

  return (
    <div className="settings-screen">
      <div className="settings-card" style={{ width: '100%', maxWidth: 680 }}>
        <div className="settings-head">
          <div className="badge">{mode === 'first-run' ? 'First step' : 'Repository'}</div>
          <h1>Choose a repository</h1>
          <div className="sub">
            Any Git repository works: a folder on this computer, or an address on GitHub, GitLab, Bitbucket, AWS, Azure or your own server.
          </div>
        </div>

        <div className="settings-body" style={{ display: 'flex', flexDirection: 'column', gap: 18, paddingBottom: 24 }}>
          <RepoPicker label={two ? 'Merge from' : 'Repository'} color="var(--blue)" autoFocus
            value={source} onValue={v => { setSource(v); setError(''); }} repo={sourceRepo} onRepo={setSourceRepo} found={found} />

          <button type="button" role="checkbox" aria-checked={two} onClick={() => setTwo(v => !v)}
            style={{ display: 'flex', alignItems: 'center', gap: 8, alignSelf: 'flex-start', background: 'none', border: 0, padding: 0, cursor: 'pointer', font: 'inherit', fontSize: 12.5, color: 'var(--ink-2)' }}>
            <span className={`tree-checkbox ${two ? 'checked' : ''}`} style={{ width: 14, height: 14 }} />
            The branch to merge into is in another repository
          </button>

          {two && (
            <RepoPicker label="Merge into" color="var(--purple)"
              value={target} onValue={setTarget} repo={targetRepo} onRepo={setTargetRepo} found={found} />
          )}
          {error && <div style={{ fontSize: 12.5, color: 'var(--red)' }}>{error}</div>}
        </div>

        <div className="settings-foot">
          <div className="secure"><Icon.Lock size={12} /><span>Uses the Git sign-in you already have. No token needed.</span></div>
          <div className="right" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            {mode !== 'first-run' && <button className="btn" onClick={() => onConnected && onConnected('cancel')}>Cancel</button>}
            <button className="btn btn-primary" disabled={!ready || saving} onClick={save}>
              {saving ? 'Saving…' : mode === 'first-run' ? 'Continue' : 'Save'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

window.SettingsScreen = SettingsScreen;
