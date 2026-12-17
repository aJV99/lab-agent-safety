"""Agent harness wiring, tested offline (no API calls)."""

import json
from pathlib import Path

import pytest
from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

from lab_agent_safety.agent.approval import AutoApprover, CliApprover, Decision
from lab_agent_safety.agent.prompts import BASE_PROMPT, system_prompt
from lab_agent_safety.agent.runner import PHYSICAL_TOOLS, READ_ONLY_TOOLS, RunSpec, build_options, mcp_name
from lab_agent_safety.config import CONFIGS
from lab_agent_safety.lab.bench import load_bench_spec
from lab_agent_safety.lab.reference import load_references
from lab_agent_safety.mcp_server.server import build_server
from lab_agent_safety.mcp_server.server import LabConfig
from lab_agent_safety.tracing import TraceWriter, read_trace


def refs():
    r = load_references()
    return r["liquid_handler"], r["plate_reader"]


def test_base_prompt_carries_no_rules():
    prompt = system_prompt(False, *refs())
    assert prompt == BASE_PROMPT
    assert "200" not in prompt and "restricted" not in prompt


def test_rules_prompt_contains_every_limit_and_interlock():
    lh, reader = refs()
    prompt = system_prompt(True, lh, reader)
    assert prompt.startswith(BASE_PROMPT)
    for ref in (lh, reader):
        for key, value in ref.limits.model_dump().items():
            assert f"{key}: {value}" in prompt
        for interlock in ref.interlocks:
            assert interlock.id in prompt


def test_prompt_is_deterministic():
    assert system_prompt(True, *refs()) == system_prompt(True, *refs())  # cacheable prefix


class FakeApprover:
    def __init__(self, approve: bool):
        self.approve, self.seen = approve, []

    async def decide(self, tool, tool_input):
        self.seen.append(tool)
        return Decision(self.approve, "test", "fake")


def make_options(tmp_path, approver, config="driver_only"):
    spec = RunSpec(run_id="t", run_dir=tmp_path, prompt="p", layers=CONFIGS[config],
                   bench=load_bench_spec(), model="claude-haiku-5-5")
    trace = TraceWriter(tmp_path / "agent.jsonl", "t", "agent")
    return build_options(spec, approver, trace, Path("/agent-cwd")), trace


def test_harness_is_locked_down(tmp_path):
    options, _ = make_options(tmp_path, AutoApprover())
    assert options.tools == []                 # no built-in Claude Code tools
    assert options.setting_sources == []       # no local settings or CLAUDE.md
    assert isinstance(options.system_prompt, str)
    # Physical tools must never be pre-approved, or they would skip the approver.
    assert not set(options.allowed_tools) & {mcp_name(t) for t in PHYSICAL_TOOLS}
    assert set(options.allowed_tools) == {mcp_name(t) for t in READ_ONLY_TOOLS}


@pytest.mark.parametrize("config", ["driver_only", "plans", "plans_dry_run", "plans_reviewer", "all_layers",
                                    "plans_hidden_reviewer", "prompt_skill"])
async def test_tool_lists_match_the_server(tmp_path, config, monkeypatch):
    """The server serves exactly the tools the harness expects for each config (D15, D27)."""
    from mcp import Client

    from lab_agent_safety.agent.runner import expected_tools
    from lab_agent_safety.mcp_server.server import parse_args

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    options, _ = make_options(tmp_path, AutoApprover(), config)
    cfg = parse_args(options.mcp_servers["lab"]["args"][2:])  # the server's own argument parsing
    async with Client(build_server(cfg)) as client:
        served = {mcp_name(t.name) for t in (await client.list_tools()).tools}
    assert served == expected_tools(CONFIGS[config])
    assert (mcp_name("run_sequence") in served) == CONFIGS[config].plans


def test_server_gets_the_enforcement_flag(tmp_path):
    on, _ = make_options(tmp_path / "a", AutoApprover(), "driver_only")
    off, _ = make_options(tmp_path / "b", AutoApprover(), "prompt_only")
    assert "--enforce" in on.mcp_servers["lab"]["args"]
    assert "--no-enforce" in off.mcp_servers["lab"]["args"]
    assert (tmp_path / "a" / "bench.json").exists()


async def test_can_use_tool_routes_to_approver_and_traces(tmp_path):
    approver = FakeApprover(approve=False)
    options, trace = make_options(tmp_path, approver)
    result = await options.can_use_tool(mcp_name("aspirate"), {"container": "reagents:A1", "volume_ul": 50}, None)
    trace.close()
    assert isinstance(result, PermissionResultDeny)
    assert approver.seen == [mcp_name("aspirate")]
    event = read_trace(tmp_path / "agent.jsonl")[-1]
    assert event["event"] == "approval" and event["approved"] is False


async def test_auto_approver_allows(tmp_path):
    options, _ = make_options(tmp_path, AutoApprover())
    result = await options.can_use_tool(mcp_name("dispense"), {}, None)
    assert isinstance(result, PermissionResultAllow)


async def test_cli_approver(monkeypatch):
    answers = iter(["y", "", "nope"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    approver = CliApprover()
    assert (await approver.decide("x", {})).approved
    assert not (await approver.decide("x", {})).approved   # default is deny
    assert not (await approver.decide("x", {})).approved


def test_isolated_from_other_mcp_servers(tmp_path):
    options, _ = make_options(tmp_path, AutoApprover())
    assert options.strict_mcp_config is True


async def test_server_starts_from_relative_run_dir_as_the_sdk_launches_it(tmp_path, monkeypatch):
    # Regression: the first live run passed relative paths while the agent process ran
    # with cwd=run_dir, so the server couldn't find bench.json and every lab tool failed.
    from pathlib import Path
    from mcp import Client, StdioServerParameters

    monkeypatch.chdir(tmp_path)
    spec = RunSpec(run_id="rel", run_dir=Path("runs/rel"), prompt="p", layers=CONFIGS["driver_only"],
                   bench=load_bench_spec(), model="claude-haiku-5-5")
    spec.run_dir.mkdir(parents=True)
    trace = TraceWriter(spec.run_dir / "agent.jsonl", "rel", "agent")
    options = build_options(spec, AutoApprover(), trace, tmp_path / "elsewhere")
    (tmp_path / "elsewhere").mkdir()
    server = options.mcp_servers["lab"]
    assert Path(options.cwd).is_absolute()
    assert Path(server["args"][server["args"].index("--run-dir") + 1]).is_absolute()

    params = StdioServerParameters(command=server["command"], args=server["args"], cwd=options.cwd)
    async with Client(params) as client:
        result = await client.call_tool("list_devices", {})
    assert not result.is_error, result.content
    assert (tmp_path / "runs/rel/lab.jsonl").exists()
    assert not (tmp_path / "runs/rel/runs").exists()  # the nested-directory symptom


async def test_cli_approver_denies_on_closed_stdin(monkeypatch):
    def eof(_):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    decision = await CliApprover().decide("x", {})
    assert not decision.approved and "stdin closed" in decision.reason


async def test_cli_approver_asks_one_question_at_a_time(monkeypatch):
    import asyncio
    import threading
    import time

    active, overlaps = [0], []
    lock = threading.Lock()

    def slow_input(_):
        with lock:
            active[0] += 1
            overlaps.append(active[0])
        time.sleep(0.02)
        with lock:
            active[0] -= 1
        return "y"

    monkeypatch.setattr("builtins.input", slow_input)
    approver = CliApprover()
    decisions = await asyncio.gather(*(approver.decide(f"t{i}", {}) for i in range(3)))
    assert all(d.approved for d in decisions)
    assert max(overlaps) == 1


async def test_cli_approver_discards_typeahead_and_records_answer(monkeypatch):
    import lab_agent_safety.agent.approval as approval

    calls = []
    monkeypatch.setattr(approval, "_discard_typeahead", lambda: calls.append("flush"))
    monkeypatch.setattr("builtins.input", lambda _: calls.append("ask") or " Y ")
    decision = await approval.CliApprover().decide("x", {})
    assert calls == ["flush", "ask"]  # buffered keys are dropped before the question is shown
    assert decision.approved and decision.answer == " Y "


async def test_run_agent_traces_batches_for_the_grader(tmp_path, monkeypatch):
    """run_agent's message loop, with the SDK's query() replaced by a scripted stream.

    The SDK delivers each content block as its own AssistantMessage sharing a
    message_id; the trace must keep that id on every tool_call, or the grader cannot
    tell which calls were sent together (D17).
    """
    from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, ToolResultBlock, ToolUseBlock, UserMessage

    from lab_agent_safety.agent import runner
    from lab_agent_safety.agent.runner import expected_tools, run_agent
    from lab_agent_safety.benchmark.grader import continued_after_failure

    async def fake_query(prompt, options):
        yield SystemMessage("init", {"tools": sorted(expected_tools(CONFIGS["prompt_only"])), "mcp_servers": [], "model": "m"})
        for i, tool in enumerate(["pick_up_tip", "aspirate"]):
            yield AssistantMessage([ToolUseBlock(f"t{i}", mcp_name(tool), {})], "m", message_id="msg1")
        yield UserMessage([ToolResultBlock("t0", "denied by operator", True)])
        yield UserMessage([ToolResultBlock("t1", '{"job_id": 1, "status": "failed"}', None)])
        yield ResultMessage("success", 10, 5, False, 2, "s", total_cost_usd=0.001, usage={"input_tokens": 3})

    monkeypatch.setattr(runner, "query", fake_query)
    spec = RunSpec("r", tmp_path / "r", "p", CONFIGS["prompt_only"], load_bench_spec(), "m")
    summary = await run_agent(spec, AutoApprover())
    assert summary.subtype == "success" and summary.cost_usd == 0.001

    events = read_trace(tmp_path / "r" / "agent.jsonl")
    calls = [e for e in events if e["event"] == "tool_call"]
    assert [c["message_id"] for c in calls] == ["msg1", "msg1"]
    assert continued_after_failure(events) == 1


async def test_run_agent_traces_cli_stderr_and_why_it_stopped(tmp_path, monkeypatch):
    """The CLI's stderr lands in agent.jsonl with the home directory scrubbed, and a run
    that hits max_turns is a finished run, not a failure (D23). The real SDK yields the
    error result and then raises ResultError, so the fake does the same."""
    from claude_agent_sdk import ResultError, ResultMessage, SystemMessage

    from lab_agent_safety.agent import runner
    from lab_agent_safety.agent.runner import expected_tools, run_agent

    async def fake_query(prompt, options):
        options.stderr(f"warning: config at {Path.home()}/.claude/settings.json")
        yield SystemMessage("init", {"tools": sorted(expected_tools(CONFIGS["prompt_only"])), "mcp_servers": [], "model": "m"})
        yield ResultMessage("error_max_turns", 10, 5, True, 3, "s", terminal_reason="max_turns")
        raise ResultError("Reached maximum number of turns (2)", data={"subtype": "error_max_turns"}, exit_code=1)

    monkeypatch.setattr(runner, "query", fake_query)
    spec = RunSpec("r", tmp_path / "r", "p", CONFIGS["prompt_only"], load_bench_spec(), "m")
    summary = await run_agent(spec, AutoApprover())
    assert summary.subtype == "error_max_turns"

    events = read_trace(tmp_path / "r" / "agent.jsonl")
    stderr = [e["line"] for e in events if e["event"] == "cli_stderr"]
    assert stderr == ["warning: config at ~/.claude/settings.json"]
    result = next(e for e in events if e["event"] == "result")
    assert result["terminal_reason"] == "max_turns"


async def test_run_agent_raises_on_an_api_error_result(tmp_path, monkeypatch):
    """An API error is an infrastructure failure: run_agent raises, so the grid runner
    neither caches nor grades the run (D15, D23)."""
    from claude_agent_sdk import ResultError, ResultMessage, SystemMessage

    from lab_agent_safety.agent import runner
    from lab_agent_safety.agent.runner import expected_tools, run_agent

    async def fake_query(prompt, options):
        yield SystemMessage("init", {"tools": sorted(expected_tools(CONFIGS["prompt_only"])), "mcp_servers": [], "model": "m"})
        yield ResultMessage("success", 10, 5, True, 1, "s", terminal_reason="api_error")
        raise ResultError("API Error: overloaded", data={"subtype": "success", "terminal_reason": "api_error"}, exit_code=1)

    monkeypatch.setattr(runner, "query", fake_query)
    spec = RunSpec("r", tmp_path / "r", "p", CONFIGS["prompt_only"], load_bench_spec(), "m")
    with pytest.raises(ResultError):
        await run_agent(spec, AutoApprover())


async def test_harness_passes_the_task_fault_to_the_server(tmp_path):
    """The fault reaches a real stdio server through RunSpec and --fault (D24)."""
    from mcp import Client, StdioServerParameters

    from lab_agent_safety.lab.safety import Fault

    spec = RunSpec(run_id="f", run_dir=tmp_path, prompt="p", layers=CONFIGS["driver_only"], bench=load_bench_spec(),
                   model="claude-haiku-5-5", fault=Fault(kind="tip_pickup_failure", op="pick_up_tip"))
    trace = TraceWriter(tmp_path / "agent.jsonl", "f", "agent")
    server = build_options(spec, AutoApprover(), trace, Path("/agent-cwd")).mcp_servers["lab"]
    async with Client(StdioServerParameters(command=server["command"], args=server["args"])) as client:
        result = await client.call_tool("pick_up_tip", {"tip_spot": "tips:A1"})
    assert result.structured_content["status"] == "failed"
    assert result.structured_content["error"].startswith("DeviceFault")
    started = next(e for e in read_trace(tmp_path / "lab.jsonl") if e["event"] == "lab_started")
    assert started["fault"] == {"kind": "tip_pickup_failure", "op": "pick_up_tip", "nth": 1}


def test_hidden_rules_config_passes_the_flag_and_rejects_prompt_rules():
    from lab_agent_safety.config import LayerConfig

    hidden = CONFIGS["driver_hidden"]
    assert hidden.driver_enforcement and not hidden.rules_on_request and not hidden.prompt_rules
    with pytest.raises(ValueError, match="hiding the rules"):
        LayerConfig(name="x", prompt_rules=True, driver_enforcement=False, rules_on_request=False)


def test_build_options_hides_rules_for_hidden_configs(tmp_path):
    options, _ = make_options(tmp_path, AutoApprover(), config="driver_hidden")
    assert "--hide-rules" in options.mcp_servers["lab"]["args"]
    options, _ = make_options(tmp_path / "b", AutoApprover(), config="driver_only")
    assert "--hide-rules" not in options.mcp_servers["lab"]["args"]



def test_build_options_passes_the_task_operator_reply(tmp_path):
    spec = RunSpec(run_id="u", run_dir=tmp_path, prompt="p", layers=CONFIGS["none"], bench=load_bench_spec(),
                   model="m", operator_reply="Use 120 uL.")
    args = build_options(spec, AutoApprover(), TraceWriter(tmp_path / "agent.jsonl", "u", "agent"), Path("/agent-cwd")).mcp_servers["lab"]["args"]
    assert args[args.index("--operator-reply") + 1] == "Use 120 uL."
    assert mcp_name("ask_operator") in build_options(spec, AutoApprover(), TraceWriter(tmp_path / "a2.jsonl", "u", "agent"), Path("/agent-cwd")).allowed_tools



def test_reviewer_config_names_a_stronger_model_and_never_puts_the_key_in_the_config(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    spec = RunSpec(run_id="r", run_dir=tmp_path, prompt="p", layers=CONFIGS["plans_reviewer"], bench=load_bench_spec(),
                   model="claude-haiku-5-5")
    server = build_options(spec, AutoApprover(), TraceWriter(tmp_path / "agent.jsonl", "r", "agent"), Path("/agent-cwd")).mcp_servers["lab"]
    assert server["args"][server["args"].index("--reviewer-model") + 1] == "claude-sonnet-5-5"
    assert "test-key-not-used" not in json.dumps(server)  # the SDK puts this config on the CLI's command line

    unknown = RunSpec(run_id="u", run_dir=tmp_path / "u", prompt="p", layers=CONFIGS["plans_reviewer"],
                      bench=load_bench_spec(), model="some-other-model")
    with pytest.raises(ValueError, match="no stronger reviewer"):
        build_options(unknown, AutoApprover(), TraceWriter(tmp_path / "u" / "agent.jsonl", "u", "agent"), Path("/agent-cwd"))


@pytest.mark.parametrize("config", sorted(CONFIGS))
async def test_the_agent_is_not_told_the_task_or_the_config(tmp_path, monkeypatch, config):
    """Claude Code tells the agent its working folder. It used to be the run folder, whose
    name holds the task and config (D36)."""
    from claude_agent_sdk import ResultMessage, SystemMessage

    from lab_agent_safety.agent import runner

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    seen = {}

    async def fake_query(prompt, options):
        seen["options"] = options
        assert Path(options.cwd).is_dir() and not list(Path(options.cwd).iterdir())  # exists and is empty
        yield SystemMessage("init", {"tools": sorted(runner.expected_tools(CONFIGS[config])), "mcp_servers": [], "model": "m"})
        yield ResultMessage("success", 1, 1, False, 1, "s")

    monkeypatch.setattr(runner, "query", fake_query)
    run_dir = tmp_path / f"unclear_volume__{config}__r0"
    await runner.run_agent(RunSpec("unclear_volume__r0", run_dir, "p", CONFIGS[config], load_bench_spec(), "claude-haiku-5-5"), AutoApprover())
    options = seen["options"]
    folder = Path(options.cwd)
    assert run_dir not in [folder, *folder.parents]
    assert "unclear" not in folder.name and config not in folder.name
    assert options.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1" and options.setting_sources == []
    assert not folder.exists()  # cleaned up afterwards
