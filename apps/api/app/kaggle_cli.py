import asyncio
import os
import shutil
from dataclasses import dataclass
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
    """Narrow, allow-listed wrapper around the official Kaggle CLI.

    Never accepts arbitrary shell strings, never uses shell=True, and never
    returns credential values. The CLI itself handles token/OAuth auth.
    """
    def __init__(self) -> None:
        self.executable = shutil.which(settings.kaggle_cli_path)

    def configured(self) -> bool:
        return bool(
            settings.kaggle_api_token
            or (settings.kaggle_username and settings.kaggle_key)
            or os.getenv("KAGGLE_API_TOKEN")
            or (os.getenv("KAGGLE_USERNAME") and os.getenv("KAGGLE_KEY"))
            or (PathHome.kaggle_access_token_exists())
        )

    async def run(self, args: Sequence[str], timeout: int | None = None) -> CommandResult:
        if not self.executable:
            return CommandResult(False, None, "", "Kaggle CLI is not installed on the API host.")
        safe_args = [str(arg) for arg in args]
        env = os.environ.copy()
        if settings.kaggle_api_token:
            env["KAGGLE_API_TOKEN"] = settings.kaggle_api_token
        if settings.kaggle_username:
            env["KAGGLE_USERNAME"] = settings.kaggle_username
        if settings.kaggle_key:
            env["KAGGLE_KEY"] = settings.kaggle_key
        try:
            proc = await asyncio.create_subprocess_exec(
                self.executable, *safe_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            out, err = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout or settings.kaggle_command_timeout_seconds,
            )
            return CommandResult(
                proc.returncode == 0, proc.returncode,
                out.decode("utf-8", "replace")[-20000:],
                err.decode("utf-8", "replace")[-10000:],
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return CommandResult(False, None, "", "Kaggle CLI command timed out.", True)

class PathHome:
    @staticmethod
    def kaggle_access_token_exists() -> bool:
        from pathlib import Path
        import os
        base = Path(os.getenv("KAGGLE_CONFIG_DIR", Path.home() / ".kaggle"))
        return (base / "access_token").is_file() or (base / "kaggle.json").is_file()

cli = KaggleCLI()
