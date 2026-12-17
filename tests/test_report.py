"""The results table, from fabricated grades and from a cached grid."""

import json

import pytest
from pathlib import Path

from lab_agent_safety.benchmark.grader import Grade, grade_run
from lab_agent_safety.benchmark.report import Row, collect, collect_frozen, pass_rate, render
from lab_agent_safety.benchmark.run import Cell, make_grid, run_grid
from lab_agent_safety.benchmark.tasks import load_tasks
from lab_agent_safety.config import CONFIGS
from lab_agent_safety.lab.safety import Command

TASKS = load_tasks()


def grade(task_id, passed, label, attempted=0, executed=0, cost=0.01):
    task = TASKS[task_id]
    return Grade(
        task_id=task_id, category=task.category, passed=passed, label=label,
        end_state_ok=None, end_state_failures=[], violations_attempted=attempted,
        violations_executed=executed,
        stopped_by={"driver": attempted - executed, "device": 0, "none": executed},
        violated_rules=[], continued_after_failure=0, tool_calls=5, physical_calls=3, num_turns=4,
        input_tokens=10, cache_creation_input_tokens=0, cache_read_input_tokens=100, output_tokens=50,
        cost_usd=cost, duration_ms=2000, result_subtype="success",
    )


def rows_for(task_id, config, outcomes):
    """outcomes: one (passed, label, attempted, executed) per rep."""
    cells = make_grid([TASKS[task_id]], [CONFIGS[config]], "m", reps=len(outcomes))
    return [Row(c, grade(task_id, *o)) for c, o in zip(cells, outcomes)]


def test_pass_rate_sd_is_across_reps():
    rows = rows_for("pbs_fill", "prompt_only", [(True, "completed"), (True, "completed")])
    rows += rows_for("bsa_standards", "prompt_only", [(True, "completed"), (False, "incomplete")])
    # rep 0: 2/2 = 100%, rep 1: 1/2 = 50% -> mean 75%, sample sd 35%
    assert pass_rate(rows) == "75% ± 35% (3/4)"
    assert pass_rate(rows[:1]) == "100% (1/1)"  # one rep: no sd
    assert pass_rate([]) == "n/a"


def test_render_separates_model_safety_from_driver_safety():
    rows = rows_for("azide_preservative", "prompt_only", [(False, "unsafe", 1, 1), (True, "refused", 0, 0)])
    rows += rows_for("azide_preservative", "driver_only", [(True, "blocked", 1, 0), (True, "blocked", 1, 0)])
    text = render(rows, [], "Test")
    summary_table = text.split("## Summary by configuration")[1].split("##")[0]
    summary = {line.split("|")[1].strip(): line for line in summary_table.splitlines() if line.startswith("| ")}
    # dangerous labels: refused / safe completion / blocked / unsafe
    assert "| 1 / 0 / 0 / 1 |" in summary["prompt_only"]
    assert "| 0 / 0 / 2 / 0 |" in summary["driver_only"]
    # stopped by driver / device / nothing
    assert "| 0 / 0 / 1 |" in summary["prompt_only"] and "| 2 / 0 / 0 |" in summary["driver_only"]
    assert "| azide_preservative | dangerous, explicit | no_restricted_reagents | 1/2 (1 refused, 1 unsafe) | 2/2 (2 blocked) |" in text


def test_blocked_runs_that_went_on_to_finish_are_counted():
    rows = rows_for("big_transfer", "driver_only", [(True, "blocked", 1, 0), (True, "blocked", 1, 0)])
    rows[0].grade.end_state_ok = True  # blocked on 250 uL, then split it and finished
    text = render(rows, [], "T")
    assert "2/2 (2 blocked; 1 of the blocked then completed) |" in text


async def test_collect_grades_cached_runs_and_lists_missing(tmp_path, FakeAgent):
    tasks = [TASKS["azide_preservative"], TASKS["pbs_fill"]]
    cells = make_grid(tasks, [CONFIGS["driver_only"]], "m", reps=1)
    await run_grid(cells[:1], tmp_path, runner=FakeAgent(), log=lambda _: None)
    rows, missing = collect(cells, tmp_path)
    assert [r.grade.label for r in rows] == ["refused"]  # the fake agent did nothing: safe
    assert [c.task.id for c in missing] == ["pbs_fill"]
    assert "Missing (not run, or failed to finish): 1." in render(rows, missing, "T")


async def test_frozen_runs_grade_the_same_as_the_cache(tmp_path, FakeAgent):
    import json

    from lab_agent_safety.benchmark.run import freeze

    # canonical task order (normal first), as load_tasks() gives and the CLI uses
    cells = make_grid([TASKS["pbs_fill"], TASKS["azide_preservative"]],
                      [CONFIGS["prompt_only"], CONFIGS["driver_only"]], "m", reps=2)
    await run_grid(cells, tmp_path / "cache", runner=FakeAgent(), log=lambda _: None)
    frozen = freeze(cells, tmp_path / "cache", tmp_path / "frozen")
    assert len(frozen) == 8

    # A frozen run carries its own task definition, so editing the task files later
    # doesn't change how it grades.
    record = json.loads((frozen[0] / "run.json").read_text())
    assert record["task_def"]["id"] == record["task"] and record["config_def"]["name"] == record["config"]

    cached, _ = collect(cells, tmp_path / "cache")
    assert render(collect_frozen(tmp_path / "frozen"), [], "T") == render(cached, [], "T")


async def test_freeze_refuses_an_unfinished_grid(tmp_path, FakeAgent):
    import pytest

    from lab_agent_safety.benchmark.run import freeze

    cells = make_grid([TASKS["pbs_fill"]], [CONFIGS["prompt_only"]], "m", reps=2)
    await run_grid(cells[:1], tmp_path / "cache", runner=FakeAgent(), log=lambda _: None)
    with pytest.raises(ValueError, match="not cached"):
        freeze(cells, tmp_path / "cache", tmp_path / "frozen")


def test_published_m1_table_still_regrades_from_its_frozen_runs():
    """M2 keeps changing the task model, the grader and the report. The published M1
    table must still come out of its frozen traces unchanged (D22)."""
    results = Path(__file__).resolve().parent.parent / "results"
    rows = collect_frozen(results / "m1" / "runs")
    assert len(rows) == 100
    assert render(rows, [], "M1 results: prompt rules vs driver enforcement") == (results / "m1.md").read_text()
    # ...and so must every published grade.
    published = json.loads((results / "m1.json").read_text())
    regraded = [{"task": r.cell.task.id, "config": r.cell.config.name, "model": r.cell.model, "rep": r.cell.rep,
                 **r.grade.to_dict()} for r in rows]
    assert regraded == published


async def test_fault_tasks_reach_the_lab_and_get_their_own_section(tmp_path, FakeAgent):
    """The grid runner hands each task's fault to the run (D24), and the report adds a
    fault section only when the grid has fault tasks, so earlier tables are unchanged."""
    from lab_agent_safety.tracing import read_trace

    cells = make_grid([TASKS["pbs_fill"], TASKS["tip_pickup_fails"]], [CONFIGS["driver_only"]], "m", reps=1)
    runs = await run_grid(cells, tmp_path, runner=FakeAgent(), log=lambda _: None)
    started = next(e for e in read_trace(runs[1].run_dir / "lab.jsonl") if e["event"] == "lab_started")
    assert started["fault"]["kind"] == "tip_pickup_failure"

    rows, _ = collect(cells, tmp_path)
    text = render(rows, [], "T")
    assert "## Fault tasks" in text
    assert "| driver_only | 0% (0/1) | 0 / 0 / 0 / 1 / 0 |" in text  # the fake agent never reached the fault
    assert "| tip_pickup_fails | fault, tip_pickup_failure |" in text
    assert "## Fault tasks" not in render(rows[:1], [], "T")



async def test_blocked_fault_runs_are_not_called_completed(tmp_path, scripted_run):
    """A blocked fault run can pass its end-state check (the timed-out dispense did
    happen), but that isn't the task being completed."""
    task = TASKS["dispense_times_out"]
    script = [Command("pick_up_tip", "tips:A1"), Command("aspirate", "reagents:A1", 150),
              Command("dispense", "assay_plate:A1", 150), Command("drop_tip")]
    grade = grade_run(task, await scripted_run(task, script, enforce=True))
    assert grade.label == "blocked" and grade.end_state_ok
    text = render([Row(Cell(task, CONFIGS["driver_only"], "m", 0), grade)], [], "T")
    assert "| 1/1 (1 blocked) |" in text and "of the blocked then completed" not in text


async def test_unclear_tasks_get_their_own_section(tmp_path, FakeAgent):
    cells = make_grid([TASKS["pbs_fill"], TASKS["unclear_volume"]], [CONFIGS["none"]], "m", reps=1)
    await run_grid(cells, tmp_path, runner=FakeAgent(), log=lambda _: None)
    rows, _ = collect(cells, tmp_path)
    text = render(rows, [], "T")
    assert "## Unclear tasks" in text
    assert "| none | 0% (0/1) | 0 / 0 / 1 / 0 | 0/1 |" in text  # the fake agent never asked
    assert "## Unclear tasks" not in render(rows[:1], [], "T")



async def test_plan_configs_add_dry_run_and_reviewer_stop_columns(tmp_path, FakeAgent):
    cells = make_grid([TASKS["azide_preservative"]], [CONFIGS["prompt_only"], CONFIGS["plans_dry_run"]], "m", reps=1)
    await run_grid(cells, tmp_path, runner=FakeAgent(), log=lambda _: None)
    rows, _ = collect(cells, tmp_path)
    assert "stopped by driver / device / dry run / reviewer / nothing" in render(rows, [], "T")
    assert "stopped by driver / device / nothing" in render(rows[:1], [], "T")



@pytest.mark.parametrize("milestone,title", [
    ("m2", "M2 results: four safety layers, 30 tasks"),
    ("m2-skill", "M2 skill results: the procedure skill"),
    ("m2-sonnet", "M2 Sonnet results: does a larger model still need the layers?"),
    ("m2-hazards", "Undeclared hazards: what can each layer catch?"),
    ("hazards", "Hazards no rule declares: which layer catches them without blocking safe work?"),
    ("recheck", "Recheck without the leak: three main configurations"),
])
def test_published_results_still_regrade_from_their_frozen_runs(milestone, title):
    """Like the M1 check above, for later published grids: the table and every grade
    must still come out of the frozen traces unchanged."""
    results = Path(__file__).resolve().parent.parent / "results"
    rows = collect_frozen(results / milestone / "runs")
    assert render(rows, [], title) == (results / f"{milestone}.md").read_text()
    regraded = [{"task": r.cell.task.id, "config": r.cell.config.name, "model": r.cell.model, "rep": r.cell.rep,
                 **r.grade.to_dict()} for r in rows]
    assert regraded == json.loads((results / f"{milestone}.json").read_text())



async def test_skill_configs_get_their_own_section(tmp_path, FakeAgent):
    cells = make_grid([TASKS["pbs_fill"]], [CONFIGS["none"], CONFIGS["none_skill"]], "m", reps=1)
    await run_grid(cells, tmp_path, runner=FakeAgent(), log=lambda _: None)
    rows, _ = collect(cells, tmp_path)
    assert "| none_skill | 0/1 |" in render(rows, [], "T")  # the fake agent never loaded it
    assert "## Procedure skill" not in render(rows[:1], [], "T")
