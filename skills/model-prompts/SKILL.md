---
name: model-prompts
description: Manage, preview, and initialize global and project-level model-specific Markdown system prompts for the model-prompts plugin.
---

# Model Prompts Management

The `model-prompts` plugin dynamically injects model-specific Markdown instructions before each model invocation via `PreInvocation`. It supports both global user-level prompts and project workspace-level prompts with incremental per-file deduplication.

## Configuration Scopes and Merge Order

1. **Global Scope**: `~/.gemini/config/model-prompts/` with optional `~/.gemini/config/model-prompts.json`.
2. **Project Scope**: `<workspace>/.agents/model-prompts/` and `<workspace>/.agent/model-prompts/` with optional sibling `model-prompts.json` files. When `cwd` is inside a nested subdirectory of a workspace, ancestor directories from the workspace root down to `cwd` are scanned from outer to inner.

When both scopes are active, **global prompts are injected first**, followed by **project prompts**. Setting `"inheritGlobal": false` or `"mode": "override"` in a project `model-prompts.json` suppresses global prompts for that workspace.

## Directory Matching and Deduplication

- Directories and files whose path segments start with `.` or `_` are ignored.
- Model subdirectories are matched case-insensitively and normalized against `modelName`: substring matches run from shortest to longest directory name, followed by exact matches.
- State is persisted per conversation in `artifactDirectoryPath/.model_prompt_hook_state.json` using scope-prefixed keys so global and project files never collide.

## Diagnostic and Initialization Commands

Run `scripts/inject_by_model.py` from the plugin directory or by full path:

```bash
# List discovered global and project prompt roots and subdirectories
python scripts/inject_by_model.py --list --workspace /path/to/workspace

# Preview resolved prompts for a given modelName
python scripts/inject_by_model.py --preview "gemini-4-neon-high" --workspace /path/to/workspace

# Initialize starter _example templates without overwriting existing files
python scripts/inject_by_model.py --init-global
python scripts/inject_by_model.py --init-project /path/to/workspace
```

## Hook Response Contract Note

Do not add a `metadata` field to `injectSteps[].systemMessage`. Antigravity `protojson` rejects array values and `hookcaller` panics with `type mismatch: cannot convert string to message` on string metadata entries.
