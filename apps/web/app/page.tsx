const metrics = [
  { label: "CONNECTED PROVIDERS", value: "01", foot: "Kaggle-only phase" },
  { label: "ACTIVE SESSIONS", value: "—", foot: "Awaiting verified API" },
  { label: "COMPUTE QUOTA", value: "Unknown", foot: "Not exposed until verified" },
  { label: "WORKER HEALTH", value: "Pending", foot: "Connection not configured" },
];

export default function Home() {
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark">O</div><span>OMNIGRID</span></div>
        <nav className="nav" aria-label="Main navigation">
          <a className="active" href="/">Overview</a>
          <a href="#providers">Kaggle Provider</a>
          <a href="#sessions">Sessions</a>
          <a href="#jobs">Job Queue</a>
          <a href="#settings">Settings</a>
        </nav>
        <div className="side-note"><strong style={{color:"#dce8f4"}}>PHASE 01 · KAGGLE</strong><br/>This control plane will only expose capabilities verified against supported Kaggle interfaces.</div>
      </aside>
      <main className="main">
        <div className="topbar">
          <div className="eyebrow">Compute control plane / v0.1</div>
          <div className="pill">LOCAL PREVIEW · NOT CONNECTED</div>
        </div>
        <h1>Your compute, one control room.</h1>
        <p className="sub">A cross-device command center for inspecting Kaggle resources, preparing notebook workloads, and tracking execution—with credentials kept on the server.</p>
        <div className="notice"><strong>Availability note:</strong> Kaggle provides temporary, quota-limited notebook compute. This dashboard will not represent Kaggle as a guaranteed 24/7 production host or attempt to bypass provider limits.</div>
        <section className="grid" aria-label="Platform metrics">
          {metrics.map((m) => <div className="card metric" key={m.label}><div className="metric-label">{m.label}</div><div className="metric-value">{m.value}</div><div className="metric-foot">{m.foot}</div></div>)}
        </section>
        <div className="section-head" id="providers"><h2>Provider connection</h2><span className="pill">1 PROVIDER IN SCOPE</span></div>
        <section className="grid">
          <div className="card wide">
            <div className="provider-row"><div><div className="provider-name">Kaggle</div><div className="provider-meta">Notebook compute · CPU / GPU / TPU (availability varies)</div></div><span className="status">NOT CONFIGURED</span></div>
            <p className="card-desc">Connect credentials through the backend environment—not in this browser. The next milestone is a server-side authentication diagnostic and a truthful capability report.</p>
            <div style={{display:"flex",gap:9,flexWrap:"wrap",marginTop:16}}><a className="action primary" href="#settings">Configure backend</a><a className="action" href="https://www.kaggle.com/code" target="_blank" rel="noreferrer">Open Kaggle</a></div>
          </div>
          <div className="card narrow" id="sessions"><div className="card-title">Session manager</div><p className="card-desc">Session creation, cancellation, and status tracking will be enabled only after each operation is verified against the current supported Kaggle API.</p><div className="status" style={{display:"inline-block",marginTop:12}}>CAPABILITY CHECK PENDING</div></div>
        </section>
        <div className="section-head" id="jobs"><h2>Workload queue</h2><span className="pill">NO JOBS YET</span></div>
        <div className="card"><div className="card-title">Ready for the first verified connection</div><p className="card-desc">Planned job states: queued → submitted → running → saving output → completed. Failed and quota-blocked jobs will be reported distinctly; retries will be bounded.</p></div>
        <div className="section-head" id="settings"><h2>Configuration & security</h2></div>
        <div className="card"><div className="card-title">Server-side credentials only</div><p className="card-desc">Set KAGGLE_USERNAME and KAGGLE_KEY in the API host's secret environment. Never paste tokens into the dashboard, commit them to Git, or expose them in browser storage.</p></div>
        <p className="footer">OMNIGRID Kaggle · Phase 1 foundation. This preview displays planned capabilities, not a live Kaggle connection.</p>
      </main>
    </div>
  );
}
