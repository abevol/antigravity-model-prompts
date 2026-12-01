# Antigravity Model Prompts

[English](./README.md) | [简体中文](./README.zh-CN.md)

An Antigravity native plugin that dynamically injects model-specific Markdown system prompts before each model invocation (`PreInvocation`), supporting both **global** and **project-level** configurations with incremental per-file deduplication.

## Features

- **Dual-Scope Discovery**: Automatically loads prompts from your global `~/.gemini/config/model-prompts/` directory and your workspace `.agents/model-prompts/` or `.agent/model-prompts/` directories.
- **Ancestor Walk for Nested Projects**: When `cwd` is inside a subdirectory of a workspace, directories from the workspace root down to `cwd` are discovered in outer-to-inner order.
- **Flexible JSON Configuration**: Optional `model-prompts.json` files allow enabling/disabling scopes, suppressing global prompts in override mode, adding extra directories, and excluding files or folders by glob pattern.
- **Layered Model Matching**: Matches subdirectories case-insensitively and by normalized model keys, loading substring matches from shortest to longest before exact matches.
- **Incremental Scope-Isolated Deduplication**: Persists SHA-256 digests per conversation in `artifactDirectoryPath/.model_prompt_hook_state.json` using scope-prefixed keys, preventing duplicate injection across model switches and Orchestrator planner/executor alternating turns.
- **Host-Compatible Hook Output**: Emits the minimal `injectSteps[].systemMessage` contract compatible with Antigravity `protojson` and `hookcaller`.
- **Zero External Dependencies**: Uses only the Python 3 standard library.

## Repository Structure

```text
antigravity-model-prompts/
├── plugin.json
├── hooks.json
├── assets/
│   └── logo.svg
├── scripts/
│   └── inject_by_model.py
├── skills/
│   └── model-prompts/
│       └── SKILL.md
├── templates/
│   └── _example/
│       ├── 01-role.md
│       └── 02-constraints.md
├── tests/
│   └── test_inject_by_model.py
├── LICENSE
├── README.md
└── README.zh-CN.md
```

## Installation

### Install Online via Antigravity CLI

```bash
agy plugin install https://github.com/abevol/antigravity-model-prompts
```

### Install from a Local Directory

```bash
git clone https://github.com/abevol/antigravity-model-prompts.git
agy plugin install ./antigravity-model-prompts
```

To verify a local plugin bundle before or after installation:

```bash
agy plugin validate ./antigravity-model-prompts --strict --json
```

### Manual Installation

Copy the plugin directory to your global plugins root `~/.gemini/config/plugins/model-prompts/`, or to `<workspace>/.agents/plugins/model-prompts/` for workspace-only usage, then reload or manage it from the Antigravity Customizations page.

## Global and Project Configuration

### Global Scope

- Prompt directory: `~/.gemini/config/model-prompts/`
- Optional config file: `~/.gemini/config/model-prompts.json`
- Environment variable override: `AGY_MODEL_PROMPTS_GLOBAL_DIR`

### Project Scope

- Prompt directories: `<workspace>/.agents/model-prompts/` and `<workspace>/.agent/model-prompts/`
- Optional config file: `<workspace>/.agents/model-prompts.json` or `<workspace>/.agent/model-prompts.json`
- Environment variable extension: `AGY_MODEL_PROMPTS_PROJECT_DIRS` using the OS path separator

### Configuration Schema

Both global and project scopes support an optional `model-prompts.json` sibling file:

```json
{
  "enabled": true,
  "inheritGlobal": true,
  "mode": "merge",
  "extraDirs": [
    "shared-prompts"
  ],
  "exclude": [
    "legacy-*",
    "*/draft-*.md"
  ]
}
```

| Field | Scope | Default | Description |
| :--- | :--- | :--- | :--- |
| `enabled` | Global & Project | `true` | Set to `false` to disable prompt loading for this scope. |
| `inheritGlobal` | Project | `true` | Set to `false` to suppress global prompts whenever this project config is active. |
| `mode` | Project | `"merge"` | Setting `"override"` is equivalent to `"inheritGlobal": false`. |
| `extraDirs` | Global & Project | `[]` | Additional prompt root directories. Relative paths resolve against the dot-dir, falling back to the project root. |
| `exclude` | Global & Project | `[]` | Glob patterns matched against top-level directory names or relative POSIX file paths. |

### Merge Order

When both scopes are active, prompts are concatenated in the following order:

1. Global prompts from `~/.gemini/config/model-prompts/` and global `extraDirs`.
2. Project prompts discovered from each workspace root down to `cwd`, in `.agents` then `.agent` order, followed by project `extraDirs`.

## Model Matching and File Enumeration

- Any directory or file path segment starting with `.` or `_` (such as `_example` or `_disabled`) is skipped.
- Model subdirectories are matched against `modelName` case-insensitively and after normalizing non-alphanumeric separators to `-`.
- Substring directory matches are ordered from shortest to longest directory name, followed by exact directory name matches.
- Within each matched directory, `*.md` files are collected recursively in case-insensitive relative path order; empty files are ignored.

## Incremental Deduplication Mechanism

Each conversation stores injected file hashes in `artifactDirectoryPath/.model_prompt_hook_state.json`, falling back to the parent directory of `transcriptPath` or the system temp directory.

Keys are prefixed by scope so identically named files in global and project directories remain independent:

- Primary global directory: `global:<relative_posix_path>`
- Global extra directories and project directories: `<scope>:<resolved_root>:<relative_posix_path>`

On subsequent turns or Orchestrator model switches, only newly matched or modified `.md` files are emitted. When nothing changed, the script outputs `{}`.

## CLI Commands

```bash
# Initialize starter templates without overwriting existing files
python scripts/inject_by_model.py --init-global
python scripts/inject_by_model.py --init-project /path/to/workspace

# Inspect active roots, configs, and discovered model directories
python scripts/inject_by_model.py --list --workspace /path/to/workspace

# Preview resolved prompts for a specific model name
python scripts/inject_by_model.py --preview "gemini-4-neon-high" --workspace /path/to/workspace

# Preview project-only prompts while ignoring global prompts
python scripts/inject_by_model.py --preview "gemini-4-neon-high" --workspace /path/to/workspace --no-global
```

## Development and Testing

Run the unit test suite with standard library `unittest`:

```bash
python -m unittest discover -s tests -v
```

## Troubleshooting

- **Hook output rejected or ignored**: Ensure `build_hook_response` outputs only `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}` without a `metadata` field. Antigravity `protojson` rejects non-string metadata values and `hookcaller` panics on string metadata entries.
- **Previously failed conversation does not retry**: Delete `.model_prompt_hook_state.json` inside that conversation's artifact directory or start a new conversation.

## License

[MIT](./LICENSE)
