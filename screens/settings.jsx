// ============================================
// Screen 1 — Settings / Connection Setup (two-panel)
// ============================================
const { useState: useSettingsState, useEffect: useSettingsEffect, useRef: useSettingsRef } = window.React;

function FieldSelect({ value, onChange, options, loading, disabled, placeholder, filterPlaceholder, icon }) {
  const [open, setOpen] = useSettingsState(false);
  const [q, setQ] = useSettingsState('');
  const wrapRef = useSettingsRef(null);

  useSettingsEffect(() => {
    const onClick = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, []);

  useSettingsEffect(() => { if (!open) setQ(''); }, [open]);

  const filtered = options.filter(o => o.toLowerCase().includes(q.toLowerCase()));
  const canOpen = !disabled && !loading;

  return (
    <div className="field-select-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`field-select ${open ? 'open' : ''} ${disabled ? 'disabled' : ''}`}
        disabled={!canOpen}
        onClick={() => canOpen && setOpen(o => !o)}
      >
        <span className="field-select-value">
          {icon}
          <span className={!value ? 'placeholder' : ''}>
            {loading ? 'Loading…' : value || placeholder}
          </span>
        </span>
        <Icon.ChevronUpDown size={14} className="chev" />
      </button>
      {open && (
        <div className="dropdown field-select-dropdown">
          {options.length > 6 && (
            <div className="dropdown-search">
              <input autoFocus value={q} onChange={e => setQ(e.target.value)} placeholder={filterPlaceholder || 'Filter…'} />
            </div>
          )}
          <div className="dropdown-list">
            {filtered.length === 0 && (
              <div style={{ padding: '12px 16px', color: 'var(--muted)', fontSize: 12 }}>
                {options.length === 0 ? 'No options' : 'No matches'}
              </div>
            )}
            {filtered.map(name => (
              <div
                key={name}
                className={`dropdown-item ${name === value ? 'selected' : ''}`}
                onClick={() => { onChange(name); setOpen(false); }}
              >
                <span>{name}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function MicrosoftIcon({ size = 14 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 21 21" aria-hidden="true">
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}

function RepoPanel({ label, color, value, onChange, testState, testMsg, onTest, linked }) {
  const [projects, setProjects] = useSettingsState([]);
  const [repos, setRepos] = useSettingsState([]);
  const [projLoading, setProjLoading] = useSettingsState(false);
  const [repoLoading, setRepoLoading] = useSettingsState(false);
  const [listError, setListError] = useSettingsState('');

  const canDiscover = !!(value.org && value.pat);
  const canTest = canDiscover && value.project && value.repo;

  // Load projects when org + PAT are ready
  useSettingsEffect(() => {
    if (!canDiscover) {
      setProjects([]);
      setRepos([]);
      setListError('');
      return;
    }
    let cancelled = false;
    const t = setTimeout(async () => {
      setProjLoading(true);
      setListError('');
      try {
        const r = await window.api('POST', '/api/ado/projects', { org: value.org, pat: value.pat });
        if (cancelled) return;
        const names = (r.projects || []).map(p => p.name);
        setProjects(names);
        if (value.project && !names.includes(value.project)) {
          onChange({ ...value, project: '', repo: '' });
          setRepos([]);
        }
      } catch (err) {
        if (cancelled) return;
        setProjects([]);
        setRepos([]);
        setListError(err.message || 'Failed to load projects');
      } finally {
        if (!cancelled) setProjLoading(false);
      }
    }, 350);
    return () => { cancelled = true; clearTimeout(t); };
  }, [value.org, value.pat]);

  // Load repos when project is selected
  useSettingsEffect(() => {
    if (!canDiscover || !value.project) {
      setRepos([]);
      return;
    }
    let cancelled = false;
    (async () => {
      setRepoLoading(true);
      setListError('');
      try {
        const r = await window.api('POST', '/api/ado/repos', {
          org: value.org, pat: value.pat, project: value.project,
        });
        if (cancelled) return;
        const names = (r.repos || []).map(repo => repo.name);
        setRepos(names);
        if (value.repo && !names.includes(value.repo)) {
          onChange({ ...value, repo: '' });
        }
      } catch (err) {
        if (cancelled) return;
        setRepos([]);
        setListError(err.message || 'Failed to load repositories');
      } finally {
        if (!cancelled) setRepoLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [value.org, value.pat, value.project]);

  const setProject = (project) => {
    onChange({ ...value, project, repo: project === value.project ? value.repo : '' });
  };

  return (
    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <div style={{ width: 10, height: 10, borderRadius: 3, background: color, flexShrink: 0 }} />
        <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.1em', textTransform: 'uppercase', color: 'var(--ink-2)' }}>{label}</span>
      </div>

      {linked ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--muted)', padding: '9px 10px', background: 'var(--surface-3)', borderRadius: 6, border: '1px solid var(--hairline)' }}>
          <Icon.Lock size={11} /> Using source org &amp; PAT
        </div>
      ) : (
        <>
          <div className="field">
            <label className="field-label"><Icon.ExternalLink size={12} /> Organization URL</label>
            <input className="field-input mono" value={value.org}
              onChange={e => onChange({ ...value, org: e.target.value, project: '', repo: '' })}
              placeholder="https://dev.azure.com/your-org" />
          </div>

          <div className="field">
            <label className="field-label"><Icon.Shield size={12} /> Personal Access Token</label>
            <input className="field-input mono" type="password" value={value.pat}
              onChange={e => onChange({ ...value, pat: e.target.value, project: '', repo: '' })}
              placeholder="paste PAT here" />
            <button type="button" className="ms-login-btn" disabled title="Microsoft login is coming soon">
              <MicrosoftIcon size={13} />
              <span>Login with Microsoft</span>
              <span className="coming-soon">Coming soon</span>
            </button>
          </div>
        </>
      )}

      <div style={{ display: 'flex', gap: 10 }}>
        <div className="field" style={{ flex: 1 }}>
          <label className="field-label"><Icon.Layers size={12} /> Project</label>
          <FieldSelect
            value={value.project}
            onChange={setProject}
            options={projects}
            loading={projLoading}
            disabled={!canDiscover}
            placeholder={canDiscover ? 'Select project…' : 'Paste PAT first'}
            filterPlaceholder="Filter projects…"
          />
        </div>
        <div className="field" style={{ flex: 1 }}>
          <label className="field-label"><Icon.Code size={12} /> Repository</label>
          <FieldSelect
            value={value.repo}
            onChange={repo => onChange({ ...value, repo })}
            options={repos}
            loading={repoLoading}
            disabled={!canDiscover || !value.project}
            placeholder={value.project ? 'Select repository…' : 'Select a project first'}
            filterPlaceholder="Filter repositories…"
          />
        </div>
      </div>

      {listError && (
        <div style={{ fontSize: 11, color: 'var(--red)', display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon.X size={11} /> {listError}
        </div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div style={{ flex: 1, fontSize: 11, display: 'flex', alignItems: 'center', gap: 6, color: 'var(--muted)' }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: testState === 'ok' ? 'var(--green)' : testState === 'err' ? 'var(--red)' : testState === 'testing' ? 'var(--amber)' : 'var(--muted-2)', flexShrink: 0, display: 'inline-block' }} />
          <span>{testState === 'ok' ? testMsg || 'Connected' : testState === 'err' ? testMsg || 'Failed' : testState === 'testing' ? 'Testing…' : 'Not tested'}</span>
        </div>
        <button className="btn btn-sm" onClick={onTest} disabled={!canTest || testState === 'testing'}>
          <Icon.Refresh size={12} /> Test
        </button>
      </div>
    </div>
  );
}

function SettingsScreen({ onConnected, mode = 'first-run', settings }) {
  const src = settings?.source || {};
  const tgt = settings?.target || {};

  const [source, setSource] = useSettingsState({ org: src.org||'', project: src.project||'', repo: src.repo||'', pat: '' });
  const [target, setTarget] = useSettingsState({ org: tgt.org||'', project: tgt.project||'', repo: tgt.repo||'', pat: '' });
  const [linkOrgPat, setLinkOrgPat] = useSettingsState(
    !!(src.org && src.org === tgt.org)
  );
  const [srcTest, setSrcTest] = useSettingsState({ state: 'idle', msg: '' });
  const [tgtTest, setTgtTest] = useSettingsState({ state: 'idle', msg: '' });
  const [saving, setSaving] = useSettingsState(false);

  // When linkOrgPat is on, keep target org+pat in sync with source
  useSettingsEffect(() => {
    if (linkOrgPat) setTarget(t => ({ ...t, org: source.org, pat: source.pat }));
  }, [linkOrgPat, source.org, source.pat]);

  const testSide = async (side) => {
    const cfg = side === 'source' ? source : target;
    const setTest = side === 'source' ? setSrcTest : setTgtTest;
    setTest({ state: 'testing', msg: '' });
    try {
      const r = await window.api('POST', '/api/test-connection', cfg);
      setTest({ state: 'ok', msg: r.message || 'Connected' });
    } catch (err) {
      setTest({ state: 'err', msg: err.message || 'Connection failed' });
    }
  };

  const canSave = srcTest.state === 'ok' && tgtTest.state === 'ok';

  const save = async () => {
    setSaving(true);
    try {
      await window.api('POST', '/api/settings', { source, target });
      onConnected && onConnected('save');
    } catch (err) {
      setSrcTest(s => ({ ...s, state: 'err', msg: 'Save failed: ' + err.message }));
    } finally { setSaving(false); }
  };

  const norm = s => (s || '').trim().toLowerCase();
  const sameRepo = norm(source.org) === norm(target.org) && norm(source.project) === norm(target.project) && norm(source.repo) === norm(target.repo);

  return (
    <div className="settings-screen">
      <div className="settings-card" style={{ maxWidth: 820 }}>
        <div className="settings-head">
          <div className="badge"><Icon.Sparkle size={11} />{mode === 'first-run' ? 'First-run setup' : 'Connection settings'}</div>
          <h1>Connect to Azure DevOps</h1>
          <div className="sub">Paste your PAT, then pick the project and repo you can access. Source and target can be different projects.</div>
        </div>

        <div className="settings-body" style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
          <RepoPanel label="Source Repository" color="var(--blue)"
            value={source} onChange={setSource}
            testState={srcTest.state} testMsg={srcTest.msg}
            onTest={() => testSide('source')} linked={false} />

          <div style={{ width: 1, background: 'var(--hairline)', alignSelf: 'stretch' }} />

          <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div
              onClick={() => setLinkOrgPat(v => !v)}
              style={{ display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer', padding: '6px 10px', borderRadius: 6, background: linkOrgPat ? 'var(--blue-soft)' : 'var(--surface-3)', border: `1px solid ${linkOrgPat ? 'var(--blue)' : 'var(--hairline)'}` }}>
              <div className={`tree-checkbox ${linkOrgPat ? 'checked' : ''}`} style={{ width: 13, height: 13 }} />
              <span style={{ fontSize: 12, color: 'var(--ink-2)' }}>Same org &amp; PAT as source</span>
            </div>
            <RepoPanel label="Target Repository" color="var(--purple)"
              value={target} onChange={v => { if (!linkOrgPat || (v.project !== target.project || v.repo !== target.repo)) setTarget(linkOrgPat ? { ...v, org: source.org, pat: source.pat } : v); }}
              testState={tgtTest.state} testMsg={tgtTest.msg}
              onTest={() => testSide('target')} linked={linkOrgPat} />
          </div>
        </div>

        {sameRepo && source.project && (
          <div style={{ margin: '0 28px', padding: '8px 12px', background: 'var(--blue-soft)', borderRadius: 6, fontSize: 12, color: 'var(--blue)', display: 'flex', gap: 6, alignItems: 'center' }}>
            <Icon.Info size={12} /> Both sides point to the same repository — this works exactly like the single-repo mode.
          </div>
        )}

        <div className="settings-foot">
          <div className="secure"><Icon.Lock size={12} /><span>Saved to ./.env — never committed</span></div>
          <div className="right" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            {!canSave && !saving && (
              <span style={{ fontSize: 11, color: 'var(--muted)' }}>Test both connections to continue</span>
            )}
            {mode !== 'first-run' && <button className="btn" onClick={() => onConnected && onConnected('cancel')}>Cancel</button>}
            <button className="btn btn-primary" disabled={!canSave || saving} onClick={save}>
              {saving ? 'Saving…' : mode === 'first-run' ? 'Continue →' : 'Save'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

window.SettingsScreen = SettingsScreen;
