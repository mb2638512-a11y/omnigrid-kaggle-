"use client";

import { useCallback, useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";
type KaggleStatus = { cli_installed: boolean; credentials_configured: boolean; message?: string };
type Job = { id: string; name: string; resource: string; state: string; status_message: string; created_at: string };
type Queue = { queued: number; running: number; completed: number; failed: number };
type Worker = { worker_id: string; role: string; health: "online" | "stale" | "offline"; last_heartbeat_at: string };
type Quota = { verified: boolean; remaining_hours: number | null; limit_hours: number | null; used_hours: number | null; refresh_at: string | null };
type CapacityResource = { resource: string; weekly_continuous_coverage_percent: number | null; equivalent_continuous_workers: number | null; status: string; max_single_session_minutes: number };

export default function Home() {
  const [status, setStatus] = useState<KaggleStatus | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [queue, setQueue] = useState<Queue>({ queued: 0, running: 0, completed: 0, failed: 0 });
  const [workers, setWorkers] = useState<Worker[]>([]);
  const [cpuQuota, setCpuQuota] = useState<Quota | null>(null);
  const [gpuQuota, setGpuQuota] = useState<Quota | null>(null);
  const [tpuQuota, setTpuQuota] = useState<Quota | null>(null);
  const [capacity, setCapacity] = useState<CapacityResource[]>([]);
  const [connection, setConnection] = useState<"loading" | "online" | "offline">("loading");
  const [lastUpdated, setLastUpdated] = useState("Not yet checked");

  const refresh = useCallback(async () => {
    try {
      const [providerResponse, jobsResponse, workersResponse] = await Promise.all([
        fetch(`${API}/api/v1/kaggle/status`, { cache: "no-store" }),
        fetch(`${API}/api/v1/jobs?limit=8`, { cache: "no-store" }),
        fetch(`${API}/api/v1/scheduler/workers`, { cache: "no-store" }),
      ]);
      if (!providerResponse.ok || !jobsResponse.ok || !workersResponse.ok) throw new Error("API request failed");
      const provider = await providerResponse.json();
      const jobData = await jobsResponse.json();
      const workerData = await workersResponse.json();
      setStatus(provider);
      setJobs(jobData.items || []);
      setQueue(jobData.queue || { queued: 0, running: 0, completed: 0, failed: 0 });
      setWorkers(workerData.items || []);
      setConnection("online");
      setLastUpdated(new Date().toLocaleTimeString());
    } catch {
      setConnection("offline");
      setStatus(null);
    }
  }, []);

  const refreshQuota = useCallback(async () => {
    try {
      const [cpuResponse, gpuResponse, tpuResponse, capacityResponse] = await Promise.all([
        fetch(`${API}/api/v1/kaggle/quota?resource=cpu`, { cache: "no-store" }),
        fetch(`${API}/api/v1/kaggle/quota?resource=gpu`, { cache: "no-store" }),
        fetch(`${API}/api/v1/kaggle/quota?resource=tpu`, { cache: "no-store" }),
        fetch(`${API}/api/v1/kaggle/capacity`, { cache: "no-store" }),
      ]);
      if (!cpuResponse.ok || !gpuResponse.ok || !tpuResponse.ok || !capacityResponse.ok) throw new Error("Quota request failed");
      setCpuQuota(await cpuResponse.json());
      setGpuQuota(await gpuResponse.json());
      setTpuQuota(await tpuResponse.json());
      const capacityData = await capacityResponse.json();
      setCapacity(capacityData.resources || []);
    } catch {
      setCpuQuota(null);
      setGpuQuota(null);
      setTpuQuota(null);
      setCapacity([]);
    }
  }, []);

  useEffect(() => {
    void refreshQuota();
    const timer = window.setInterval(() => void refreshQuota(), 300000);
    return () => window.clearInterval(timer);
  }, [refreshQuota]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 15000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const providerReady = Boolean(status?.cli_installed && status?.credentials_configured);
  const metrics = [
    { label: "PROVIDER CONNECTION", value: connection === "offline" ? "Offline" : providerReady ? "Configured" : "Pending", foot: status?.cli_installed ? "Kaggle CLI installed" : "CLI not verified" },
    { label: "QUEUED WORKLOADS", value: String(queue.queued), foot: "Persisted jobs waiting" },
    { label: "RUNNING WORKLOADS", value: String(queue.running), foot: "No dispatch worker enabled" },
    { label: "SCHEDULER WORKERS", value: String(workers.filter((worker) => worker.health === "online").length), foot: String(workers.filter((worker) => worker.health === "stale").length) + " stale · " + workers.length + " registered" },
  ];

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark">O</div><span>OMNIGRID</span></div>
        <nav className="nav" aria-label="Main navigation">
          <a className="active" href="/">Overview</a><a href="#providers">Providers</a><a href="#sessions">Workers</a><a href="#jobs">Job Queue</a><a href="#settings">Settings</a>
        </nav>
        <div className="side-note"><strong style={{color:"#dce8f4"}}>CONTROL PLANE</strong><br/>Live API state is shown here. Compute dispatch stays disabled until a provider execution lifecycle is verified.</div>
      </aside>
      <main className="main">
        <div className="topbar"><div className="eyebrow">Compute control plane / v0.2</div><div className={`pill ${connection === "online" ? "pill-online" : ""}`}>{connection === "online" ? "API CONNECTED" : connection === "offline" ? "API UNREACHABLE" : "CONNECTING…"}</div></div>
        <div className="hero-row"><div><h1>Your compute, one control room.</h1><p className="sub">A provider-neutral command center for job intake, quota visibility and worker orchestration. The control plane stays independent from temporary compute sessions.</p></div><button className="action" onClick={() => void refresh()}>Refresh data ↻</button></div>
        <div className="notice"><strong>24/7 architecture:</strong> The queue and gateway must run on stable infrastructure. Kaggle is a quota-limited batch worker—not an unlimited, always-on host. Unknown quota is displayed as unknown, never guessed.</div>
        <section className="grid" aria-label="Platform metrics">{metrics.map((m) => <div className="card metric" key={m.label}><div className="metric-label">{m.label}</div><div className="metric-value">{m.value}</div><div className="metric-foot">{m.foot}</div></div>)}</section>
        <div className="section-head" id="providers"><h2>Provider connection</h2><span className="pill">PHASE 01 · KAGGLE</span></div>
        <section className="grid">
          <div className="card wide">
            <div className="provider-row"><div><div className="provider-name">Kaggle</div><div className="provider-meta">Notebook compute · CPU / GPU / TPU (availability varies)</div></div><span className={`status ${providerReady ? "ok" : ""}`}>{connection === "offline" ? "API OFFLINE" : providerReady ? "CREDENTIALS DETECTED" : "NOT READY"}</span></div>
            <div className="provider-details"><div><span>CLI installed</span><strong>{status ? (status.cli_installed ? "Yes" : "No") : "—"}</strong></div><div><span>Credentials detected</span><strong>{status ? (status.credentials_configured ? "Yes" : "No") : "—"}</strong></div><div><span>CPU quota</span><strong>{cpuQuota?.verified ? `${cpuQuota.remaining_hours}h remaining` : "Unknown"}</strong></div><div><span>CPU weekly 24/7 coverage</span><strong>{capacity.find((item) => item.resource === "cpu")?.weekly_continuous_coverage_percent != null ? `${capacity.find((item) => item.resource === "cpu")!.weekly_continuous_coverage_percent!.toFixed(1)}%` : "Unknown"}</strong></div><div><span>GPU quota</span><strong>{gpuQuota?.verified ? `${gpuQuota.remaining_hours}h remaining` : "Unknown"}</strong></div><div><span>GPU weekly 24/7 coverage</span><strong>{capacity.find((item) => item.resource === "gpu")?.weekly_continuous_coverage_percent != null ? `${capacity.find((item) => item.resource === "gpu")!.weekly_continuous_coverage_percent!.toFixed(1)}%` : "Unknown"}</strong></div><div><span>TPU quota</span><strong>{tpuQuota?.verified ? `${tpuQuota.remaining_hours}h remaining` : "Unknown"}</strong></div><div><span>TPU weekly 24/7 coverage</span><strong>{capacity.find((item) => item.resource === "tpu")?.weekly_continuous_coverage_percent != null ? `${capacity.find((item) => item.resource === "tpu")!.weekly_continuous_coverage_percent!.toFixed(1)}%` : "Unknown"}</strong></div><div><span>Interactive session control</span><strong>Not supported by verified adapter</strong></div></div>
            <p className="card-desc">{status?.message || "Configure Kaggle credentials on the API host. Never paste tokens into this browser."}</p>
            <div className="actions"><a className="action primary" href="#settings">Setup instructions</a><a className="action" href="https://www.kaggle.com/code" target="_blank" rel="noreferrer">Open Kaggle ↗</a></div>
          </div>
          <div className="card narrow" id="sessions"><div className="card-title">Worker orchestration</div><div className="big-number">{workers.filter((worker) => worker.health === "online").length} online</div><p className="card-desc">Scheduler heartbeat monitoring is active. Provider dispatch remains disabled until Kaggle execution and quota behavior are verified.</p><div className="job-list">{workers.length ? workers.map((worker) => <div className="job-row" key={worker.worker_id}><div><strong>{worker.worker_id}</strong><span>{worker.role.toUpperCase()} · {new Date(worker.last_heartbeat_at).toLocaleTimeString()}</span></div><span className="status">{worker.health.toUpperCase()}</span></div>) : <p className="card-desc">No heartbeat received yet. Start the Compose worker to register it here.</p>}</div><span className="status">DISPATCH DISABLED</span></div>
        </section>
        <div className="section-head" id="jobs"><h2>Durable workload queue</h2><span className="pill">{jobs.length} RECENT JOBS</span></div>
        <div className="grid queue-stats"><div className="card queue-stat"><span>Queued</span><strong>{queue.queued}</strong></div><div className="card queue-stat"><span>Running</span><strong>{queue.running}</strong></div><div className="card queue-stat"><span>Completed</span><strong>{queue.completed}</strong></div><div className="card queue-stat"><span>Failed</span><strong>{queue.failed}</strong></div></div>
        <div className="card jobs-card">{jobs.length ? <div className="job-list">{jobs.map((job) => <div className="job-row" key={job.id}><div><strong>{job.name}</strong><span>{job.resource.toUpperCase()} · {new Date(job.created_at).toLocaleString()}</span><small>{job.status_message}</small></div><span className="status">{job.state.toUpperCase()}</span></div>)}</div> : <><div className="card-title">No workloads submitted yet</div><p className="card-desc">The API supports durable job intake, idempotency keys, queue inspection and cancellation before dispatch. Jobs remain queued until a real provider adapter and scheduler are enabled.</p></>}</div>
        <div className="section-head" id="settings"><h2>Operations & security</h2></div>
        <div className="card"><div className="card-title">Server-side credentials only</div><p className="card-desc">Set Kaggle credentials in the API host's secret environment. Public multi-user authentication is not implemented yet. Do not expose this API publicly until authentication, tenant isolation, rate limits and secret management are in place.</p></div>
        <p className="footer">Last API refresh: {lastUpdated}. Queue persistence, scheduler heartbeat monitoring and read-only quota lookup are available; Kaggle dispatch and production authentication are not yet enabled.</p>
      </main>
    </div>
  );
}
