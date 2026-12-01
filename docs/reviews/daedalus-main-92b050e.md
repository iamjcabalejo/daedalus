## Argus review

Adds the four SaaS packs, deepens Nest/Next/tRPC/ORM guidance, and updates matrix/badges as claimed, but detection still reports false language gaps and over-attaches Spring guidance; ticket none. Domain `ticketboat` loaded (little applicability to this meta-diff).

**Done well:** `ruby-rails` detect keeps strong globs on Gemfile/Rails config (not bare `**/*.rb`) and documents the ripgrep false-positive risk; matrix adds synthetic S9/S10 for Spring Boot and Laravel command derivation.

**1. [important · correctness] New language packs still leave false "has no stack pack" gaps**
`gaps_for` only clears a language gap when `LANG_PACKS[lang]` intersects detected packs. Ruby, Rust, Java, Kotlin and PHP are in `EXT_LANG` but missing from `LANG_PACKS`, so `wanted` is `set()` and `not wanted` still emits e.g. "rust has no stack pack" even when `rust` / `ruby-rails` / `java-spring` / `php-laravel` loaded — the same fallback H2/J used to show, so `/setup` and the profile keep lying after this coverage change.
- Fix: map `"ruby": {"ruby-rails"}`, `"rust": {"rust"}`, `"java": {"java-spring"}`, `"kotlin": {"java-spring"}`, `"php": {"php-laravel"}` in `LANG_PACKS`; assert gaps empty (or absent those strings) on H2/J/S9/S10.
- Where: `.claude/scripts/detect-stack.py:78-83`; `.claude/scripts/detect-stack.py:884-891`
- Cost: one dict edit plus matrix/results expectation; mirror in plugin copies of the detector
<!-- argus-finding:92b050e-1 -->

**2. [important · correctness] java-spring strong-matches any `.java`/`.kt`, so non-Spring JVM repos get Spring Boot guidance**
`detect.files` treats `**/*.java` and `**/*.kt` as strong, so any JVM tree loads `java-spring` without Spring signals. The pack body is Spring-only (`@PreAuthorize`, `RestTemplate`/`WebClient`, `@SpringBootApplication` entry points). A plain Java library, Android module or Quarkus service then gets Spring idioms and Spring scan entry points — unlike `ruby-rails`, which deliberately avoided bare language globs.
- Fix: strong files = Maven/Gradle + `application*.yml`/`properties` (and optional `**/src/main/java/**` only with a Spring signal); move bare `**/*.java`/`**/*.kt` to `weak`; drop noisy `junit` as a lone strong signal.
- Where: `.claude/skills/stacks/java-spring.md:3-6` (and mirrored plugin/grok-build copies)
- Cost: slightly stricter detection; non-Spring JVM falls back to `_generic` until a real JVM pack exists
<!-- argus-finding:92b050e-2 -->

**3. [important · correctness] FastAPI insert nests Lambda and Packaging under the FastAPI gate**
The new `**When FastAPI is detected:**` block was inserted immediately above `- **Lambda:**` / `- **Packaging:**`, so those bullets are now list children of the FastAPI gate. Roles that skip gated subsections miss Lambda and packaging rules on Django/Flask/Lambda-only roots; previously they were unconditional Build items.
- Fix: close the FastAPI list after its three bullets; restore `- **Lambda:**` and `- **Packaging:**` as sibling Build items (same in every mirrored pack).
- Where: `.claude/skills/stacks/python.md:32-40`
- Cost: markdown-only; no detector change
<!-- argus-finding:92b050e-3 -->

**4. [consider · correctness] Drizzle migrations load the pack but never set `data.migrations.tool`**
`sql-migrations` detect now includes `**/drizzle.config.*`, but `data_facts` still only recognizes flyway/alembic/prisma/rails/django/ef-core/liquibase/dbt. A Drizzle root can get the pack while `profile.roots[].data.migrations` stays `null`, so setup/layer hints and anything reading `migrations.tool` miss Drizzle.
- Fix: add a `drizzle` check (e.g. `drizzle.config.*` or `drizzle/` migrations path) to the `checks` list before/after prisma.
- Where: `.claude/scripts/detect-stack.py:702-704`; `.claude/skills/stacks/sql-migrations.md:9-10`
- Cost: small detector branch; matrix row if you want proof
<!-- argus-finding:92b050e-4 -->

**5. [consider · correctness] Composer deps ignore `require-dev`, so PHPUnit-only apps may miss `test`**
`dependencies()` only reads `composer.json` `require`. `phpunit/phpunit` / `pestphp/pest` commonly live in `require-dev`, so the new non-Laravel branch relies solely on `phpunit.xml*` path hits. A Composer library with PHPUnit in `require-dev` and no xml at the sampled paths gets `install` but no `test`.
- Fix: union `require-dev` (and ideally `require`) when parsing Composer, same as npm’s `devDependencies`.
- Where: `.claude/scripts/detect-stack.py:391-392`; `.claude/scripts/detect-stack.py:614-617`
- Cost: slightly noisier deps set; aligns with npm
<!-- argus-finding:92b050e-5 -->

_Disagree with a finding? Reply on it or in a PR comment; replies are read on the next run._

_Reviewed with Claude Code (`/argus`). Reviews weigh tradeoffs, not style — an empty review means nothing material was found._

<!-- argus-review:iamjcabalejo/daedalus@main:92b050eb315d29c04592e18110d70cf66f9ab404 -->

<details><summary>Run notes</summary>

Config: domain ticketboat from ~/.workflow/config.yml; tickets.system linear from ~/.workflow/config.yml

Mode: local vs c19483b (commit 92b050e). No linked ticket. Not posted.

</details>

<details><summary>findings.json</summary>

```json
{"stacks": ["ci-cd", "go", "iac", "java-spring", "node-js", "php-laravel", "python", "ruby-rails", "rust", "serverless-queues", "sql-migrations", "web-frontend"], "uncovered": [".claude/skills/stacks/SKILL.md", ".claude/skills/stacks/java-spring.md", ".claude/skills/stacks/node-js.md", ".claude/skills/stacks/php-laravel.md", ".claude/skills/stacks/python.md", ".claude/skills/stacks/ruby-rails.md", ".claude/skills/stacks/rust.md", ".claude/skills/stacks/sql-migrations.md", ".claude/skills/stacks/web-frontend.md", "README.md", "docs/assets/proof-argus.svg", "docs/validation/matrix.json", "grok-build/.cursor/rules/stacks/java-spring.mdc", "grok-build/.cursor/rules/stacks/node-js.mdc", "grok-build/.cursor/rules/stacks/php-laravel.mdc", "grok-build/.cursor/rules/stacks/python.mdc", "grok-build/.cursor/rules/stacks/ruby-rails.mdc", "grok-build/.cursor/rules/stacks/rust.mdc", "grok-build/.cursor/rules/stacks/sql-migrations.mdc", "grok-build/.cursor/rules/stacks/web-frontend.mdc", "plugins/daedalus-grok-build/rules/stack-java-spring.mdc", "plugins/daedalus-grok-build/rules/stack-node-js.mdc", "plugins/daedalus-grok-build/rules/stack-php-laravel.mdc", "plugins/daedalus-grok-build/rules/stack-python.mdc", "plugins/daedalus-grok-build/rules/stack-ruby-rails.mdc", "plugins/daedalus-grok-build/rules/stack-rust.mdc", "plugins/daedalus-grok-build/rules/stack-sql-migrations.mdc", "plugins/daedalus-grok-build/rules/stack-web-frontend.mdc", "plugins/daedalus-grok-build/skills/stacks/SKILL.md", "plugins/daedalus-grok-build/skills/stacks/java-spring.md", "plugins/daedalus-grok-build/skills/stacks/node-js.md", "plugins/daedalus-grok-build/skills/stacks/php-laravel.md", "plugins/daedalus-grok-build/skills/stacks/python.md", "plugins/daedalus-grok-build/skills/stacks/ruby-rails.md", "plugins/daedalus-grok-build/skills/stacks/rust.md", "plugins/daedalus-grok-build/skills/stacks/sql-migrations.md", "plugins/daedalus-grok-build/skills/stacks/web-frontend.md", "plugins/daedalus/skills/stacks/SKILL.md", "plugins/daedalus/skills/stacks/java-spring.md", "plugins/daedalus/skills/stacks/node-js.md", "plugins/daedalus/skills/stacks/php-laravel.md", "plugins/daedalus/skills/stacks/python.md", "plugins/daedalus/skills/stacks/ruby-rails.md", "plugins/daedalus/skills/stacks/rust.md", "plugins/daedalus/skills/stacks/sql-migrations.md", "plugins/daedalus/skills/stacks/web-frontend.md"], "domain": "ticketboat", "ac": {"met": 0, "not_met": 0, "not_visible": 0}, "findings": [{"id": "92b050e-1", "severity": "important", "category": "correctness", "family": "FM-19", "title": "New language packs still leave false \\"has no stack pack\\" gaps", "path": ".claude/scripts/detect-stack.py", "line": 78, "new": true}, {"id": "92b050e-2", "severity": "important", "category": "correctness", "family": "FM-19", "title": "java-spring strong-matches any .java/.kt, so non-Spring JVM repos get Spring Boot guidance", "path": ".claude/skills/stacks/java-spring.md", "line": 3, "new": true}, {"id": "92b050e-3", "severity": "important", "category": "correctness", "family": "FM-19", "title": "FastAPI insert nests Lambda and Packaging under the FastAPI gate", "path": ".claude/skills/stacks/python.md", "line": 32, "new": true}, {"id": "92b050e-4", "severity": "consider", "category": "correctness", "family": "FM-19", "title": "Drizzle migrations load the pack but never set data.migrations.tool", "path": ".claude/scripts/detect-stack.py", "line": 702, "new": true}, {"id": "92b050e-5", "severity": "consider", "category": "correctness", "family": "FM-19", "title": "Composer deps ignore require-dev, so PHPUnit-only apps may miss test", "path": ".claude/scripts/detect-stack.py", "line": 391, "new": true}], "not_reviewed": ["plugins/*/scripts/detect-stack.py (treated as mirrors of .claude/scripts/detect-stack.py; LANG_PACKS/composer/data_facts apply identically)", "plugins/** and grok-build/** pack copies beyond spot-check of python.md nesting"], "pack_suggestions": []}
```

</details>

