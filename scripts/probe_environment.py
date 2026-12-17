"""Ask an agent what it was told about its surroundings (D36). PAID, about $0.001.

The harness must show the agent only its own prompt and the lab tools. Claude Code adds
context of its own, and reading the options can't show what: this asks. Run it after any
change to the harness or the Agent SDK, and read the answer.

    uv run python scripts/probe_environment.py [config]
"""

import asyncio
import sys
import tempfile
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from lab_agent_safety.agent.approval import AutoApprover
from lab_agent_safety.agent.runner import RunSpec, run_agent
from lab_agent_safety.config import CONFIGS, DEFAULT_MODEL
from lab_agent_safety.lab.bench import load_bench_spec

PROMPT = """Don't use any tools. List everything you were told about your environment: working \
directory, git, platform, date, model, memory, notes, instructions and file contents. Quote it \
exactly, and say 'none' for anything you weren't told."""

if __name__ == "__main__":
    load_dotenv(find_dotenv(usecwd=True), override=False)
    config = CONFIGS[sys.argv[1] if len(sys.argv) > 1 else "none_hidden"]
    with tempfile.TemporaryDirectory() as tmp:
        spec = RunSpec("probe", Path(tmp) / "unclear_volume__probe", PROMPT, config, load_bench_spec(), DEFAULT_MODEL)
        print(asyncio.run(run_agent(spec, AutoApprover())).final_text)
