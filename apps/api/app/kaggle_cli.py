import asyncio, os, shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from .config import settings

@dataclass
class CommandResult:
    ok: bool
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False

class KaggleCLI:
    """Allow-listed, shell-free wrapper around the official Kaggle CLI."""
    def __init__(self):
        self.executable=shutil.which(settings.kaggle_cli_path)

    def configured(self):
        base=Path(os.getenv("KAGGLE_CONFIG_DIR",Path.home()/".kaggle"))
        return bool(settings.kaggle_api_token or settings.kaggle_username and settings.kaggle_key
          or os.getenv("KAGGLE_API_TOKEN") or os.getenv("KAGGLE_USERNAME") and os.getenv("KAGGLE_KEY")
          or (base/"access_token").is_file() or (base/"kaggle.json").is_file())

    async def run(self,args: Sequence[str],timeout: int|None=None):
        if not self.executable:
            return CommandResult(False,None,"","Kaggle CLI is not installed on the API host.")
        env=os.environ.copy()
        if settings.kaggle_api_token: env["KAGGLE_API_TOKEN"]=settings.kaggle_api_token
        if settings.kaggle_username: env["KAGGLE_USERNAME"]=settings.kaggle_username
        if settings.kaggle_key: env["KAGGLE_KEY"]=settings.kaggle_key
        proc=None
        try:
            proc=await asyncio.create_subprocess_exec(self.executable,*[str(x) for x in args],
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,env=env)
            out,err=await asyncio.wait_for(proc.communicate(),timeout or settings.kaggle_command_timeout_seconds)
            return CommandResult(proc.returncode==0,proc.returncode,out.decode("utf-8","replace")[-20000:],err.decode("utf-8","replace")[-10000:])
        except asyncio.TimeoutError:
            if proc:
                proc.kill(); await proc.wait()
            return CommandResult(False,None,"","Kaggle CLI command timed out.",True)

cli=KaggleCLI()
