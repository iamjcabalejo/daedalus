# Grok Build (formerly Cursor)

Cursor was rebranded as **Grok Build** (2026-11-30). Daedalus still uses the official plugin paths (`.cursor-plugin/`, `~/.cursor/plugins/local`, `${CURSOR_PLUGIN_ROOT}`) because that remains the Grok Build plugin format.

Official docs: [docs.grok.com/build](https://docs.grok.com/build/whats-new).

## Two surfaces

| Surface | Rules format | Where Daedalus puts them |
|---|---|---|
| **Agents Window** | `.mdc` with `description` / `globs` / `alwaysApply` | Plugin `rules/` or thin layer `.cursor/rules/**/*.mdc` |
| **Terminal UI** | Every `*.md` under `.grok/rules/` loads every session | Generated `grok/.grok/rules/*.md` (always-apply contract only) |

Rules needed on both surfaces need a `.grok/rules/*.md` copy (or content in `AGENTS.md`). Stack packs stay Agents Window–only (glob-scoped `.mdc`) so the TUI is not flooded.

Plain `.md` files in `.cursor/rules` are ignored by the Agents Window and read by the Terminal UI for compatibility — Daedalus does not rely on that quirk.

## Install

Prefer the **Grok Build Plugin** (`plugins/daedalus-grok-build`). Script fallback:

```bash
./install.sh --project /path/to/your/repo --grok-build
# --cursor / --grok are aliases of --grok-build
```

That copies `.claude/`, the thin `.cursor/` layer, and Terminal UI rules into `.grok/`.

## CLI

| You use | Update |
|---|---|
| Unified Grok Build CLI | `grok --version` (v2.x) — [install](https://docs.grok.com/build/whats-new) |
| Legacy Cursor CLI (`agent`) | `cursor-agent update --channel grok` |
| Legacy Grok CLI | `grok update --channel unified` |

Probe harness: `--host grok-build` (aliases `--host cursor` / `--host grok`; prefers the `grok` binary, then `agent`).

## Enforcement

Session-level hooks and `readonly` agents are packaging-level. Do not treat Grok Build cells as *enforced* in the guarantees matrix without a passing probe (case K1). See the hardening roadmap W12 / AC-38.
