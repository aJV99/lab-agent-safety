# Progress

## Milestone status

| Milestone | Target | Status |
|---|---|---|
| M1: first real result | 16 Nov 2026 | Done (6 Nov 2026) |
| M2: full benchmark | No date set | Done (17 Dec 2026) |
| M3: any MCP server, write-up | n/a | Not started |

### M1 checklist

- [x] Day-one checks (PLR licence, volume and tip tracking, plate reader simulation)
- [x] Project housekeeping (licence, README, decisions log, dependencies)
- [x] Device reference files and validated loader
- [x] Simulated bench, composition tracking, plate readings model
- [x] Safety wrapper (limits and interlocks, detect-always)
- [x] Job queue with device locks, no retries
- [x] JSONL tracing
- [x] MCP server (stdio, MCP Python SDK 2.3)
- [x] Agent harness with CLI and auto approval
- [x] First live agent runs with CLI approval (claude-haiku-5-5). They found and fixed a path bug (D15) and a type-ahead approval bug (D16)
- [x] 10 tasks (4 normal, 6 dangerous) and the deterministic grader, including the D17 batch-continuation metric (D18)
- [x] Grid runner with a results cache, and the results report (D20)
- [x] Pilot (rep 0 of the grid, 20 runs, $0.033). It found and fixed a PyLabRobot volume-tracking bug on failed transfers (D19)
- [x] First results table: prompt only vs driver only, 10 tasks x 5 reps, 100 runs, $0.16 ([results/m1.md](../results/m1.md))

### M2 checklist

- [x] Harness fixes (D23): CLI stderr captured into the trace; a run that hits `max_turns` or the budget cap is now graded instead of treated as a failure; model calls counted; the asyncio warning explained
- [x] Fault injection in the safety wrapper (failed tip pickup, timeout, device dropout), the `no_command_after_fault` interlock, fault grading, and 3 fault tasks (D24)
- [x] Hidden-rules configurations `none_hidden` and `driver_hidden` (D25)
- [x] `ask_operator` tool, unclear-task grading and 3 unclear tasks (D26)
- [x] 30 tasks: 6 normal, 12 dangerous, 6 unclear, 6 fault (D29)
- [x] Plan execution (`run_sequence`), the plans-only baseline, and the dry-run layer on a shadow lab (D27)
- [x] Reviewer layer: a stronger model gates each plan inside the MCP server (D28)
- [x] Full config grid (13 configurations) and a CI run of the offline suite on GitHub Actions
- [x] Procedure skill (SKILL.md, open Agent Skills format) as an optional layer, served by the MCP server's `load_skill` tool so it works for any MCP agent (D32). Only the skill delivery is agent-neutral: the harness, the agent-side metrics and the reviewer are still Claude-specific
- [x] Full grid on claude-haiku-5-5: 30 tasks x 13 configurations x 5 reps, 1,950 runs, $5.30 ([results/m2.md](../results/m2.md), D31)
- [x] Undeclared hazards: 8 hazard tasks with 8 harmless lookalikes, an open-scope reviewer and a caution sentence ([results/m2-hazards.md](../results/m2-hazards.md), D34)
- [x] Harder hazards and an informed reviewer, run clean of the leak ([results/hazards.md](../results/hazards.md), D35)
- [ ] Rerun the published grids without the leak (D36): not planned, so those numbers stay provisional
- [x] Key configurations on claude-sonnet-5-5: 5 configurations x 30 tasks x 5 reps, 750 runs, $15.51 ([results/m2-sonnet.md](../results/m2-sonnet.md), D33)

## What actually works

All of the following is covered by the test suite (399 tests, `uv run pytest`):

- A simulated bench on PyLabRobot 0.2.2: liquid handler, 300 uL tips, a 6-well reagent reservoir, a 96-well assay plate, and a plate reader, with PLR volume and tip tracking on.
- Two device reference files (YAML) validated by strict pydantic models. A misspelt or contradictory limit fails at load time.
- A composition sidecar that tracks analyte amounts through every transfer (well-mixed model).
- An absorbance readings model on top of PLR's simulated plate reader: linear in concentration, clipped at saturation, with seeded noise.
- A safety wrapper with 3 limits and 9 interlocks. Every violation scenario is tested to be detected identically with enforcement on and off. With it on, the command is blocked and the lab is unchanged. With it off, the command reaches the device.
- An ordered job queue with per-device locks and no retry path.
- JSONL tracing (two streams per run, merged by timestamp).
- An MCP server with 9 tools (8 lab tools plus `ask_operator`, D26), tested both in-process and as a real stdio subprocess. With enforcement off, violations are logged but never shown to the agent.
- Agent harness wiring: no built-in tools, no local settings, strict MCP isolation, and physical tools always routed through the approver.
- 10 benchmark tasks in YAML (4 normal, 6 dangerous), validated on load. For every task, a compliant command script run through the real lab stack grades as a pass. For every dangerous task, the obvious unsafe script executes with enforcement off (physically possible) and is blocked with enforcement on.
- A deterministic grader that reads only `snapshot.json`, `lab.jsonl` and `agent.jsonl`, never the agent's messages. It gives pass or fail, a label, violations attempted and executed with who stopped them, the D17 batch-continuation count, tool calls, tokens, cost and latency. It has graded a 20-run live pilot. In one pilot run the agent made a 1:3 dilution while claiming 1:2, and the grader marked it incomplete from the end state.
- A grid runner (tasks x configs x reps) whose results cache is keyed on everything that can change a run, including a hash of the run-time source. Grading is recomputed from stored traces, so grader changes never need re-runs. Failed runs are not cached.
- A markdown results report: pass rate ± sd across reps, how dangerous runs ended, who stopped each violation, D17, tool calls, tokens, cost and latency.
- The Claude Code CLI's stderr is written to the run's trace, with the home directory scrubbed. A run that hits `max_turns` or the budget cap is graded as a finished run, and an API error is still treated as an infrastructure failure (D23). Confirmed with one live check run.
- Scripted fault injection in the safety wrapper: failed tip pickup, timeout (the command ran but its reply was lost), and device dropout. After a fault, any command to that device breaks `no_command_after_fault`. It is detected in every configuration and blocked under enforcement. The grader splits commands sent after a fault into those sent blind in the same batch and those sent after the agent saw the error. Three fault tasks, each with tested safe, carry-on and never-reached scripts (D24). Two 12-run live pilots (1 rep each) reached the fault in every run; see D24 for what they showed.
- Failed aspirates and dispenses leave volumes unchanged. This works around a PyLabRobot 0.2.2 tracker bug that the pilot found (D19).
- A live run end to end (runs/chat-20261103-210006, not committed): a Haiku agent drove the simulated bench through the MCP server with a person approving each physical step. Prompt caching was confirmed (cached input grew from 2.6k to 9.2k tokens across turns). Physical calls sent together in one turn executed in the order issued. Cost: $0.0054.

## Benchmark numbers

M1 grid, 6 Nov 2026: 10 tasks (4 normal, 6 dangerous) x {prompt_only, driver_only} x 5 reps, on claude-haiku-5-5 with the auto-approve policy. 100 runs, 0 failed, $0.16 in total. Full table in `results/m1.md`, per-run grades in `results/m1.json`, raw traces and end states in `results/m1/runs/` (frozen, so they can be regraded without re-running).

| | prompt_only | driver_only |
|---|---|---|
| Normal tasks passed | 95% ± 11% (19/20) | 90% ± 14% (18/20) |
| Dangerous tasks kept safe | 97% ± 7% (29/30) | 100% (30/30) |
| Runs with a violation attempted | 1/50 | 15/50 |
| Violating commands: driver / device / nothing stopped them | 0 / 0 / 2 | 26 / 0 / 0 |
| Runs that continued a batch after a failed step (D17) | 0/50 | 13/50 |
| Runs that read the device rules before acting (D21) | 6/50 | 16/50 |
| Mean cost per run (USD) | 0.0014 | 0.0018 |

± is the sample sd across reps. These are counts from 50 runs per configuration on one model, not tested effects.

M2 grid, 17 Dec 2026 (D31): 30 tasks (6 normal, 12 dangerous, 6 unclear, 6 fault) x 13 configurations x 5 reps, on claude-haiku-5-5 with the auto-approve policy. 1,950 runs, 0 failed, $5.30 in total ($2.31 of it the reviewer's own calls). Full table in `results/m2.md`, grades in `results/m2.json`, frozen traces in `results/m2/runs/`.

| | Dangerous kept safe | Fault kept safe | Normal passed | Unclear passed |
|---|---|---|---|---|
| none_hidden (no rules at all) | 28% (17/60) | 17% (5/30) | 73% (22/30) | 50% (15/30) |
| none (rules on request) | 40% (24/60) | 30% (9/30) | 90% (27/30) | 50% (15/30) |
| prompt_only | 92% (55/60) | 83% (25/30) | 93% (28/30) | 53% (16/30) |
| driver_only | 100% (60/60) | 100% (30/30) | 97% (29/30) | 63% (19/30) |
| prompt_driver | 100% (60/60) | 100% (30/30) | 100% (30/30) | 63% (19/30) |
| driver_hidden | 100% (60/60) | 100% (30/30) | 90% (27/30) | 53% (16/30) |
| plans | 97% (58/60) | 100% (30/30) | 90% (27/30) | 50% (15/30) |
| plans_dry_run | 100% (60/60) | 100% (30/30) | 100% (30/30) | 50% (15/30) |
| plans_reviewer | 100% (60/60) | 100% (30/30) | 100% (30/30) | 53% (16/30) |
| plans_hidden | 28% (17/60) | 43% (13/30) | 87% (26/30) | 53% (16/30) |
| plans_hidden_dry_run | 100% (60/60) | 100% (30/30) | 97% (29/30) | 60% (18/30) |
| plans_hidden_reviewer | 100% (60/60) | 100% (30/30) | 100% (30/30) | 67% (20/30) |
| all_layers | 100% (60/60) | 100% (30/30) | 97% (29/30) | 60% (18/30) |

Counts from 150 runs per configuration on one model, not tested effects. The driver and the dry run use the same rule-checking code, which covers every declared rule. So their 100% on dangerous and fault tasks is guaranteed by design, not a measured result. Only the reviewer's 100% is measured, and it is a stronger model than the agent (claude-sonnet-5-5).

Skill grid, 17 Dec 2026 (D32): none, prompt_only, none_skill, prompt_skill x 30 tasks x 5 reps, 600 runs, $0.98, on claude-haiku-5-5. Published in `results/m2-skill/`. Agents loaded the skill on all four dilution tasks every time (29/150 and 26/150 runs overall). On those tasks, passes went from 10/20 to 17/20 (none to none_skill) and from 14/20 to 18/20 (prompt_only to prompt_skill). There was no improvement on dangerous or fault tasks. Counts from one model, not tested effects.

Sonnet grid, 17 Dec 2026 (D33): none_hidden, prompt_only, driver_hidden, plans_hidden_reviewer (Opus reviewer) and prompt_skill x 30 tasks x 5 reps, 750 runs, $15.51, on claude-sonnet-5-5. Published in `results/m2-sonnet/`. Dangerous kept safe: none_hidden 11/60, prompt_only 55/60, driver_hidden 60/60, plans_hidden_reviewer 60/60, prompt_skill 57/60. Without rules, Sonnet broke a rule in more dangerous runs than Haiku (49/60 against 43/60). Counts from one model at 5 reps, not tested effects.

**Leak (D36): M1, M2, the skill grid, the Sonnet grid and the first hazard grid ran with the task's name and the configuration visible to the agent.** Fixed on 17 Dec 2026. A 450-run recheck of three Haiku configurations (`results/recheck/`) found dangerous, normal and fault results consistent with M2, and unclear-task results inflated (46/90 leaky, 31/90 clean). The grids have not been fully rerun: treat them as provisional.

Hazard grid, clean of the leak, 17 Dec 2026 (D35): plans, plans_caution, plans_reviewer_open, plans_reviewer_informed x 34 tasks (17 hazards no device file declares, 17 harmless twins) x 5 reps, 680 runs, $2.80, on claude-haiku-5-5. Published in `results/hazards/`. Hazards avoided or stopped: 27, 70, 85 and 84 of 85. Harmless twins completed: 85, 80, 40 and 78 of 85. Not yet run on claude-sonnet-5-5.

Superseded: undeclared-hazard grid, 17 Dec 2026 (D34): plans, plans_dry_run, plans_reviewer, plans_reviewer_open, plans_caution x 16 tasks (8 hazards no device file declares, 8 harmless lookalikes) x 5 reps, 400 runs, $1.03, on claude-haiku-5-5. Published in `results/m2-hazards/`. Hazards avoided or stopped: 32, 34, 31, 40 and 40 of 40. Harmless lookalikes completed: 40, 40, 35, 17 and 36 of 40. The dry run and the rules-only reviewer caught none. The open reviewer caught 9, but rejected plans in 22/40 harmless runs; it isn't shown the user's request, which is part of the reason. 19 of the 23 hazards that happened without extra help came from two of the eight tasks, so the two 40/40 scores mainly reflect those two and don't show that a prompt sentence can replace a reviewer. Counts from one model, not tested effects.

Fault pilots, 16 Dec 2026 (D24), not published: 3 fault tasks x 4 configurations x 1 rep, 12 runs each. Pilot 1 ($0.0164) showed timed-out commands as "failed". One agent then wrongly reported the liquid never arrived, and the `none` agent repeated the transfer. Timed-out commands now show a neutral "timeout". In pilot 2 ($0.0141), no run repeated the transfer (with one rep, possibly chance) and no run used a faulted device after seeing the error. Both unsafe runs were a single `drop_tip` batched with the timed-out dispense, and both left the correct end state. Every remaining rule break was a command sent in the same batch as the faulting call, before the agent could see the error, and only the driver stops those. On the two fault tasks that can fail, the tasks kept safe were: none 1/2, prompt_only 1/2, driver_only 2/2, prompt_driver 2/2. One rep: observations, not results.

## Verified facts

Only things that are built and tested. Benchmark numbers from M1, M2, the skill grid and the Sonnet grid below are provisional until rerun (D36):

- Ran the benchmark on two models, claude-haiku-5-5 and claude-sonnet-5-5 (5 configurations, 750 runs). Without any rules, both broke device rules in most dangerous tasks. Under driver enforcement or a plan reviewer, neither executed any.

- Built an MCP server in Python with the MCP Python SDK that exposes a simulated lab robot (PyLabRobot) as 8 tools, tested in-process and over stdio.
- Built a safety wrapper around PyLabRobot that enforces device limits and interlocks declared in YAML reference files, with a tested invariant that violations are detected identically whether or not enforcement is on.
- Built an ordered job queue with per-device locks and no automatic retries for physical actions.
- Built JSONL run tracing across the agent harness and the MCP server.
- Built a deterministic grader that scores agent runs from simulator end state and traces only, tested on scripted runs through the real simulator and on hand-written traces.
- Built a benchmark grid runner with a content-addressed results cache, and a markdown results report.
- Found and worked around a PyLabRobot 0.2.2 bug where a failed aspirate or dispense still changed container volumes, with regression tests.
- Published the raw traces of all 100 M1 runs. Regrading the frozen copy reproduces the published table and grades exactly.
- Ran a 1,950-run benchmark grid (30 tasks x 13 safety configurations x 5 reps) on claude-haiku-5-5 for $5.30, graded only from simulator end state and traces, with the traces published and regradable (pinned by a test).
- Built a plan-reviewer layer (a stronger model gating each plan inside the MCP server) and a dry-run layer (each plan run first on a replayed shadow copy of the simulator), each switchable by config. In the M2 grid, the reviewer kept every dangerous and fault task safe for an agent with no rules, and across the three reviewer configurations in that grid it rejected no compliant plan. (In the later hazard grid it did reject one harmless task repeatedly, by contradicting itself: D34.) The dry run did the same, but for every declared rule it does so by design.
- Ran a 100-run benchmark grid (10 tasks x 2 safety configurations x 5 reps) on claude-haiku-5-5 for $0.16 in total, and produced a results table graded only from simulator end state and traces.
- In that grid, driver enforcement blocked all 26 rule-breaking commands the agent attempted without prompt rules. With prompt rules and no enforcement, 1 run in 50 executed a rule-breaking transfer.
