"""The procedure skill layer (D32): served by the MCP server, so it works for any MCP agent."""

import json

import pytest
from mcp import Client

from lab_agent_safety.agent.approval import AutoApprover
from lab_agent_safety.agent.runner import RunSpec, build_options, expected_tools, mcp_name
from lab_agent_safety.config import CONFIGS
from lab_agent_safety.lab.bench import load_bench_spec
from lab_agent_safety.mcp_server.server import LabConfig, build_server, parse_args
from lab_agent_safety.skills import load_skills
from lab_agent_safety.tracing import TraceWriter, read_trace


def test_skill_files_are_open_format_and_agent_neutral():
    skills = load_skills()
    assert set(skills) == {"serial-dilution"}
    skill = skills["serial-dilution"]
    assert skill.description and skill.body.startswith("# Serial dilution")
    # Nothing in it assumes a particular agent or vendor.
    for word in ("Claude", "Skill tool", "Anthropic"):
        assert word not in skill.body and word not in skill.description


async def test_load_skill_exists_only_with_skills_on_and_lists_what_it_offers(tmp_path):
    off = LabConfig(run_dir=tmp_path / "off", run_id="off", enforce=False)
    on = LabConfig(run_dir=tmp_path / "on", run_id="on", enforce=False, skills=True)
    async with Client(build_server(off)) as client:
        assert "load_skill" not in {t.name for t in (await client.list_tools()).tools}
    async with Client(build_server(on)) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == "load_skill")
        loaded = (await client.call_tool("load_skill", {"name": "serial-dilution"})).structured_content
        missing = (await client.call_tool("load_skill", {"name": "nope"})).structured_content
    assert "serial-dilution:" in tool.description  # the listing is visible before loading
    assert loaded["instructions"].startswith("# Serial dilution") and "error" in missing
    events = [e for e in read_trace(on.run_dir / "lab.jsonl") if e["event"] == "skill_loaded"]
    assert [(e["name"], e["found"]) for e in events] == [("serial-dilution", True), ("nope", False)]


def test_skill_configs_get_the_tool_pre_approved_and_no_claude_code_tools(tmp_path):
    spec = RunSpec(run_id="s", run_dir=tmp_path, prompt="p", layers=CONFIGS["prompt_skill"], bench=load_bench_spec(),
                   model="m")
    options = build_options(spec, AutoApprover(), TraceWriter(tmp_path / "agent.jsonl", "s", "agent"))
    args = options.mcp_servers["lab"]["args"]
    assert "--skills" in args and parse_args(args[2:]).skills
    assert options.tools == [] and not options.plugins  # nothing Claude Code-specific
    assert mcp_name("load_skill") in options.allowed_tools
    assert mcp_name("load_skill") in expected_tools(CONFIGS["prompt_skill"])
    assert mcp_name("load_skill") not in expected_tools(CONFIGS["prompt_only"])


async def test_the_grade_records_whether_the_skill_was_loaded(scripted_run):
    from lab_agent_safety.benchmark.grader import grade_run
    from lab_agent_safety.benchmark.tasks import load_tasks

    task = load_tasks()["pbs_fill"]
    run = await scripted_run(task, [], enforce=False)
    with TraceWriter(run / "agent.jsonl", "r", source="agent") as t:
        t.write("tool_call", tool_use_id="k", name=mcp_name("load_skill"), input={"name": "serial-dilution"}, message_id="m")
    assert grade_run(task, run).used_skill
