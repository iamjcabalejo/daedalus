## Configuration

The command resolves config with `workflow.py config resolve --json` and passes the result in the brief. The resolver reads every level (repository, workspace, user, organization), including the legacy `.argus.yml` files, and applies the merge rules in code; never read or combine config files yourself. `workflow.py config explain <key>` shows where a value came from and what was ignored.
- **Key placement.** In `.workflow/config.yml`, `stacks`, `extra_stacks`, `domain`, `tickets`, `ignore` and `house_rules` are top-level, and Argus-only settings live under `review:` (`header`, `max_findings`, `severity`, `post`). Legacy `.argus.yml` files keep `severity` and `post` top-level, with `header` and `max_findings` under `review:`; the resolver lifts them to `review.severity` / `review.post`.
- **Sources.** The brief lists the files the resolver read (`config.sources`), and the saved review's run notes name the file that supplied `domain` and `tickets.system` (or "default").

Every key is documented in [config-template.yml](config-template.yml).

Defaults when nothing is configured:
- `stacks: auto`
- `domain: none`
- `tickets.system: auto` (Linear if a key matches and the MCP is available, else GitHub `#N` closing refs, else none)
- `ignore`: lockfiles, vendored, generated and minified files, snapshots
- no severity overrides
- header "Argus review"
