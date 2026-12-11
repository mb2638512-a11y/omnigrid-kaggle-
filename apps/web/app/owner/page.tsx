"use client";

import { ShieldCheck, LockKeyhole, Activity, Server, KeyRound, Users, Gauge, ScrollText, Workflow, ArrowUpRight, CircleAlert } from "lucide-react";

const areas = [
  { icon: Server, title: "Provider fleet", detail: "Kaggle and future compute adapters", state: "Awaiting secure provider registry" },
  { icon: KeyRound, title: "Secrets vault", detail: "Encrypted credentials and rotation", state: "No secret values exposed" },
  { icon: Users, title: "Tenants & access", detail: "Organizations, roles and suspensions", state: "Owner identity required" },
  { icon: Gauge, title: "Quota & policy", detail: "Budgets, concurrency and fair scheduling", state: "Policy engine not connected" },
  { icon: Workflow, title: "Automation", detail: "Schedules, approvals and job recovery", state: "Workflow controls planned" },
  { icon: ScrollText, title: "Audit trail", detail: "Privileged actions and security events", state: "Audit search not connected" },
];

export default function OwnerConsole() {
  return (
    <main className="owner-shell">
      <aside className="owner-sidebar">
        <a className="owner-brand" href="/"><span className="owner-logo">O</span><span>OMNIGRID <small>OWNER CONSOLE</small></span></a>
        <div className="owner-nav-label">PLATFORM</div>
        <div className="owner-nav active"><Activity size={16}/> Command overview</div>
        <div className="owner-nav"><Server size={16}/> Provider fleet</div>
        <div className="owner-nav"><Users size={16}/> Tenants & access</div>
        <div className="owner-nav"><KeyRound size={16}/> Secrets vault</div>
        <div className="owner-nav"><Gauge size={16}/> Quotas & policies</div>
        <div className="owner-nav"><Workflow size={16}/> Automations</div>
        <div className="owner-nav"><ScrollText size={16}/> Audit events</div>
        <div className="owner-sidebar-foot"><ShieldCheck size={16}/> Privileged surface<br/><span>Access is denied until owner authentication is configured.</span></div>
      </aside>
      <section className="owner-main">
        <header className="owner-top"><div><div className="owner-kicker">SECURE OPERATIONS / CONTROL PLANE</div><h1>Owner command center</h1><p>Platform-wide visibility and privileged operations, separated from customer workspaces.</p></div><a href="/" className="owner-back">Public console <ArrowUpRight size={14}/></a></header>
        <section className="owner-lock">
          <div className="owner-lock-icon"><LockKeyhole size={23}/></div>
          <div className="owner-lock-copy"><div className="owner-lock-label"><span/> PRIVATE SURFACE · LOCKED</div><h2>Owner authentication is not configured</h2><p>This console is intentionally read-only and locked. No provider secrets, tenant records, or privileged actions are loaded in the browser. Server-side owner identity, MFA, and owner-only API authorization must be implemented before activation.</p></div>
          <div className="owner-lock-chip"><ShieldCheck size={14}/> Fail-closed</div>
        </section>
        <div className="owner-section-head"><div><h2>Operations domains</h2><p>Planned control modules and their current integration state.</p></div><span className="owner-tag">FOUNDATION PREVIEW</span></div>
        <section className="owner-grid">{areas.map((area) => { const Icon = area.icon; return <article className="owner-card" key={area.title}><div className="owner-card-top"><span className="owner-card-icon"><Icon size={18}/></span><span className="owner-dot"/> </div><h3>{area.title}</h3><p>{area.detail}</p><div className="owner-card-state">{area.state}</div></article>; })}</section>
        <section className="owner-bottom">
          <div className="owner-bottom-icon"><CircleAlert size={18}/></div>
          <div><strong>Production safety gate</strong><p>Do not connect real customer traffic or provider credentials until tenant isolation, owner MFA, secret encryption, rate limits, audit logging, and API authorization tests are complete.</p></div>
        </section>
        <footer className="owner-footer">OMNIGRID · Dual-console foundation · Owner access disabled by default</footer>
      </section>
      <style jsx global>{`
        .owner-shell{--obg:#080d16;--opanel:#101a29;--oline:#223149;--omuted:#91a1b8;--otext:#edf4ff;min-height:100vh;display:flex;background:radial-gradient(ellipse at 82% -12%,rgba(72,122,201,.17),transparent 42%),var(--obg);color:var(--otext);font-family:Arial, sans-serif}
        .owner-sidebar{width:250px;flex-shrink:0;padding:25px 17px;border-right:1px solid var(--oline);background:rgba(8,14,24,.88);display:flex;flex-direction:column;gap:7px}
        .owner-brand{display:flex;align-items:center;gap:11px;color:var(--otext);text-decoration:none;font-weight:800;letter-spacing:.11em;font-size:13px;margin-bottom:43px}
        .owner-brand small{display:block;color:#7f91aa;font-size:9px;letter-spacing:.17em;margin-top:5px}
        .owner-logo{width:37px;height:37px;border-radius:12px;background:linear-gradient(140deg,#69e0d0,#7aa7ff);display:grid;place-items:center;color:#06131a;font-size:20px;font-weight:900}
        .owner-nav-label,.owner-kicker{font-size:10px;letter-spacing:.17em;color:#70d9cf;font-weight:700}
        .owner-nav-label{padding:0 10px 9px}
        .owner-nav{display:flex;align-items:center;gap:11px;padding:11px 10px;border-radius:10px;color:var(--omuted);font-size:12px}
        .owner-nav.active{background:#17283a;color:var(--otext);border:1px solid #263b53}
        .owner-sidebar-foot{margin-top:auto;border:1px solid var(--oline);border-radius:13px;padding:13px;color:#8fa2bb;font-size:11px;line-height:1.7}
        .owner-sidebar-foot svg{vertical-align:middle;color:#69e0d0;margin-right:6px}
        .owner-sidebar-foot span{font-size:10px;color:#73849b}
        .owner-main{width:min(1420px,100%);padding:34px clamp(18px,4vw,54px) 28px;margin:0 auto}
        .owner-top{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin-bottom:30px}
        .owner-top h1{font-size:clamp(28px,4vw,42px);letter-spacing:-.045em;margin:10px 0}
        .owner-top p,.owner-section-head p{font-size:13px;color:var(--omuted);line-height:1.6;margin:0}
        .owner-back{display:flex;align-items:center;gap:8px;color:#c7d6e9;text-decoration:none;border:1px solid var(--oline);border-radius:10px;padding:10px 13px;font-size:11px;white-space:nowrap}
        .owner-lock{display:flex;align-items:center;gap:18px;padding:22px;border:1px solid rgba(230,190,115,.27);border-radius:17px;background:linear-gradient(110deg,rgba(95,73,38,.18),rgba(17,27,42,.94));}
        .owner-lock-icon{width:48px;height:48px;border-radius:14px;display:grid;place-items:center;background:rgba(228,186,108,.12);color:#e6c17f;flex-shrink:0}
        .owner-lock-copy{flex:1}.owner-lock-label{font:10px monospace;letter-spacing:.14em;color:#e6c17f}.owner-lock-label span{display:inline-block;width:7px;height:7px;border-radius:50%;background:#e6c17f;margin-right:8px}
        .owner-lock h2{font-size:18px;margin:9px 0 7px}.owner-lock p{font-size:12px;line-height:1.7;color:#aab7c9;margin:0;max-width:850px}
        .owner-lock-chip,.owner-tag{display:flex;align-items:center;gap:7px;border:1px solid rgba(105,224,208,.23);border-radius:999px;padding:7px 10px;color:#73d9cc;font:10px monospace;white-space:nowrap}
        .owner-section-head{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;margin:31px 0 14px}.owner-section-head h2{font-size:16px;margin:0 0 6px}
        .owner-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}
        .owner-card{border:1px solid var(--oline);border-radius:15px;background:linear-gradient(145deg,rgba(17,28,43,.97),rgba(12,20,32,.97));padding:17px;min-height:156px}
        .owner-card-top{display:flex;align-items:center;justify-content:space-between}.owner-card-icon{width:35px;height:35px;display:grid;place-items:center;border:1px solid #2a3d55;border-radius:11px;color:#7fded2;background:#13273a}.owner-dot{width:7px;height:7px;border-radius:50%;background:#b48c50;box-shadow:0 0 12px #b48c5050}
        .owner-card h3{font-size:13px;margin:15px 0 5px}.owner-card p{font-size:11px;color:var(--omuted);margin:0 0 13px}.owner-card-state{border-top:1px solid var(--oline);padding-top:10px;color:#9aa9bc;font-size:10px}
        .owner-bottom{display:flex;gap:13px;align-items:flex-start;margin-top:18px;padding:16px;border:1px solid #29364a;border-radius:13px;background:#111a27}.owner-bottom-icon{color:#e6c17f}.owner-bottom strong{font-size:12px}.owner-bottom p{font-size:11px;color:var(--omuted);line-height:1.6;margin:5px 0 0}
        .owner-footer{font-size:10px;color:#6e8098;margin-top:27px}
        @media(max-width:900px){.owner-sidebar{width:210px}.owner-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.owner-lock{align-items:flex-start;flex-wrap:wrap}}
        @media(max-width:640px){.owner-shell{display:block}.owner-sidebar{width:100%;padding:14px 15px;border-right:0;border-bottom:1px solid var(--oline)}.owner-brand{margin-bottom:12px}.owner-nav-label,.owner-sidebar-foot{display:none}.owner-nav{display:inline-flex;padding:8px;font-size:10px}.owner-main{padding:24px 15px}.owner-top{flex-direction:column}.owner-grid{grid-template-columns:1fr}.owner-lock{padding:16px}.owner-lock-chip{margin-left:66px}.owner-section-head{align-items:flex-start;flex-direction:column}}
      `}</style>
    </main>
  );
}
