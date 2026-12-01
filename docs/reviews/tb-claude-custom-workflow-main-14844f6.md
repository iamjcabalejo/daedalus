## Argus review

Grok Build plugin install paths match AC-1–3: marketplace sources, `plugin.json` names, `${CURSOR_PLUGIN_ROOT}` hooks, local `~/.cursor/plugins/local`, and `install.sh --grok-build` → project `.cursor/` are consistent; main open risk is the plan JSON still naming `daedalus-cursor*` / `build-cursor.sh`. Not reviewed line-by-line: bulk renamed skill/command bodies inside `plugins/daedalus-grok-build*/**` beyond install contracts, and Codex packaging beyond `--check` wiring.

**Done well:** `.cursor-plugin/marketplace.json`, both `.cursor-plugin/plugin.json` manifests, `hooks.json` (`${CURSOR_PLUGIN_ROOT}`), and `install.sh` dest still `.cursor/` were updated together with `scripts/build-grok-build.sh` / `--check` in `test-all.sh`.

**1. [consider · ownership] Plan JSON still contracts `daedalus-cursor*` / `build-cursor.sh` after the rename**
`docs/plans/grok-build-codex-adapters.json` AC-1/AC-2 and T1/file lists still say install paths stay `daedalus-cursor*` and the generator is `scripts/build-cursor.sh` / `cursor-overrides/`, while the md AC, marketplace, and build script use `daedalus-grok-build*` / `build-grok-build.sh`. Tools or verifiers that read the JSON contract will chase missing paths even though user-facing install docs are correct.
- Fix: Re-sync the plan JSON from the md (AC text, T1 title/files, modify paths) via `artifacts.py sync`, or edit the JSON to `build-grok-build.sh` / `grok-build-overrides/` / `daedalus-grok-build*`.
- Where: `docs/plans/grok-build-codex-adapters.json:15-19`; `docs/plans/grok-build-codex-adapters.json:53-58`; `docs/plans/grok-build-codex-adapters.json:150`; `docs/plans/grok-build-codex-adapters.json:194-198`
- Cost: One sync; no runtime install change
<!-- argus-finding:14844f6-1 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:14844f6ecf0024c490d88abdd428c34a9684f05f -->

<details><summary>Run notes</summary>

Config: domain ticketboat from ~/.workflow/config.yml; tickets.system linear from ~/.workflow/config.yml

Mode: local --working-tree · SCOPE=working-tree · FILES_CHANGED=291 · DIFF_LINES=5772 · SHA7=14844f6

Focus: Grok Build plugin install must not break (marketplace, plugin.json, CURSOR_PLUGIN_ROOT, install.sh --grok-build, build-grok-build.sh)

</details>

<details><summary>findings.json</summary>

```json
{"stacks": ["ci-cd", "go", "iac", "python"], "uncovered": [".cursor-plugin/marketplace.json", "install.sh", "scripts/build-grok-build.sh", "scripts/build-codex.sh", "scripts/reinstall-grok-build-daedalus.sh", "README.md", "docs/guides/grok-build.md", "plugins/daedalus-grok-build/.cursor-plugin/plugin.json", "plugins/daedalus-grok-build-qa/.cursor-plugin/plugin.json"], "domain": "ticketboat", "ac": {"met": 6, "not_met": 0, "not_visible": 0}, "findings": [{"id": "14844f6-1", "severity": "consider", "category": "ownership", "family": "FM-19", "title": "Plan JSON still contracts daedalus-cursor* / build-cursor.sh after the rename", "path": "docs/plans/grok-build-codex-adapters.json", "line": 15, "new": true}], "not_reviewed": ["plugins/daedalus-grok-build/skills/**", "plugins/daedalus-grok-build/commands/**", "plugins/daedalus-grok-build/scripts/lib/**", "plugins/daedalus-grok-build-qa/scripts/**", "codex/**", "docs/plans/plug-and-play-workflow.md", "docs/plans/daedalus-hardening-roadmap.md"], "pack_suggestions": []}
```

</details>
