import re
from fastapi import APIRouter, HTTPException, Query
from .kaggle_cli import cli
from .db import audit, recent_events

router=APIRouter(prefix="/api/v1")
KERNEL_REF=re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

@router.get("/kaggle/status")
async def kaggle_status():
    installed=bool(cli.executable)
    return {"provider":"kaggle","cli_installed":installed,"credentials_configured":cli.configured(),
      "connection":"not_checked","capabilities":{"authentication":"not_checked",
      "kernel_list":"available" if installed else "unavailable","kernel_status":"cli_supported" if installed else "unavailable",
      "kernel_logs":"cli_supported" if installed else "unavailable","kernel_push":"supported_but_not_enabled",
      "quota":"not_verified","interactive_session_start_stop":"not_exposed_by_verified_cli_contract"},
      "message":"Run diagnostics to verify authentication. Quota and interactive session controls are not assumed."}

@router.post("/kaggle/diagnostics")
async def kaggle_diagnostics():
    if not cli.executable:
        return {"provider":"kaggle","cli_installed":False,"credentials_configured":cli.configured(),
          "authenticated":None,"message":"Kaggle CLI is not installed on this API host."}
    version=await cli.run(["--version"])
    auth=await cli.run(["kernels","list","--mine","--page","1"],60)
    audit("kaggle.diagnostics","provider:kaggle",{"authenticated":auth.ok,"version_check_ok":version.ok})
    return {"provider":"kaggle","cli_installed":True,"credentials_configured":cli.configured(),
      "authenticated":auth.ok,"cli_version":version.stdout.strip() if version.ok else None,
      "capabilities":{"kernel_list":"verified" if auth.ok else "failed","kernel_status":"cli_supported",
      "kernel_logs":"cli_supported","kernel_push":"supported_but_not_enabled","quota":"not_verified",
      "interactive_session_start_stop":"not_exposed_by_verified_cli_contract"},
      "message":"Authentication check succeeded." if auth.ok else "Authentication failed; verify server-side credentials.",
      "error":None if auth.ok else (auth.stderr or auth.stdout)[-1500:]}

@router.get("/kaggle/kernels")
async def list_kernels(page:int=Query(1,ge=1,le=100)):
    r=await cli.run(["kernels","list","--mine","--page",str(page)],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kaggle kernel listing failed","stderr":r.stderr[-1500:]})
    audit("kaggle.kernels.list","provider:kaggle",{"page":page})
    return {"page":page,"output":r.stdout}

@router.get("/kaggle/kernels/{owner}/{slug}/status")
async def kernel_status(owner:str,slug:str):
    ref=f"{owner}/{slug}"
    if not KERNEL_REF.fullmatch(ref): raise HTTPException(400,"Invalid Kaggle kernel reference")
    r=await cli.run(["kernels","status",ref],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kernel status lookup failed","stderr":r.stderr[-1500:]})
    return {"kernel":ref,"output":r.stdout}

@router.get("/kaggle/kernels/{owner}/{slug}/logs")
async def kernel_logs(owner:str,slug:str):
    ref=f"{owner}/{slug}"
    if not KERNEL_REF.fullmatch(ref): raise HTTPException(400,"Invalid Kaggle kernel reference")
    r=await cli.run(["kernels","logs",ref],60)
    if not r.ok: raise HTTPException(503,detail={"message":"Kernel logs unavailable","stderr":r.stderr[-1500:]})
    return {"kernel":ref,"output":r.stdout}

@router.get("/audit")
async def audit_log(limit:int=Query(50,ge=1,le=200)):
    return {"items":recent_events(limit)}
