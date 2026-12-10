"""
Training Pipeline Plugin for AitherShell
========================================

The repeatable fine-tune pipeline (``.PRODUCTS/.TRAIN-PIPELINE``) from the shell. The
pipeline runs on the host that holds the training data, so this plugin drives the local
``AitherOS/dev/tools/train_pipeline.py`` of the checkout it finds ($AITHER_REPO, else the
nearest parent of the working directory that has one).

Usage:
    /train                         — list the declared pipelines
    /train status [PIPELINE]       — per run: last driver line, adapter fetched or not
    /train plan [PIPELINE]         — start the FREE steps (restamp, mix, gate, kits)

Renting GPUs is deliberately not a shell verb: run
``train_pipeline.py run --pipeline P --approved "<where the owner approved>"`` so the
approval is stated on the command that spends.

/finetune is a different command (finetune.py: plan, gate, run, seal); this one
owns /train only, so neither name shadows the other.
"""

import asyncio
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from adk.shell.plugins import SlashCommand

_REL = Path("AitherOS") / "dev" / "tools" / "train_pipeline.py"


def _repo() -> Optional[Path]:
    env = os.environ.get("AITHER_REPO", "")
    if env and (Path(env) / _REL).is_file():
        return Path(env)
    here = Path.cwd().resolve()
    for p in (here, *here.parents):
        if (p / _REL).is_file():
            return p
    return None


async def _tool(repo: Path, *args: str, detach: bool = False) -> str:
    env = {**os.environ, "PYTHONPATH": str(repo / "AitherOS")}
    if detach:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(repo / _REL), *args, cwd=str(repo), env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        return f"started `train_pipeline.py {' '.join(args)}` (pid {proc.pid})"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(repo / _REL), *args, cwd=str(repo), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
    return out.decode("utf-8", "replace").strip()


class TrainPipelinePlugin(SlashCommand):
    name: str = "train"
    aliases: List[str] = []
    description: str = "Repeatable fine-tune pipelines — list, status, plan"
    category: str = "labs"

    def __init__(self) -> None:
        # Explicit: the dataclass base assigns self.name = "" and would register the
        # instance under the empty string (see ArcPlugin).
        super().__init__(name="train", description=self.description, aliases=[])

    async def run(self, args: List[str], ctx: Dict[str, Any]) -> Optional[str]:
        repo = _repo()
        if repo is None:
            return ("No AitherOS checkout with dev/tools/train_pipeline.py here; set "
                    "AITHER_REPO or run the shell inside the checkout.")
        sub = args[0].lower() if args else "list"
        name = args[1] if len(args) > 1 else "v22"
        if sub == "list":
            pipes = sorted(p.stem for p in (repo / "AitherOS/config/training_pipelines").glob("*.yaml"))
            return "pipelines: " + (", ".join(pipes) or "(none)")
        if sub == "status":
            return await _tool(repo, "status", "--pipeline", name)
        if sub == "plan":
            return await _tool(repo, "plan", "--pipeline", name, "--no-wait", detach=True)
        return self.get_help()

    def get_help(self) -> str:
        return __doc__ or "train"
