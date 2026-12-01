---
name: argus-scan
description: Scan a repo (or paths in it), in any language or stack, for exploitable security and business-logic issues with Argus (codebase-scan format). Writes docs/scans/<repo>-<date>.md with rule ids, exploitability, blast radius and a paste-ready fix brief. Read-only. Creates tickets only when you confirm.
disable-model-invocation: true
---

**Grok Build skill** (from `.claude/commands/argus-scan.md`). Invoke as `/argus-scan`. Arguments are the text typed after the command. Scripts and shared skills live under `.claude/`; delegate to subagents by name (`implementer`, `test-runner`, `argus`, `qa-tester`, …).

**Scope of this command:** Read-only security scan. Do not change code, config or tests.
- **File you may create:** `docs/scans/<repo>-<YYYY-MM-DD>.md` in the folder you were started from.
- **Tickets:** create them only after the user confirms the finding list in chat, and only when `--tickets` was passed.

## Rules to follow

- **Token policy:** `.claude/rules/token-policy.md`.
- **Graphify:** this is orientation, so the graph gate applies (`.claude/rules/graphify.md`) when a graph exists. Otherwise use narrow search. Query entry points before reading.
- **Skill:** `argus-rubric`, from the `.claude/` folder this command was loaded from:
  - [`scan.md`](../skills/argus-rubric/scan.md) (scan families and evidence bar);
  - [`config.md`](../skills/argus-rubric/config.md) for how config resolve works;
  - `skills/stacks/failure-modes.md`;
  - the packs listed in `.workflow/profile.json` (or detected) from `skills/stacks/`, for their **Entry points (scan mode)**;
  - `scan-template.md`, for the report shape and evidence bar.
  - Prefer the assembled `rubric.md` from `argus-prepare.py` for the reviewer.

## Target

*(use the text typed after this command; Grok Build skills/commands do not expand `$ARGUMENTS`)*

**Interpret the arguments as:**
- A local repo folder, or `owner/repo`.
  - For `owner/repo`, use a sibling folder with that name if one exists.
  - Otherwise run `gh repo clone <owner/repo> "$(mktemp -d)/repo" -- --depth 1` and remove the clone afterwards.
- Optional paths limit the scope.
- `--tickets` offers to create tickets in the configured system after the scan.

If the arguments are empty, ask which repo and stop.

## Steps

1. **Resolve the checkout and config.**
   - Record HEAD `sha7` and the `owner/repo` (`git remote get-url origin`).
   - Resolve config as `/argus` does: `python3 -I <scripts>/workflow.py config resolve --json --repo <checkout> --workspace <folder you were started from>` (`<scripts>`: where the `project-profile` skill says), and use its `values`. Exit code 3 → show the error and fix, and stop. Read only. See [`config.md`](../skills/argus-rubric/config.md).
2. **Detect stacks.** Run `detect-stack.py --stdout --root <checkout>` (read-only and current even when the saved profile is stale) and take the union of its packs with those in `.workflow/profile.json`, if present. Without the detector, match the repo's files and root manifests against each pack's `detect.files`. Honor `config.stacks` and `extra_stacks`, and note languages that no pack covers (the detector's `gaps`).
3. **Write `scope.txt`** in a temp bundle folder:
   - the paths given, or the whole repo minus `config.ignore`, `node_modules`, `dist`, `build` and `.venv`;
   - the entry points from each detected pack's **Entry points (scan mode)**;
   - for uncovered languages: HTTP routes, webhooks, queue consumers, scheduled jobs, CLI mains, IaC, CI and config files.
4. **Prepare rubric.** Run `python3 -I .claude/scripts/argus-prepare.py --mode scan --bundle <folder> --checkout <checkout> --workspace <folder you were started from> --stacks <detected csv> --extra-stacks <csv> --domain <name|none> --house-rules <csv> --ignore <csv>` (plugin installs prefer `${CLAUDE_PLUGIN_ROOT}/scripts/argus-prepare.py` over `$HOME`; otherwise the workspace or `~/.claude` copy — same path rule as `/argus`). Keep `RUBRIC` / `DOMAIN_PATH`. On failure, show the error and fall back to a manual load of [`scan.md`](../skills/argus-rubric/scan.md) plus the packs.
5. **Spawn `argus`** with this brief:

   ```
   mode: scan
   bundle: <folder>
   checkout: <checkout>
   sha7: <sha7>
   rubric: <RUBRIC or omit when prepare failed>
   config: {stacks: <detected>, extra_stacks: [..], domain: <name|none>, ignore: [..]}
   Read rubric.md once; it is the whole rubric (scan.md, failure modes, packs, domain, scan-template). If rubric is missing, read scan.md, skills/stacks/failure-modes.md, the detected skills/stacks/*.md, domains/<domain>.md and scan-template.md first.
   ```

6. **Validate the report:**
   - Every finding has Issue, Location, Rule, Exploitability, Data at risk, Evidence, Recommended fix.
   - Severity is `critical` or `high`.
   - Secrets are redacted.
   - No finding fails the evidence bar.

   Send one follow-up if anything fails.
7. **Save** the report to `docs/scans/<repo>-<YYYY-MM-DD>.md`.
8. **Reply:**
   - The summary table: severity, rule, location, issue.
   - Stacks covered and uncovered.
   - The saved path.
   - With `--tickets`: the proposed issue titles, followed by a request for confirmation.
9. **On confirmation:** create the issues with the `ticket-adapters` skill's **create** operation in the configured `tickets.system` (Linear, Jira or GitHub Issues; with `none`, print them instead).

   Follow `scan-template.md` → **Creating tickets**, then list the ids.
10. **Clean up** any temp clone.
