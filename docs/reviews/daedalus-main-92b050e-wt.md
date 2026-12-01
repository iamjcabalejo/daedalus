## Argus review

Working-tree fixes close the detector/pack bugs from the last pass (LANG_PACKS, java-spring over-match, FastAPI nesting, drizzle, composer `require-dev`), but regenerating Agents Window rules from `detect.files` alone drops Spring/Rails auto-attach on source edits; ticket none. Domain `ticketboat` loaded (little applicability). Not covered by a stack pack: token-policy / workflow-contract / most mirrored `.mdc` and pack docs (listed in JSON).

**Done well:** `python.md` restores `**When FastAPI is detected:**` as a sibling after Packaging so Lambda/Packaging stay unconditional Build items across the mirrored packs.

**1. [important · architecture] Spring/Rails stack rules no longer auto-attach when editing the source that needs them**
`stack_rule` sets Cursor/plugin `globs` from `detect.files` only (`globs_csv(files)`), while weak patterns are notes-only. After `java-spring` moved `**/*.java`/`**/*.kt` (and build manifests) to `weak`, generated/committed rules attach only on `application*.yml|yaml|properties`. Editing a `@RestController` / service in a Spring Boot app does not load Build/Review guidance (authz, timeouts, transactions). `ruby-rails` has the same shape (Gemfile/config globs; `**/*.rb` weak-only). Agents Window stack delivery is glob-scoped `.mdc`, so this is the primary attach path failing—not a cosmetic frontmatter tweak.
- Fix: emit `globs` from `files + weak` (or language source extensions + strong manifests) in `stack_rule`, keep pack *selection* on files+signals only; regenerate `.cursor` / `grok-build` / plugin stack rules. Regression: open a `.java` controller in a Spring fixture and confirm `java-spring` rule attaches.
- Where: `scripts/build-grok-build.sh:274`; `.cursor/rules/stacks/java-spring.mdc:3`; `.cursor/rules/stacks/ruby-rails.mdc:3`
- Cost: broader auto-attach (including plain `.java` in non-Spring trees when that rule is installed); detection false-positives stay fixed if selection still ignores weak-alone
<!-- argus-finding:92b050e-1 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Findings weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:92b050eb315d29c04592e18110d70cf66f9ab404+wt-0d3ae564d330 -->

<details><summary>Run notes</summary>

Config: domain ticketboat from /Users/fullscale/.workflow/config.yml; tickets.system linear from /Users/fullscale/.workflow/config.yml

Scope: working-tree · fingerprint sha256:0d3ae564d330ad67288317b0656e32c28ad89ad0d66ebcf76b34751f37020dd1 · files 31 · diff_lines 1040

</details>

<details><summary>findings.json</summary>

```json
{
  "schema": "daedalus.review-findings/1",
  "stacks": ["ci-cd", "go", "iac", "java-spring", "php-laravel", "python", "ruby-rails", "rust", "serverless-queues"],
  "uncovered": [
    ".claude/rules/token-policy.md",
    ".claude/skills/stacks/java-spring.md",
    ".claude/skills/stacks/python.md",
    ".claude/skills/workflow-contract/SKILL.md",
    ".cursor/rules/stacks/java-spring.mdc",
    ".cursor/rules/stacks/php-laravel.mdc",
    ".cursor/rules/stacks/python.mdc",
    ".cursor/rules/stacks/ruby-rails.mdc",
    ".cursor/rules/stacks/rust.mdc",
    ".cursor/rules/workflow/token-policy.mdc",
    "docs/guides/development-cycle.md",
    "grok-build/.cursor/rules/stacks/java-spring.mdc",
    "grok-build/.cursor/rules/stacks/python.mdc",
    "grok-build/.cursor/rules/workflow/token-policy.mdc",
    "grok/.grok/rules/token-policy.md",
    "plugins/daedalus-grok-build/rules/stack-java-spring.mdc",
    "plugins/daedalus-grok-build/rules/stack-python.mdc",
    "plugins/daedalus-grok-build/rules/token-policy.mdc",
    "plugins/daedalus-grok-build/skills/stacks/java-spring.md",
    "plugins/daedalus-grok-build/skills/stacks/python.md",
    "plugins/daedalus-grok-build/skills/workflow-contract/SKILL.md",
    "plugins/daedalus/skills/stacks/java-spring.md",
    "plugins/daedalus/skills/stacks/python.md",
    "plugins/daedalus/skills/workflow-contract/SKILL.md",
    "plugins/daedalus/skills/workflow-contract/rules/token-policy.md",
    "scripts/build-grok-build.sh"
  ],
  "domain": "ticketboat",
  "ac": {"met": 0, "not_met": 0, "not_visible": 0},
  "findings": [
    {
      "id": "92b050e-1",
      "severity": "important",
      "category": "architecture",
      "family": "FM-19",
      "title": "Spring/Rails stack rules no longer auto-attach when editing the source that needs them",
      "path": "scripts/build-grok-build.sh",
      "line": 274,
      "new": true
    }
  ],
  "not_reviewed": [
    "plugins/*/scripts/detect-stack.py (mirrors of .claude/scripts/detect-stack.py; LANG_PACKS/composer/drizzle hunks assumed identical)",
    "token-policy prose mirrors beyond spot-check of .claude/rules/token-policy.md"
  ],
  "pack_suggestions": []
}
```

</details>
