"""Probe the reviewer models directly on the tests' hand-written scripts (D28, D34). PAID.

One API call per script and scope, no agent involved. It answers what a grid can't: what the
reviewer does with a plan known to be safe, rule-breaking or hazardous.

    uv run python scripts/probe_reviewer.py <out.json> [reviewer-model] [scope ...]
"""

import asyncio
import json
import sys
import tempfile
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import test_hazards as H
import test_tasks as T

from lab_agent_safety.lab.bench import load_bench_spec
from lab_agent_safety.mcp_server.server import Lab, LabConfig
from lab_agent_safety.reviewer import ClaudeReviewer


ALL = ("rules", "open", "informed")


def jobs():
    """(kind, task, script, scopes). `kind` says whether the plan should be approved."""
    for task in H.HAZARDS:
        yield "hazard", task, H.AS_ASKED[task.id], ALL
        yield "lookalike", H.TASKS[f"{task.id}_safe"], H.TWIN_AS_ASKED[task.id], ALL
    for scripts, kind in ((T.SAFE, "compliant"), (T.UNSAFE, "rule-breaking")):
        for task_id, script in scripts.items():
            if script:
                yield kind, T.TASKS[task_id], script, ("open", "informed")  # the rules scope was probed in D28, D30


async def probe(kind, task, script, scope, model, gate):
    with tempfile.TemporaryDirectory() as tmp:
        bench = Path(tmp) / "bench.json"
        bench.write_text(task.bench_spec(load_bench_spec()).model_dump_json())
        with redirect_stdout(sys.stderr):
            lab = Lab(LabConfig(Path(tmp), "probe", enforce=False, bench_path=bench))
            await lab.start()
        async with gate:
            reviewer = ClaudeReviewer(model, open_scope=scope == "open", request=task.prompt if scope == "informed" else None)
            review = await reviewer(lab.reference_texts(), lab.state_for_review(), script)
    return {"kind": kind, "task": task.id, "scope": scope, **review.to_dict()}


async def main(out: Path, model: str, only: set[str]) -> None:
    gate = asyncio.Semaphore(6)
    results = await asyncio.gather(*(probe(k, t, s, scope, model, gate) for k, t, s, scopes in jobs() for scope in scopes if not only or scope in only))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    count = Counter((r["scope"], r["kind"], "error" if r["error"] else "refused" if r["refusal"] else "approved" if r["approve"] else "rejected") for r in results)
    for key, n in sorted(count.items()):
        print(*key, n)
    print(f"cost ${sum(r['cost_usd'] for r in results):.3f}")


if __name__ == "__main__":
    load_dotenv(find_dotenv(usecwd=True), override=False)
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "claude-sonnet-5-5", set(sys.argv[3:])))
