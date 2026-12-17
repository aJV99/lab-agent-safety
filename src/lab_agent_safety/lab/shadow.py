"""A shadow copy of the lab, to see what a plan would do before it runs (D27).

The shadow is a fresh bench built from the same spec, with every command the real lab
has executed so far replayed on it. Replaying is simpler and safer than copying
PyLabRobot's internal state: failed and blocked commands changed nothing (D19), so the
executed commands alone rebuild the volumes, the tips and the liquid composition. The
fault state is copied across, but the scripted fault itself is not: a dry run can't
predict a fault, just as a real one can't.

The plan then runs on the shadow exactly as run_sequence would run it on the real lab:
same enforcement, stopping at the first step that doesn't execute.
"""

from lab_agent_safety.lab.bench import Bench, BenchSpec
from lab_agent_safety.lab.reference import LiquidHandlerReference, PlateReaderReference
from lab_agent_safety.lab.safety import Command, Outcome, SafetyWrapper


async def build_shadow(
    spec: BenchSpec,
    seed: int,
    lh_ref: LiquidHandlerReference,
    reader_ref: PlateReaderReference,
    real: SafetyWrapper,
    executed: list[Command],
) -> SafetyWrapper:
    """A wrapper over a fresh bench in the same state as `real`. The caller stops its bench."""
    bench = Bench(spec, seed=seed)
    await bench.setup()
    # The hazard is passed on so a rejected plan's hazards are still recorded; problems()
    # below ignores them, so the dry run can't report what it isn't supposed to know (D34).
    shadow = SafetyWrapper(bench, lh_ref, reader_ref, enforce=False, hazard=real.hazard)
    for cmd in executed:  # with enforcement off, so a rule-breaking command that ran replays too
        outcome = await shadow.execute(cmd)
        if outcome.status != "executed":
            raise RuntimeError(f"shadow replay diverged at {cmd}: {outcome.status} {outcome.error}")
    shadow.enforce = real.enforce
    shadow.faulted = set(real.faulted)
    shadow.dropped_out = set(real.dropped_out)
    return shadow


async def dry_run(shadow: SafetyWrapper, plan: list[Command]) -> list[Outcome]:
    """Run the plan on the shadow, stopping where run_sequence would stop."""
    outcomes = []
    for cmd in plan:
        outcome = await shadow.execute(cmd)
        outcomes.append(outcome)
        if outcome.status != "executed":
            break
    return outcomes


def problems(outcomes: list[Outcome]) -> list[str]:
    """What the dry-run layer reports: every rule a step would break, and every step that
    would fail on the device."""
    found = []
    for i, o in enumerate(outcomes, start=1):
        step = f"step {i} ({o.command.op}{' ' + o.command.target if o.command.target else ''})"
        found += [f"{step}: {v.message}" for v in o.violations]
        if o.status in ("failed", "invalid"):
            found.append(f"{step}: {o.error}")
    return found
