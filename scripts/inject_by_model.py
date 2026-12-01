"""Antigravity PreInvocation hook: inject global and project model-specific .md prompts."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PROMPTS_DIR_NAME = "model-prompts"
CONFIG_FILENAME = "model-prompts.json"
IGNORED_PREFIXES = (".", "_")
STATE_FILENAME = ".model_prompt_hook_state.json"
ENV_GLOBAL_DIR = "AGY_MODEL_PROMPTS_GLOBAL_DIR"
ENV_PROJECT_DIRS = "AGY_MODEL_PROMPTS_PROJECT_DIRS"
DOT_DIR_NAMES = (".agents", ".agent")

DEFAULT_TEMPLATES: dict[str, str] = {
    "01-role.md": (
        "# Example Model Role\n\n"
        "Copy and rename this `_example` directory to a target model prefix or identifier "
        "(for example, `claude`, `gemini-4-neon`, or `gemini-4-hydrogen`) to activate these prompts.\n\n"
        "Define the persona, tone, and domain expectations specific to that model here.\n"
    ),
    "02-constraints.md": (
        "# Example Output Constraints\n\n"
        "- List the affected files before applying non-trivial edits.\n"
        "- Run the relevant offline checks or test suite after completing changes.\n"
        "- Report exact command results and exit codes rather than assumptions.\n"
    ),
}


@dataclass(frozen=True)
class ScopeConfig:
    enabled: bool = True
    inherit_global: bool = True
    extra_dirs: tuple[Path, ...] = ()
    exclude: tuple[str, ...] = ()
    config_path: Path | None = None


@dataclass(frozen=True)
class ScopeRoot:
    scope: str  # "global" or "project"
    path: Path
    is_primary_global: bool = False
    exclude: tuple[str, ...] = ()
    config_path: Path | None = None


@dataclass(frozen=True)
class PromptEntry:
    scope: str
    root_path: Path
    rel_posix: str
    state_key: str
    text: str
    digest: str


@dataclass
class ResolutionPlan:
    global_roots: list[ScopeRoot] = field(default_factory=list)
    project_roots: list[ScopeRoot] = field(default_factory=list)
    global_overridden: bool = False
    global_disabled: bool = False
    active_roots: list[ScopeRoot] = field(default_factory=list)
    config_paths: list[Path] = field(default_factory=list)


def is_ignored_name(name: str) -> bool:
    return name.startswith(IGNORED_PREFIXES)


def normalize_model_key(value: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", value.strip().lower()).strip("-")


def normalize_path_input(raw: str | Path) -> Path:
    """Convert local path strings or file:// URIs into expanded Path objects."""
    if isinstance(raw, Path):
        return raw.expanduser()

    text = str(raw).strip()
    if text.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(text)
        local_path = urllib.request.url2pathname(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            local_path = f"//{parsed.netloc}{local_path}"
        return Path(local_path).expanduser()

    return Path(text).expanduser()


def resolve_relative_dir(raw_entry: str, dot_dir: Path, project_root: Path | None = None) -> Path:
    """Resolve an extraDirs entry relative to dot_dir, falling back to project_root."""
    candidate = normalize_path_input(raw_entry)
    if candidate.is_absolute():
        return candidate

    dot_candidate = (dot_dir / candidate).resolve()
    if dot_candidate.exists() or project_root is None:
        return dot_candidate

    root_candidate = (project_root / candidate).resolve()
    if root_candidate.exists():
        return root_candidate

    return dot_candidate


def load_scope_config(config_path: Path, dot_dir: Path, project_root: Path | None = None) -> ScopeConfig:
    """Load optional model-prompts.json configuration safely."""
    if not config_path.is_file():
        return ScopeConfig()

    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return ScopeConfig(config_path=config_path)

    if not isinstance(data, dict):
        return ScopeConfig(config_path=config_path)

    enabled = bool(data.get("enabled", True))
    mode = str(data.get("mode", "")).strip().lower()
    inherit_global = bool(data.get("inheritGlobal", True))
    if mode == "override":
        inherit_global = False

    raw_extra = data.get("extraDirs", [])
    extra_dirs: list[Path] = []
    if isinstance(raw_extra, list):
        for item in raw_extra:
            if isinstance(item, str) and item.strip():
                extra_dirs.append(resolve_relative_dir(item, dot_dir, project_root))

    raw_exclude = data.get("exclude", [])
    exclude: list[str] = []
    if isinstance(raw_exclude, list):
        for item in raw_exclude:
            if isinstance(item, str) and item.strip():
                exclude.append(item.strip())

    return ScopeConfig(
        enabled=enabled,
        inherit_global=inherit_global,
        extra_dirs=tuple(extra_dirs),
        exclude=tuple(exclude),
        config_path=config_path,
    )


def resolve_global_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override.expanduser()
    env_val = os.environ.get(ENV_GLOBAL_DIR, "").strip()
    if env_val:
        return normalize_path_input(env_val)
    return Path.home() / ".gemini" / "config" / PROMPTS_DIR_NAME


def iter_workspace_chain(workspace_root: Path, cwd: Path | None) -> list[Path]:
    """Return directories from workspace_root down to cwd if cwd is inside workspace_root."""
    try:
        ws_resolved = workspace_root.resolve()
    except Exception:
        ws_resolved = workspace_root

    if cwd is None:
        return [ws_resolved]

    try:
        cwd_resolved = cwd.resolve()
    except Exception:
        return [ws_resolved]

    if cwd_resolved == ws_resolved:
        return [ws_resolved]

    try:
        rel = cwd_resolved.relative_to(ws_resolved)
    except ValueError:
        return [ws_resolved]

    chain = [ws_resolved]
    current = ws_resolved
    for part in rel.parts:
        current = current / part
        chain.append(current)
    return chain


def extract_workspace_roots(payload: dict, cli_workspaces: list[Path] | None = None) -> tuple[list[Path], Path | None]:
    raw_cwd = str(payload.get("cwd", "")).strip()
    cwd_path = normalize_path_input(raw_cwd) if raw_cwd else None

    if cli_workspaces:
        return [normalize_path_input(p) for p in cli_workspaces], cwd_path

    raw_ws = payload.get("workspacePaths")
    roots: list[Path] = []
    if isinstance(raw_ws, list):
        for item in raw_ws:
            if isinstance(item, str) and item.strip():
                roots.append(normalize_path_input(item))

    if not roots and cwd_path is not None:
        roots.append(cwd_path)

    return roots, cwd_path


def build_resolution_plan(
    payload: dict,
    *,
    global_dir_override: Path | None = None,
    cli_workspaces: list[Path] | None = None,
    no_global: bool = False,
) -> ResolutionPlan:
    plan = ResolutionPlan()
    seen_global: set[str] = set()
    seen_project: set[str] = set()
    seen_configs: set[str] = set()

    def record_config(cfg_path: Path | None) -> None:
        if cfg_path is None:
            return
        key = cfg_path.resolve().as_posix().lower()
        if key not in seen_configs:
            seen_configs.add(key)
            plan.config_paths.append(cfg_path)

    # 1. Global scope
    global_dir = resolve_global_dir(global_dir_override)
    global_cfg_dir = global_dir.parent
    global_cfg = load_scope_config(global_cfg_dir / CONFIG_FILENAME, global_cfg_dir, global_cfg_dir)
    record_config(global_cfg.config_path)

    if no_global or not global_cfg.enabled:
        plan.global_disabled = True
    else:
        for idx, candidate in enumerate((global_dir, *global_cfg.extra_dirs)):
            try:
                resolved_key = candidate.resolve().as_posix().lower()
            except Exception:
                resolved_key = candidate.as_posix().lower()
            if resolved_key in seen_global:
                continue
            seen_global.add(resolved_key)
            plan.global_roots.append(
                ScopeRoot(
                    scope="global",
                    path=candidate,
                    is_primary_global=(idx == 0),
                    exclude=global_cfg.exclude,
                    config_path=global_cfg.config_path,
                )
            )

    # 2. Project scope
    ws_roots, cwd_path = extract_workspace_roots(payload, cli_workspaces)
    scan_dirs: list[Path] = []
    seen_scan_dirs: set[str] = set()
    for ws_root in ws_roots:
        for directory in iter_workspace_chain(ws_root, cwd_path):
            key = directory.as_posix().lower()
            if key not in seen_scan_dirs:
                seen_scan_dirs.add(key)
                scan_dirs.append(directory)

    for base_dir in scan_dirs:
        for dot_name in DOT_DIR_NAMES:
            dot_dir = base_dir / dot_name
            cfg_path = dot_dir / CONFIG_FILENAME
            prompts_dir = dot_dir / PROMPTS_DIR_NAME
            if not cfg_path.is_file() and not prompts_dir.is_dir():
                continue

            cfg = load_scope_config(cfg_path, dot_dir, base_dir)
            record_config(cfg.config_path)
            if not cfg.enabled:
                continue
            if not cfg.inherit_global:
                plan.global_overridden = True

            for candidate in (prompts_dir, *cfg.extra_dirs):
                try:
                    resolved_key = candidate.resolve().as_posix().lower()
                except Exception:
                    resolved_key = candidate.as_posix().lower()
                if resolved_key in seen_project:
                    continue
                seen_project.add(resolved_key)
                plan.project_roots.append(
                    ScopeRoot(
                        scope="project",
                        path=candidate,
                        is_primary_global=False,
                        exclude=cfg.exclude,
                        config_path=cfg.config_path,
                    )
                )

    # Optional extra project directories from environment variable
    env_proj = os.environ.get(ENV_PROJECT_DIRS, "").strip()
    if env_proj:
        for raw_dir in env_proj.split(os.pathsep):
            if not raw_dir.strip():
                continue
            candidate = normalize_path_input(raw_dir)
            if not candidate.is_absolute() and cwd_path is not None:
                candidate = (cwd_path / candidate).resolve()
            dot_dir = candidate.parent
            cfg = load_scope_config(dot_dir / CONFIG_FILENAME, dot_dir, dot_dir.parent)
            record_config(cfg.config_path)
            if not cfg.enabled:
                continue
            if not cfg.inherit_global:
                plan.global_overridden = True
            for item in (candidate, *cfg.extra_dirs):
                try:
                    resolved_key = item.resolve().as_posix().lower()
                except Exception:
                    resolved_key = item.as_posix().lower()
                if resolved_key in seen_project:
                    continue
                seen_project.add(resolved_key)
                plan.project_roots.append(
                    ScopeRoot(
                        scope="project",
                        path=item,
                        is_primary_global=False,
                        exclude=cfg.exclude,
                        config_path=cfg.config_path,
                    )
                )

    if not plan.global_disabled and not plan.global_overridden:
        plan.active_roots.extend(plan.global_roots)
    plan.active_roots.extend(plan.project_roots)
    return plan


def is_excluded(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    if not patterns:
        return False
    norm = rel_posix.strip("/")
    top_dir = norm.split("/", 1)[0]
    for pattern in patterns:
        if fnmatch.fnmatch(norm, pattern) or fnmatch.fnmatch(top_dir, pattern):
            return True
    return False


def find_matching_dirs(model_name: str, prompts_root: Path) -> list[Path]:
    """Return matching model subdirectories ordered from general to specific."""
    if not model_name or not prompts_root.is_dir():
        return []

    raw_lower = model_name.strip().lower()
    norm_lower = normalize_model_key(model_name)

    exact_matches: list[Path] = []
    partial_matches: list[Path] = []

    for entry in prompts_root.iterdir():
        if not entry.is_dir() or is_ignored_name(entry.name):
            continue
        dir_lower = entry.name.lower()
        dir_norm = normalize_model_key(entry.name)

        if dir_lower == raw_lower or (dir_norm and dir_norm == norm_lower):
            exact_matches.append(entry)
        elif dir_lower in raw_lower or (dir_norm and dir_norm in norm_lower):
            partial_matches.append(entry)

    partial_matches.sort(key=lambda p: (len(p.name), p.name.lower()))
    exact_matches.sort(key=lambda p: p.name.lower())
    return partial_matches + exact_matches


def collect_markdown_files(model_dir: Path) -> list[Path]:
    """Recursively collect active .md files in deterministic relative-path order."""
    files: list[Path] = []
    for md_path in model_dir.rglob("*.md"):
        if not md_path.is_file():
            continue
        rel_parts = md_path.relative_to(model_dir).parts
        if any(is_ignored_name(part) for part in rel_parts):
            continue
        files.append(md_path)

    files.sort(key=lambda p: (p.relative_to(model_dir).as_posix().lower(), p.relative_to(model_dir).as_posix()))
    return files


def make_state_key(root: ScopeRoot, rel_posix: str) -> str:
    if root.scope == "global" and root.is_primary_global:
        return f"global:{rel_posix}"
    try:
        resolved_root = root.path.resolve().as_posix()
    except Exception:
        resolved_root = root.path.as_posix()
    return f"{root.scope}:{resolved_root}:{rel_posix}"


def collect_prompt_entries(
    model_name: str,
    roots: list[ScopeRoot],
) -> tuple[list[tuple[ScopeRoot, Path]], list[PromptEntry]]:
    """Collect ordered prompt entries across active global and project roots."""
    matched_dirs: list[tuple[ScopeRoot, Path]] = []
    entries: list[PromptEntry] = []
    seen_keys: set[str] = set()

    for root in roots:
        if not root.path.is_dir():
            continue
        for model_dir in find_matching_dirs(model_name, root.path):
            if is_excluded(model_dir.name, root.exclude):
                continue
            matched_dirs.append((root, model_dir))
            for md_file in collect_markdown_files(model_dir):
                rel_posix = md_file.relative_to(root.path).as_posix()
                if is_excluded(rel_posix, root.exclude):
                    continue

                state_key = make_state_key(root, rel_posix)
                if state_key in seen_keys:
                    continue
                seen_keys.add(state_key)

                text = md_file.read_text(encoding="utf-8-sig").strip()
                if text:
                    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    entries.append(
                        PromptEntry(
                            scope=root.scope,
                            root_path=root.path,
                            rel_posix=rel_posix,
                            state_key=state_key,
                            text=text,
                            digest=digest,
                        )
                    )

    return matched_dirs, entries


def resolve_state_path(payload: dict) -> Path:
    """Persist dedup state inside the session artifact directory when available."""
    artifact_dir = str(payload.get("artifactDirectoryPath", "")).strip()
    if artifact_dir:
        base = normalize_path_input(artifact_dir)
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base / STATE_FILENAME
        except Exception:
            pass

    transcript_path = str(payload.get("transcriptPath", "")).strip()
    if transcript_path:
        base = normalize_path_input(transcript_path).parent
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base / STATE_FILENAME
        except Exception:
            pass

    conversation_id = str(payload.get("conversationId", "default")).strip()
    safe_id = re.sub(r"[^a-zA-Z0-9_.-]+", "_", conversation_id or "default")
    fallback_dir = Path(tempfile.gettempdir()) / "agy_model_prompt_hooks"
    fallback_dir.mkdir(parents=True, exist_ok=True)
    return fallback_dir / f"{safe_id}.json"


def load_state(state_path: Path) -> dict[str, str]:
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("injectedFiles"), dict):
            return {str(k): str(v) for k, v in data["injectedFiles"].items()}
    except Exception:
        pass
    return {}


def save_state(state_path: Path, injected_files: dict[str, str]) -> None:
    tmp_path = state_path.with_name(f"{state_path.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(
            json.dumps({"injectedFiles": injected_files}, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, state_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass


def build_hook_response(combined_prompt: str) -> dict:
    """Build minimal PreInvocation response compatible with Antigravity protojson/hookcaller."""
    # Omit systemMessage.metadata: Antigravity protojson rejects non-string values and
    # hookcaller.go panics with "type mismatch: cannot convert string to message" on string metadata entries.
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": combined_prompt,
                }
            }
        ]
    }


def handle_hook(
    *,
    global_dir_override: Path | None = None,
    cli_workspaces: list[Path] | None = None,
    no_global: bool = False,
) -> dict:
    raw_input = sys.stdin.read().strip()
    if not raw_input:
        return {}

    payload = json.loads(raw_input)
    model_name = str(payload.get("modelName", "")).strip()
    if not model_name:
        return {}

    plan = build_resolution_plan(
        payload,
        global_dir_override=global_dir_override,
        cli_workspaces=cli_workspaces,
        no_global=no_global,
    )
    _, entries = collect_prompt_entries(model_name, plan.active_roots)
    if not entries:
        return {}

    state_path = resolve_state_path(payload)
    injected_files = load_state(state_path)

    delta_entries = [entry for entry in entries if injected_files.get(entry.state_key) != entry.digest]
    if not delta_entries:
        return {}

    for entry in delta_entries:
        injected_files[entry.state_key] = entry.digest
    save_state(state_path, injected_files)

    combined_prompt = "\n\n".join(entry.text for entry in delta_entries)
    return build_hook_response(combined_prompt)


def load_template_files() -> dict[str, str]:
    templates_dir = Path(__file__).resolve().parent.parent / "templates" / "_example"
    files: dict[str, str] = {}
    if templates_dir.is_dir():
        for md_path in sorted(templates_dir.glob("*.md")):
            if md_path.is_file():
                files[md_path.name] = md_path.read_text(encoding="utf-8")
    return files or dict(DEFAULT_TEMPLATES)


def init_prompts_dir(prompts_root: Path) -> list[tuple[Path, str]]:
    """Create starter _example files under prompts_root without overwriting existing files."""
    example_dir = prompts_root / "_example"
    example_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[Path, str]] = []

    for filename, content in load_template_files().items():
        target = example_dir / filename
        if target.exists():
            results.append((target, "skipped"))
        else:
            target.write_text(content, encoding="utf-8")
            results.append((target, "created"))
    return results


def configure_utf8_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def run_preview(args: argparse.Namespace) -> None:
    configure_utf8_stdout()
    payload = {"cwd": str(Path.cwd())}
    workspaces = args.workspace or None
    plan = build_resolution_plan(
        payload,
        global_dir_override=args.global_dir,
        cli_workspaces=workspaces,
        no_global=args.no_global,
    )
    matched_dirs, entries = collect_prompt_entries(args.preview, plan.active_roots)
    combined = "\n\n".join(entry.text for entry in entries)

    print(f"modelName: {args.preview}")
    print(f"globalOverridden: {plan.global_overridden}")
    print(f"globalDisabled: {plan.global_disabled}")
    print("activeRoots:", [f"[{r.scope}] {r.path}" for r in plan.active_roots])
    print("configPaths:", [str(p) for p in plan.config_paths])
    print("matchedDirs:", [f"[{r.scope}] {d.name} ({r.path})" for r, d in matched_dirs])
    print("matchedFiles:", [f"[{e.scope}] {e.rel_posix}" for e in entries])
    print("--- combinedPrompt ---")
    print(combined)


def run_list(args: argparse.Namespace) -> None:
    configure_utf8_stdout()
    payload = {"cwd": str(Path.cwd())}
    workspaces = args.workspace or None
    plan = build_resolution_plan(
        payload,
        global_dir_override=args.global_dir,
        cli_workspaces=workspaces,
        no_global=args.no_global,
    )

    print(f"globalOverridden: {plan.global_overridden}")
    print(f"globalDisabled: {plan.global_disabled}")
    if plan.config_paths:
        print("configFiles:")
        for cfg in plan.config_paths:
            print(f"  - {cfg}")

    all_roots = [("global", r) for r in plan.global_roots] + [("project", r) for r in plan.project_roots]
    active_set = {(r.scope, r.path.as_posix()) for r in plan.active_roots}
    print("roots:")
    for scope, root in all_roots:
        is_active = (root.scope, root.path.as_posix()) in active_set
        exists = root.path.is_dir()
        status = "active" if (is_active and exists) else ("inactive" if not is_active else "missing")
        print(f"  - [{scope}] {root.path} ({status})")
        if exists:
            subdirs = sorted(entry for entry in root.path.iterdir() if entry.is_dir())
            for subdir in subdirs:
                tag = "ignored" if (is_ignored_name(subdir.name) or is_excluded(subdir.name, root.exclude)) else "enabled"
                md_count = len(collect_markdown_files(subdir))
                print(f"      * {subdir.name} [{tag}, {md_count} .md]")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inject model-specific prompts from global and project model-prompts directories."
    )
    parser.add_argument("--preview", metavar="MODEL_NAME", help="Preview matched dirs, files, and combined prompt.")
    parser.add_argument("--list", action="store_true", help="List discovered global/project roots and model directories.")
    parser.add_argument("--init-global", action="store_true", help="Initialize starter _example templates in global config.")
    parser.add_argument(
        "--init-project",
        nargs="?",
        const=".",
        metavar="PATH",
        help="Initialize starter _example templates in <PATH>/.agents/model-prompts (defaults to cwd).",
    )
    parser.add_argument("--workspace", action="append", type=Path, help="Workspace path(s) for CLI preview/list.")
    parser.add_argument("--global-dir", "--prompts-root", dest="global_dir", type=Path, help="Override global prompts dir.")
    parser.add_argument("--no-global", action="store_true", help="Disable global prompts for this invocation.")
    args = parser.parse_args()

    if args.init_global:
        configure_utf8_stdout()
        target_root = resolve_global_dir(args.global_dir)
        for path, status in init_prompts_dir(target_root):
            print(f"[{status}] {path}")
        return

    if args.init_project is not None:
        configure_utf8_stdout()
        project_base = normalize_path_input(args.init_project).resolve()
        target_root = project_base / ".agents" / PROMPTS_DIR_NAME
        for path, status in init_prompts_dir(target_root):
            print(f"[{status}] {path}")
        return

    if args.list:
        run_list(args)
        return

    if args.preview is not None:
        run_preview(args)
        return

    try:
        result = handle_hook(
            global_dir_override=args.global_dir,
            cli_workspaces=args.workspace,
            no_global=args.no_global,
        )
    except Exception as exc:
        print(f"[inject_by_model] unexpected error: {exc}", file=sys.stderr)
        result = {}

    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
