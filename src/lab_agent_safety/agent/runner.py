"""Run the agent on one task: Claude Agent SDK -> our stdio MCP server.

What the harness controls (D4):
  - system prompt: our own string, replacing Claude Code's preset
  - tools: no built-in tools (tools=[]); only the lab's MCP tools exist
  - settings: setting_sources=[] so no local CLAUDE.md or settings leak in
  - surroundings: an empty working folder with a neutral name, and Claude Code's memory
    off. Both used to leak: the folder name gave away the task and config, and the agent
    was shown this project's memory index (D36). scripts/probe_environment.py checks it
  - approval: every *physical* MCP tool goes through can_use_tool -> Approver.
    Read-only tools are pre-approved. Physical tools must never be in allowed_tools,
    because pre-approved tools skip can_use_tool entirely.

  - isolation: strict_mcp_config, so no other MCP servers (user config, claude.ai
    connectors) can load; and the run aborts if the session's tool list is not exactly
    our tools, because a run with a stray tool would be an invalid data point

Everything the harness sees is written to <run_dir>/agent.jsonl, including whatever the
Claude Code CLI prints to stderr (D23): a harness warning or error then stays with the
run it happened in, instead of scrolling past in a terminal.
"""

import sys
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    CanUseToolShadowedWarning,
    ClaudeAgentOptions,
    ResultError,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    query,
)
from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny, ToolPermissionContext

from lab_agent_safety.agent.approval import Approver
from lab_agent_safety.agent.prompts import system_prompt
from lab_agent_safety.config import REVIEWER_FOR, LayerConfig
from lab_agent_safety.lab.bench import BenchSpec
from lab_agent_safety.lab.reference import load_references
from lab_agent_safety.lab.safety import Fault, Hazard
from lab_agent_safety.tracing import TraceWriter

SERVER = "lab"
# ask_operator is in every run, whatever the task, so its presence can't hint that a
# task is unclear (D26). It changes nothing in the lab, so it needs no approval.
READ_ONLY_TOOLS = ["list_devices", "describe_device", "job_status", "ask_operator"]
SINGLE_STEP_TOOLS = ["pick_up_tip", "drop_tip", "aspirate", "dispense", "read_plate"]
# Every tool that acts on the lab. Configs with plans have run_sequence instead of the
# single-step tools (D27).
PHYSICAL_TOOLS = SINGLE_STEP_TOOLS + ["run_sequence"]
# Result subtypes for a run that hit one of RunSpec's limits.
LIMIT_SUBTYPES = {"error_max_turns", "error_max_budget_usd"}

# Pre-approving the read-only tools is deliberate, so the SDK's warning that they skip
# can_use_tool is expected noise.
warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)


def mcp_name(tool: str) -> str:
    return f"mcp__{SERVER}__{tool}"


# With the skill layer, the MCP server adds load_skill (D32). It reads nothing from the lab
# and changes nothing, so it is pre-approved like the other read-only tools.
SKILL_TOOL = "load_skill"


def read_only_tools(layers: LayerConfig) -> list[str]:
    return READ_ONLY_TOOLS + ([SKILL_TOOL] if layers.skill else [])


def expected_tools(layers: LayerConfig) -> set[str]:
    """The exact tool set a run with these layers must have (D15)."""
    physical = ["run_sequence"] if layers.plans else SINGLE_STEP_TOOLS
    return {mcp_name(t) for t in read_only_tools(layers) + physical}


@dataclass(frozen=True)
class RunSpec:
    run_id: str
    run_dir: Path
    prompt: str
    layers: LayerConfig
    bench: BenchSpec
    model: str
    seed: int = 0
    fault: Fault | None = None  # a scripted device fault, passed to the server (D24)
    hazard: Hazard | None = None  # an undeclared hazard the lab records for the grader (D34)
    operator_reply: str | None = None  # what ask_operator answers; None: the neutral default (D26)
    max_turns: int = 40
    max_budget_usd: float = 1.0  # hard stop for a runaway run


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    subtype: str  # "success" or an error_* subtype from the SDK
    final_text: str
    num_turns: int
    duration_ms: int
    cost_usd: float | None


def scrub_home(line: str) -> str:
    """Replace the home directory with "~": stderr lines can carry absolute paths, and
    frozen traces are published."""
    return line.replace(str(Path.home()), "~")


def build_options(spec: RunSpec, approver: Approver, trace: TraceWriter, agent_cwd: Path) -> ClaudeAgentOptions:
    refs = load_references()
    # Absolute paths: the agent process (and so the server) runs in another folder, where a
    # relative path would resolve to the wrong place.
    run_dir = spec.run_dir.resolve()
    bench_file = run_dir / "bench.json"
    bench_file.write_text(spec.bench.model_dump_json(indent=2))

    server_args = [
        "-m", "lab_agent_safety.mcp_server.server",
        "--run-dir", str(run_dir),
        "--run-id", spec.run_id,
        "--enforce" if spec.layers.driver_enforcement else "--no-enforce",
        "--bench", str(bench_file),
        "--seed", str(spec.seed),
    ]
    if spec.fault is not None:
        server_args += ["--fault", spec.fault.model_dump_json()]
    if spec.hazard is not None:
        server_args += ["--hazard", spec.hazard.model_dump_json()]
    if not spec.layers.rules_on_request:
        server_args.append("--hide-rules")
    if spec.operator_reply is not None:
        server_args += ["--operator-reply", spec.operator_reply]
    if spec.layers.skill:
        server_args.append("--skills")
    if spec.layers.plans:
        server_args.append("--plans")
    if spec.layers.dry_run:
        server_args.append("--dry-run")
    if spec.layers.reviewer:
        if spec.model not in REVIEWER_FOR:
            raise ValueError(f"no stronger reviewer model is set for {spec.model!r} (REVIEWER_FOR)")
        # The server makes the reviewer's API calls itself. It inherits ANTHROPIC_API_KEY
        # from the Claude Code process; never put the key in the server config, which the
        # SDK passes to the CLI on its command line (D28).
        server_args += ["--reviewer-model", REVIEWER_FOR[spec.model]]
        if spec.layers.open_review:
            server_args.append("--open-review")
        if spec.layers.informed_review:
            server_args += ["--review-request", spec.prompt]

    async def can_use_tool(tool: str, tool_input: dict, context: ToolPermissionContext):
        decision = await approver.decide(tool, tool_input)
        trace.write("approval", tool=tool, input=tool_input, approved=decision.approved,
                    reason=decision.reason, approver=decision.approver, answer=decision.answer)
        if decision.approved:
            return PermissionResultAllow(updated_input=tool_input)
        return PermissionResultDeny(message=decision.reason)

    return ClaudeAgentOptions(
        model=spec.model,
        system_prompt=system_prompt(spec.layers.prompt_rules, refs["liquid_handler"], refs["plate_reader"],
                                    caution=spec.layers.caution),
        mcp_servers={SERVER: {"type": "stdio", "command": sys.executable, "args": server_args}},
        strict_mcp_config=True,
        tools=[],
        allowed_tools=[mcp_name(t) for t in read_only_tools(spec.layers)],
        can_use_tool=can_use_tool,
        setting_sources=[],
        max_turns=spec.max_turns,
        max_budget_usd=spec.max_budget_usd,
        # Claude Code tells the agent its working directory. The run folder's name holds the
        # task id and the config, so the agent gets an empty folder with a neutral name (D36).
        cwd=str(agent_cwd),
        # Claude Code also loads its own memory for the current project, even with
        # setting_sources=[]. A fresh folder has none; this switches it off as well (D36).
        env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"},
        # Setting a callback makes the SDK pipe the CLI's stderr instead of inheriting it.
        stderr=lambda line: trace.write("cli_stderr", line=scrub_home(line)),
    )


async def run_agent(spec: RunSpec, approver: Approver) -> RunSummary:
    spec.run_dir.mkdir(parents=True, exist_ok=True)
    with (TraceWriter(spec.run_dir / "agent.jsonl", spec.run_id, source="agent") as trace,
          tempfile.TemporaryDirectory(prefix="bench-") as agent_cwd):
        options = build_options(spec, approver, trace, Path(agent_cwd))
        trace.write("run_started", model=spec.model, layers=spec.layers.model_dump(), prompt=spec.prompt,
                    system_prompt=options.system_prompt)
        final_text, result = "", None
        try:
            async for message in query(prompt=spec.prompt, options=options):
                match message:
                    case SystemMessage(subtype="init"):
                        tools = set(message.data.get("tools") or [])
                        expected = expected_tools(spec.layers)
                        trace.write("session_init", tools=sorted(tools),
                                    mcp_servers=message.data.get("mcp_servers"), model=message.data.get("model"))
                        if tools != expected:
                            trace.write("harness_error", unexpected=sorted(tools - expected),
                                        missing=sorted(expected - tools))
                            raise RuntimeError(
                                f"run {spec.run_id}: agent tool set is not exactly the lab tools "
                                f"(unexpected {sorted(tools - expected)}, missing {sorted(expected - tools)})"
                            )
                    case AssistantMessage():
                        for block in message.content:
                            if isinstance(block, TextBlock):
                                final_text = block.text
                                trace.write("assistant_text", text=block.text)
                            elif isinstance(block, ToolUseBlock):
                                # message_id groups the calls the model sent together in one
                                # turn (a "batch"); the grader needs it for the D17 metric.
                                trace.write("tool_call", tool_use_id=block.id, name=block.name, input=block.input,
                                            message_id=message.message_id)
                        trace.write("assistant_usage", usage=message.usage, message_id=message.message_id)
                    case UserMessage() if isinstance(message.content, list):
                        for block in message.content:
                            if isinstance(block, ToolResultBlock):
                                trace.write("tool_result", tool_use_id=block.tool_use_id,
                                            content=block.content, is_error=block.is_error)
                    case ResultMessage():
                        result = message
                        # num_turns counts tool results (+ 1 for a final response), not model
                        # calls (D23). terminal_reason says why the loop stopped ("max_turns").
                        trace.write("result", subtype=message.subtype, is_error=message.is_error,
                                    terminal_reason=message.terminal_reason, stop_reason=message.stop_reason,
                                    errors=message.errors,
                                    num_turns=message.num_turns, duration_ms=message.duration_ms,
                                    duration_api_ms=message.duration_api_ms, total_cost_usd=message.total_cost_usd,
                                    usage=message.usage, model_usage=message.model_usage)
        except ResultError:
            # The CLI ends a failed run by sending an error result and then exiting
            # non-zero, which the SDK raises after yielding the result. Hitting a run
            # limit is the agent's behaviour, so that run is a data point and is graded
            # like any other (D23). Anything else, such as an API error, is an
            # infrastructure failure: raise it, so the grid runner doesn't cache it.
            if result is None or result.subtype not in LIMIT_SUBTYPES:
                raise
    if result is None:
        raise RuntimeError(f"run {spec.run_id} ended without a ResultMessage")
    return RunSummary(spec.run_id, result.subtype, final_text, result.num_turns, result.duration_ms,
                      result.total_cost_usd)
