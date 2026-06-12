// ============================================
// Screen 1 — Settings / Connection Setup (two-panel)
// ============================================
const { useState: useSettingsState, useEffect: useSettingsEffect } = window.React;

function RepoPanel({ label, color, value, onChange, testState, testMsg, onTest, locked }) {
  const canTest = value.org && value.project && value.repo && value.pat;
  return (
    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <div style={{ width: 10, height: 10, borderRadius: 3, background: color, flexShrink: 0 }} />
        <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: '0.1em', textTransform: 'uppercase', color: 'var(--ink-2)' }}>{label}</span>
      </div>

      <div className="field">
        <label className="field-label"><Icon.ExternalLink size={12} /> Organization URL</label>
        <input className="field-input mono" value={value.org} disabled={locked.org}
          onChange={e => onChange({ ...value, org: e.target.value })}
          placeholder="https://dev.azure.com/your-org"
          style={{ opacity: locked.org ? 0.5 : 1 }} />
      </div>

      <div style={{ display: 'flex', gap: 10 }}>
        <div className="field" style={{ flex: 1 }}>
          <label className="field-label"><Icon.Layers size={12} /> Project</label>
          <input className="field-input" value={value.project}
            onChange={e => onChange({ ...value, project: e.target.value })}
            placeholder="Project name" />
        </div>
        <div className="field" style={{ flex: 1 }}>
          <label className="field-label"><Icon.Code size={12} /> Repository</label>
          <input className="field-input mono" value={value.repo}
            onChange={e => onChange({ ...value, repo: e.target.value })}
            placeholder="repo-name" />
        </div>
      </div>

      <div className="field">
        <label className="field-label"><Icon.Shield size={12} /> Personal Access Token</label>
        <input className="field-input mono" type="password" value={value.pat} disabled={locked.pat}
          onChange={e => onChange({ ...value, pat: e.target.value })}
          placeholder="paste PAT here"
          style={{ opacity: locked.pat ? 0.5 : 1 }} />
      </div>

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

  const sameRepo = source.org === target.org && source.project === target.project && source.repo === target.repo;

  return (
    <div className="settings-screen">
      <div className="settings-card" style={{ maxWidth: 820 }}>
        <div className="settings-head">
          <div className="badge"><Icon.Sparkle size={11} />{mode === 'first-run' ? 'First-run setup' : 'Connection settings'}</div>
          <h1>Connect to Azure DevOps</h1>
          <div className="sub">Configure source and target repositories. They can be in different projects or the same project.</div>
        </div>

        <div className="settings-body" style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
          <RepoPanel label="Source Repository" color="var(--blue)"
            value={source} onChange={setSource}
            testState={srcTest.state} testMsg={srcTest.msg}
            onTest={() => testSide('source')} locked={{}} />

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
              onTest={() => testSide('target')} locked={linkOrgPat ? { org: true, pat: true } : {}} />
          </div>
        </div>

        {sameRepo && source.project && (
          <div style={{ margin: '0 28px', padding: '8px 12px', background: 'var(--blue-soft)', borderRadius: 6, fontSize: 12, color: 'var(--blue)', display: 'flex', gap: 6, alignItems: 'center' }}>
            <Icon.Info size={12} /> Both sides point to the same repository — this works exactly like the single-repo mode.
          </div>
        )}

        <div className="settings-foot">
          <div className="secure"><Icon.Lock size={12} /><span>Saved to ./.env — never committed</span></div>
          <div className="right">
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
