---
name: new-task
description: Analyze task complexity and create actionable implementation plan
disable-model-invocation: true
---

**Grok Build skill** (from `.claude/commands/new-task.md`). Invoke as `/new-task`. Arguments are the text typed after the command. Scripts and shared skills live under `.claude/`; delegate to subagents by name (`implementer`, `test-runner`, `argus`, `qa-tester`, …).

**Scope:** This command produces a **task breakdown and implementation plan** only. It does **not** write to `docs/plans/` and does **not** run the full Plan → Code → Review cycle. For the full compounding cycle, use **feature-plan** to create a plan at `docs/plans/<feature-slug>.md`, then run **project-manager** with that plan path.

Analyze the following task and create a clear, actionable implementation plan.

**Profile and orientation:** read `.workflow/profile.json` for the roots, layers, packs and commands (or `detect-stack.py --stdout --root <repo>` if missing). Use a graph only when the project has one (`.claude/rules/graphify.md`); otherwise narrow search. Write concrete file paths either way.

## Task

*(use the text typed after this command; Grok Build skills/commands do not expand `$ARGUMENTS`)*

## Agent Definitions

**Apply the agent-selection skill** (`.claude/skills/agent-selection/SKILL.md`): identify relevant agents from `.claude/agents/` and apply their perspective to the analysis and implementation plan.

**Relevant roles for this command (task breakdown):** `implementer` (per layer), `tech-stack-researcher`, `technical-writer`. Use the subset that matches the task. The stack comes from the profile and the packs' Build sections, never from this file.

## Analysis framework

### 1. Task breakdown
- Understand requirements
- Identify dependencies
- List affected files/components
- Estimate complexity (Small / Medium / Large)

### 2. Time estimation
- **Small**: 1–2 hours (simple bug fix, minor feature)
- **Medium**: Half day to 1 day (new component, API endpoint)
- **Large**: 2–5 days (complex feature, multiple integrations)
- **Very Large**: 1+ week (major refactor, new subsystem)

### 3. Risk assessment
- Unknown dependencies, API limitations, data migration needs, breaking changes, third-party service issues

### 4. Implementation steps
- Sequential steps per affected layer, in order: data → api / worker → ui → infra, then testing and documentation
- For each layer, the units in the pack's natural order (for example schema → repository → service → handler, or component → page → data wiring) and tests in the root's test framework

### 5. Success criteria
- Feature works as specified; tests pass; no regressions; code reviewed; documented

## Output format

- **Task analysis**: Type, Complexity, Estimated time, Priority
- **Implementation plan**: Phased steps with checkboxes
- **Files to modify/create**
- **Dependencies**: Packages, env vars
- **Testing strategy**
- **Potential issues and mitigations**
- **Next steps**: e.g. run feature-plan then project-manager for full cycle

Provide a clear, actionable plan. For full Plan → Code → Review/Test cycle, direct the user to feature-plan and project-manager.
