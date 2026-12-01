# Security Policy

## Supported versions

Security fixes are applied to the latest release of the Daedalus plugin and to `main` of this repository. Older tags and forks are not supported unless a maintainer says otherwise.

| Version | Supported |
|---|---|
| Latest plugin release (`plugins/daedalus`) | Yes |
| `main` | Yes |
| Older tagged releases | Best effort only |

## What this project is (scope)

Daedalus is a **developer workflow** (prompts, hooks, and stdlib Python/Bash scripts) that runs on a developer's machine inside Claude Code or Cursor. It detects a target project's stack, plans work, runs trusted project commands, reviews diffs (Argus), and optionally drives browser QA.

**In scope for security reports:**

- Hub scripts under `.claude/scripts/` (detector, `workflow.py`, trust store, config resolver, artifact tooling)
- Session hooks and install paths (`install.sh`, plugin packaging)
- Command trust and unsafe-command handling ([docs/guides/trust-and-policy.md](docs/guides/trust-and-policy.md), [ARCHITECTURE.md](ARCHITECTURE.md) § Safety model)
- Prompt/instruction flaws that cause the workflow to run untrusted or unsafe commands without asking, leak secrets into artifacts, or weaken trust/policy guarantees
- Supply-chain issues in this repository's CI, packaging, or published plugin contents

**Out of scope (please use the right channel):**

- Vulnerabilities in **target applications** that Daedalus happens to open (report those to the application owners)
- Issues that require a compromised OS, stolen cloud credentials, or knowingly approving a harmful action in the host UI
- Model hallucinations or one-off bad agent runs that do not follow a reproducible path through Daedalus's own files or tooling
- Social engineering against contributors that does not involve a project defect

For design context, see the draft threat model: [docs/plans/daedalus-hardening-threat-model.md](docs/plans/daedalus-hardening-threat-model.md).

## Reporting a vulnerability

**Please do not open a public GitHub issue for security vulnerabilities.**

1. Prefer [GitHub Private Vulnerability Reporting](https://github.com/iamjcabalejo/daedalus/security/advisories/new) on this repository.
2. If private reporting is unavailable, email the maintainer listed on the [GitHub profile](https://github.com/iamjcabalejo) with a clear subject such as `Daedalus security report`.

Include as much of the following as you can:

- Affected commit SHA or plugin version
- A minimal, reproducible path (files, commands, config)
- Impact (e.g. untrusted command execution, secret exposure, trust bypass)
- Whether you believe the issue is exploitable without user error

We will acknowledge receipt as soon as practical, assess severity, and coordinate a fix and disclosure timeline. Please give us a reasonable window before public disclosure.

## Safe harbor

We will not pursue legal action against researchers who:

- Make a good-faith effort to avoid privacy violations, data destruction, and service disruption
- Report findings promptly through the channels above
- Do not exploit the issue beyond what is needed to demonstrate it

## Hardening work in progress

Command trust is enforced today through prompts and `workflow.py config commands`; stronger script-level enforcement is tracked on the hardening roadmap ([docs/plans/daedalus-hardening-roadmap.md](docs/plans/daedalus-hardening-roadmap.md)). Reports that strengthen those guarantees are especially welcome.
