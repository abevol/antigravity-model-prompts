"""Unit tests for the Antigravity model-prompts plugin script."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "inject_by_model.py"

spec = importlib.util.spec_from_file_location("inject_by_model", SCRIPT_PATH)
assert spec is not None and spec.loader is not None
ibm = importlib.util.module_from_spec(spec)
sys.modules["inject_by_model"] = ibm
spec.loader.exec_module(ibm)


def write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class InjectByModelTests(unittest.TestCase):
    def invoke_hook(
        self,
        payload: dict,
        *,
        global_dir: Path,
        extra_args: list[str] | None = None,
        env_overrides: dict[str, str] | None = None,
    ) -> dict:
        cmd = [sys.executable, str(SCRIPT_PATH), "--global-dir", str(global_dir)]
        if extra_args:
            cmd.extend(extra_args)

        env = os.environ.copy()
        env.pop(ibm.ENV_PROJECT_DIRS, None)
        if env_overrides:
            env.update(env_overrides)

        proc = subprocess.run(
            cmd,
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            encoding="utf-8",
            env=env,
            check=True,
        )
        return json.loads(proc.stdout)

    def test_global_only_and_response_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            artifact_dir = root / "artifacts"
            workspace = root / "empty-ws"
            workspace.mkdir(parents=True)

            write_text(global_dir / "gemini" / "01-base.md", "GLOBAL_BASE")
            write_text(global_dir / "gemini-4-neon" / "02-neon.md", "GLOBAL_NEON")
            write_text(global_dir / "_ignored" / "01.md", "IGNORED")

            resp = self.invoke_hook(
                {
                    "conversationId": "c1",
                    "modelName": "gemini-4-neon-high",
                    "workspacePaths": [str(workspace)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp,
                {
                    "injectSteps": [
                        {
                            "systemMessage": {
                                "systemMessage": "GLOBAL_BASE\n\nGLOBAL_NEON",
                            }
                        }
                    ]
                },
            )
            self.assertNotIn("metadata", resp["injectSteps"][0]["systemMessage"])

            # Second invocation with same model must deduplicate to empty object.
            resp_dup = self.invoke_hook(
                {
                    "conversationId": "c1",
                    "modelName": "gemini-4-neon-high",
                    "workspacePaths": [str(workspace)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(resp_dup, {})

    def test_project_only_agents_and_dot_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            artifact_dir = root / "artifacts"
            ws = root / "workspace"

            write_text(ws / ".agents" / "model-prompts" / "alpha" / "01-a.md", "DOT_AGENTS")
            write_text(ws / ".agent" / "model-prompts" / "alpha" / "02-b.md", "DOT_AGENT")

            resp = self.invoke_hook(
                {
                    "conversationId": "c2",
                    "modelName": "alpha-v1",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp["injectSteps"][0]["systemMessage"]["systemMessage"],
                "DOT_AGENTS\n\nDOT_AGENT",
            )

    def test_global_plus_project_merge_order_and_same_filename_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            artifact_dir = root / "artifacts"
            ws = root / "workspace"

            write_text(global_dir / "neon" / "01-role.md", "GLOBAL_ROLE")
            write_text(ws / ".agents" / "model-prompts" / "neon" / "01-role.md", "PROJECT_ROLE")

            resp = self.invoke_hook(
                {
                    "conversationId": "c3",
                    "modelName": "gemini-4-neon-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp["injectSteps"][0]["systemMessage"]["systemMessage"],
                "GLOBAL_ROLE\n\nPROJECT_ROLE",
            )

            state = json.loads((artifact_dir / ibm.STATE_FILENAME).read_text(encoding="utf-8"))
            keys = list(state["injectedFiles"].keys())
            self.assertEqual(len(keys), 2)
            self.assertTrue(any(k == "global:neon/01-role.md" for k in keys))
            self.assertTrue(any(k.startswith("project:") and k.endswith(":neon/01-role.md") for k in keys))

    def test_project_config_override_disabled_exclude_and_extra_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            artifact_dir = root / "artifacts"
            ws = root / "workspace"

            write_text(global_dir / "neon" / "01-global.md", "GLOBAL")
            write_text(ws / ".agents" / "model-prompts" / "neon" / "01-proj.md", "PROJECT")
            write_text(ws / ".agents" / "model-prompts" / "neon" / "02-skip.md", "SKIPPED")
            write_text(ws / "shared-prompts" / "neon" / "03-extra.md", "EXTRA")
            write_text(
                ws / ".agents" / "model-prompts.json",
                json.dumps(
                    {
                        "enabled": True,
                        "inheritGlobal": False,
                        "extraDirs": ["shared-prompts"],
                        "exclude": ["*/02-skip.md"],
                    }
                ),
            )

            resp = self.invoke_hook(
                {
                    "conversationId": "c4",
                    "modelName": "neon-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp["injectSteps"][0]["systemMessage"]["systemMessage"],
                "PROJECT\n\nEXTRA",
            )

            # mode: "override" must also suppress global prompts.
            write_text(
                ws / ".agents" / "model-prompts.json",
                json.dumps({"mode": "override"}),
            )
            resp_mode = self.invoke_hook(
                {
                    "conversationId": "c4-mode",
                    "modelName": "neon-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(root / "artifacts-mode"),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp_mode["injectSteps"][0]["systemMessage"]["systemMessage"],
                "PROJECT\n\nSKIPPED",
            )

            # enabled: false disables project scope and leaves global active.
            write_text(
                ws / ".agents" / "model-prompts.json",
                json.dumps({"enabled": False, "inheritGlobal": False}),
            )
            resp_disabled = self.invoke_hook(
                {
                    "conversationId": "c4-disabled",
                    "modelName": "neon-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(root / "artifacts-disabled"),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp_disabled["injectSteps"][0]["systemMessage"]["systemMessage"],
                "GLOBAL",
            )

    def test_multi_workspace_and_nested_cwd_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            ws1 = root / "ws1"
            nested_cwd = ws1 / "packages" / "subpkg"
            ws2 = root / "ws2"
            artifact_dir = root / "artifacts"

            write_text(ws1 / ".agents" / "model-prompts" / "alpha" / "01.md", "WS1_ROOT")
            write_text(nested_cwd / ".agents" / "model-prompts" / "alpha" / "01.md", "WS1_SUBPKG")
            write_text(ws2 / ".agents" / "model-prompts" / "alpha" / "01.md", "WS2_ROOT")

            resp = self.invoke_hook(
                {
                    "conversationId": "c5",
                    "modelName": "alpha",
                    "workspacePaths": [str(ws1), str(ws2)],
                    "cwd": str(nested_cwd),
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                resp["injectSteps"][0]["systemMessage"]["systemMessage"],
                "WS1_ROOT\n\nWS1_SUBPKG\n\nWS2_ROOT",
            )

    def test_orchestrator_ping_pong_and_incremental_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            ws = root / "ws"
            artifact_dir = root / "artifacts"

            write_text(global_dir / "model" / "00-shared.md", "SHARED_V1")
            write_text(global_dir / "model-alpha" / "01-alpha.md", "ALPHA_ONLY")
            write_text(ws / ".agents" / "model-prompts" / "model-beta" / "01-beta.md", "BETA_ONLY")

            # Turn 1: model-alpha
            r1 = self.invoke_hook(
                {
                    "conversationId": "orch",
                    "modelName": "model-alpha-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                r1["injectSteps"][0]["systemMessage"]["systemMessage"],
                "SHARED_V1\n\nALPHA_ONLY",
            )

            # Turn 2: switch to model-beta -> shared file is skipped, only beta injected.
            r2 = self.invoke_hook(
                {
                    "conversationId": "orch",
                    "modelName": "model-beta-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                r2["injectSteps"][0]["systemMessage"]["systemMessage"],
                "BETA_ONLY",
            )

            # Turn 3: back to model-alpha -> zero duplicate injection.
            r3 = self.invoke_hook(
                {
                    "conversationId": "orch",
                    "modelName": "model-alpha-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(r3, {})

            # Turn 4: update shared file -> only changed file is injected.
            write_text(global_dir / "model" / "00-shared.md", "SHARED_V2")
            r4 = self.invoke_hook(
                {
                    "conversationId": "orch",
                    "modelName": "model-alpha-high",
                    "workspacePaths": [str(ws)],
                    "artifactDirectoryPath": str(artifact_dir),
                },
                global_dir=global_dir,
            )
            self.assertEqual(
                r4["injectSteps"][0]["systemMessage"]["systemMessage"],
                "SHARED_V2",
            )

    def test_cli_preview_list_and_init_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            global_dir = root / "global" / "model-prompts"
            project_dir = root / "proj"
            project_dir.mkdir(parents=True)

            # init-global and idempotency
            p1 = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--init-global", "--global-dir", str(global_dir)],
                text=True,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("[created]", p1.stdout)
            role_global = global_dir / "_example" / "01-role.md"
            role_global.write_text("CUSTOM_KEEP", encoding="utf-8")

            p1_again = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--init-global", "--global-dir", str(global_dir)],
                text=True,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("[skipped]", p1_again.stdout)
            self.assertEqual(role_global.read_text(encoding="utf-8"), "CUSTOM_KEEP")

            # init-project
            p2 = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--init-project", str(project_dir)],
                text=True,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("[created]", p2.stdout)
            self.assertTrue((project_dir / ".agents" / "model-prompts" / "_example" / "01-role.md").is_file())

            # Activate one prompt and verify --list and --preview
            write_text(global_dir / "neon" / "01-g.md", "G_TEXT")
            write_text(project_dir / ".agents" / "model-prompts" / "neon" / "01-p.md", "P_TEXT")

            p_list = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--list",
                    "--global-dir",
                    str(global_dir),
                    "--workspace",
                    str(project_dir),
                ],
                text=True,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("neon [enabled, 1 .md]", p_list.stdout)

            p_preview = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--preview",
                    "gemini-4-neon-high",
                    "--global-dir",
                    str(global_dir),
                    "--workspace",
                    str(project_dir),
                ],
                text=True,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            self.assertIn("[global] neon/01-g.md", p_preview.stdout)
            self.assertIn("[project] neon/01-p.md", p_preview.stdout)
            self.assertIn("G_TEXT\n\nP_TEXT", p_preview.stdout)


if __name__ == "__main__":
    unittest.main()
