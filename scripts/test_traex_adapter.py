#!/usr/bin/env python3
"""Test Traex session, input, permission and failure boundaries without a network."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ADAPTER = Path(__file__).with_name("traex_session.py")
FIRST_ID = "123e4567-e89b-12d3-a456-426614174000"
OTHER_ID = "223e4567-e89b-12d3-a456-426614174000"
FAKE_PROVIDER = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
Path(os.environ["FAKE_CAPTURE"]).write_text(json.dumps({
    "argv": args, "stdin": sys.stdin.read(), "cwd": os.getcwd()}))
def emit(event):
    print(json.dumps(event))
sid = args[args.index("--") + 1] if "resume" in args else os.environ["FAKE_ID"]
mode = os.environ.get("FAKE_MODE", "success")
if mode == "wrong_id":
    sid = os.environ["FAKE_ID"]
if mode == "missing_id":
    sid = None
if mode == "invalid_id":
    sid = 123
if mode != "no_thread":
    emit({"type": "thread.started", "thread_id": sid})
emit({"type": "item.completed", "item": {"type": "error", "message": "startup warning"}})
emit({"type": "turn.started"})
emit({"type": "item.completed", "item": {"type": "reasoning", "text": "not an answer"}})
emit({"type": "item.completed", "item": {"type": "command_execution", "output": "tool output"}})
if mode != "silent":
    emit({"type": "item.completed", "item": {"type": "agent_message", "text": "draft"}})
    emit({"type": "item.completed", "item": {"type": "agent_message",
         "text": 42 if mode == "invalid_answer" else "synthetic answer"}})
if mode == "item_error":
    emit({"type": "item.completed", "item": {"type": "error", "message": "turn error"}})
if mode == "turn_failed":
    emit({"type": "turn.failed", "error": {"message": "synthetic failure"}})
if mode != "incomplete":
    emit({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}})
if mode == "error":
    emit({"type": "error", "message": "synthetic error"})
if mode == "malformed":
    print("not json")
if mode == "array":
    emit([])
if mode == "missing_type":
    emit({})
if mode == "changed_thread":
    emit({"type": "thread.started", "thread_id": os.environ["FAKE_ID"]})
if mode == "nonzero":
    print("synthetic process failure", file=sys.stderr)
    sys.exit(7)
"""


class TraexAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="slashie-traex-adapter-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name).resolve()
        self.workspace = self.work / "chat with spaces"
        self.workspace.mkdir()
        fake = self.work / "provider with spaces"
        fake.write_text(FAKE_PROVIDER, encoding="utf-8")
        fake.chmod(0o700)
        self.capture = self.work / "capture.json"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("SLASHIE_", "TRAEX_", "FAKE_"))}
        self.env.update(TRAEX_CLI=str(fake), SLASHIE_SESSION_DIR=str(self.workspace),
                        SLASHIE_PROMPT="default preamble\nrequest\n\nlink: https://example.test/source",
                        SLASHIE_ARGS="args only", FAKE_ID=FIRST_ID, FAKE_CAPTURE=str(self.capture))

    def run_adapter(self, code=0):
        result = subprocess.run([sys.executable, str(ADAPTER)], env=self.env,
                                input="harness input must not reach the provider",
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def marker(self):
        return self.workspace / "traex-session.json"

    def test_first_and_resume_exact_arguments_and_closed_stdin(self):
        self.assertEqual(self.run_adapter().stdout, "synthetic answer\n")
        capture = json.loads(self.capture.read_text())
        self.assertEqual(capture, {"argv": ["exec", "-C", str(self.workspace), "--json",
                                           "--skip-git-repo-check", "--", self.env["SLASHIE_PROMPT"]],
                                   "stdin": "", "cwd": str(self.workspace)})
        self.assertEqual(json.loads(self.marker().read_text()), {"session_id": FIRST_ID})
        self.assertEqual(self.marker().stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.workspace.iterdir()), [self.marker()])
        self.env.update(SLASHIE_CONTINUE="1", FAKE_ID=OTHER_ID)
        self.run_adapter()
        self.assertEqual(json.loads(self.capture.read_text())["argv"],
                         ["-C", str(self.workspace), "exec", "resume", "--json",
                          "--skip-git-repo-check", "--", FIRST_ID, self.env["SLASHIE_PROMPT"]])
        self.assertEqual(json.loads(self.marker().read_text())["session_id"], FIRST_ID)

    def test_literal_prompt_preamble_source_and_model(self):
        self.env["SLASHIE_PROMPT"] = (
            "  --model not-an-option\n' \" $HOME $(touch injected) `touch injected` ; & | > <\n"
            "line two\tUnicode: café\n\nsource: https://example.test/?a=1&b=2  \n")
        self.env["TRAEX_MODEL"] = "Native Model Name $(touch injected)"
        for continuing in ("0", "1"):
            with self.subTest(continuing=continuing):
                self.env["SLASHIE_CONTINUE"] = continuing
                self.run_adapter()
                args = json.loads(self.capture.read_text())["argv"]
                self.assertEqual(args[-1], self.env["SLASHIE_PROMPT"])
                self.assertEqual(args[args.index("--model") + 1], self.env["TRAEX_MODEL"])
                self.assertFalse((self.workspace / "injected").exists())
                self.assertFalse((self.work / "injected").exists())

    def test_explicit_sandbox_on_first_and_resumed_calls(self):
        for sandbox in ("", "read-only", "workspace-write", "danger-full-access"):
            self.env["TRAEX_SANDBOX"] = sandbox
            prefix = ["--sandbox", sandbox] if sandbox else []
            for continuing in ("0", "1"):
                with self.subTest(sandbox=sandbox, continuing=continuing):
                    self.env["SLASHIE_CONTINUE"] = continuing
                    self.run_adapter()
                    expected = (["-C", str(self.workspace), "exec", "resume"]
                                if continuing == "1" else ["exec", "-C", str(self.workspace)])
                    expected += ["--json", "--skip-git-repo-check", "--"]
                    if continuing == "1":
                        expected.append(FIRST_ID)
                    expected.append(self.env["SLASHIE_PROMPT"])
                    self.assertEqual(json.loads(self.capture.read_text())["argv"], prefix + expected)

    def test_invalid_sandbox_never_launches_or_changes_marker(self):
        original = '{"session_id": "' + FIRST_ID + '"}\n'
        self.marker().write_text(original)
        for sandbox in (" ", "default", "--dangerously-bypass-approvals-and-sandbox",
                        "danger-full-access; touch injected"):
            for continuing in ("0", "1"):
                with self.subTest(sandbox=sandbox, continuing=continuing):
                    self.env.update(TRAEX_SANDBOX=sandbox, SLASHIE_CONTINUE=continuing)
                    result = self.run_adapter(2)
                    self.assertIn("Invalid TRAEX_SANDBOX", result.stderr)
                    self.assertFalse(self.capture.exists())
                    self.assertEqual(self.marker().read_text(), original)

    def test_official_ecosystem_on_first_and_resumed_calls(self):
        for ecosystem in ("", "0", "1"):
            self.env["TRAEX_ECOSYSTEM"] = ecosystem
            for sandbox in ("", "danger-full-access"):
                self.env["TRAEX_SANDBOX"] = sandbox
                prefix = ["--enable", "trae_ecosystem"] if ecosystem == "1" else []
                if sandbox:
                    prefix += ["--sandbox", sandbox]
                for continuing in ("0", "1"):
                    with self.subTest(ecosystem=ecosystem, sandbox=sandbox, continuing=continuing):
                        self.env["SLASHIE_CONTINUE"] = continuing
                        self.run_adapter()
                        args = json.loads(self.capture.read_text())["argv"]
                        self.assertEqual(args[:len(prefix)], prefix)
                        self.assertEqual(args[len(prefix)], "-C" if continuing == "1" else "exec")
                        self.assertEqual(args.count("--enable"), 1 if ecosystem == "1" else 0)
                        self.assertEqual(json.loads(self.marker().read_text())["session_id"], FIRST_ID)

    def test_invalid_ecosystem_never_launches_or_changes_marker(self):
        original = '{"session_id": "' + FIRST_ID + '"}\n'
        self.marker().write_text(original)
        for ecosystem in (" ", "true", "2", "1; touch injected"):
            for continuing in ("0", "1"):
                with self.subTest(ecosystem=ecosystem, continuing=continuing):
                    self.env.update(TRAEX_ECOSYSTEM=ecosystem, SLASHIE_CONTINUE=continuing)
                    result = self.run_adapter(2)
                    self.assertIn("Invalid TRAEX_ECOSYSTEM", result.stderr)
                    self.assertFalse(self.capture.exists())
                    self.assertEqual(self.marker().read_text(), original)

    def test_args_fallback_only_when_prompt_is_absent(self):
        del self.env["SLASHIE_PROMPT"]
        self.env["SLASHIE_ARGS"] = "  fallback\nliteral data  \n"
        self.run_adapter()
        self.assertEqual(json.loads(self.capture.read_text())["argv"][-1], self.env["SLASHIE_ARGS"])
        self.env["SLASHIE_PROMPT"] = " \n "
        self.run_adapter(2)

    def test_cli_override_precedes_path_lookup(self):
        (self.work / "traex").symlink_to(self.env["TRAEX_CLI"])
        self.env["PATH"] = str(self.work) + os.pathsep + self.env.get("PATH", "")
        self.env["TRAEX_CLI"] = str(self.work / "missing-override")
        self.run_adapter(2)
        self.assertFalse(self.capture.exists())
        del self.env["TRAEX_CLI"]
        self.run_adapter()
        self.assertTrue(self.capture.exists())

    def test_uuid_is_preserved_without_normalization(self):
        sid = FIRST_ID.upper()
        self.env["FAKE_ID"] = sid
        self.run_adapter()
        self.assertEqual(json.loads(self.marker().read_text())["session_id"], sid)
        self.env["SLASHIE_CONTINUE"] = "1"
        self.run_adapter()
        self.assertEqual(json.loads(self.capture.read_text())["argv"][-2], sid)

    def test_isolation_and_restart(self):
        directories = [self.workspace, self.work / "other-chat",
                       self.workspace / "topic-one", self.workspace / "topic-two"]
        for index, directory in enumerate(directories):
            directory.mkdir(exist_ok=True)
            sid = f"{index + 1}23e4567-e89b-12d3-a456-426614174000"
            self.env.update(SLASHIE_SESSION_DIR=str(directory), SLASHIE_CONTINUE="0", FAKE_ID=sid)
            self.run_adapter()
        for index, directory in enumerate(directories):
            self.env.update(SLASHIE_SESSION_DIR=str(directory), SLASHIE_CONTINUE="1", FAKE_ID=OTHER_ID)
            self.run_adapter()
            self.assertEqual(json.loads(self.capture.read_text())["argv"][-2],
                             f"{index + 1}23e4567-e89b-12d3-a456-426614174000")

    def test_failures_never_create_or_replace_markers(self):
        modes = ["missing_id", "invalid_id", "no_thread", "invalid_answer", "item_error",
                 "turn_failed", "incomplete", "error", "malformed", "array", "missing_type",
                 "changed_thread", "nonzero"]
        for continuing, existing in (("0", False), ("0", True), ("1", True)):
            for mode in modes + (["wrong_id"] if continuing == "1" else []):
                with self.subTest(continuing=continuing, existing=existing, mode=mode):
                    self.marker().unlink(missing_ok=True)
                    original = '{"session_id": "' + FIRST_ID + '", "untouched": true}\n'
                    if existing:
                        self.marker().write_text(original)
                    self.env.update(SLASHIE_CONTINUE=continuing, FAKE_MODE=mode, FAKE_ID=OTHER_ID)
                    result = self.run_adapter(7 if mode == "nonzero" else 2)
                    self.assertEqual(result.stdout, "")
                    if existing:
                        self.assertEqual(self.marker().read_text(), original)
                    else:
                        self.assertFalse(self.marker().exists())
                    self.assertFalse(list(self.workspace.glob(".traex-session-*.tmp")))

    def test_invalid_saved_marker_never_launches_provider(self):
        self.env["SLASHIE_CONTINUE"] = "1"
        for content in (None, "{", "[]", "{}", '{"session_id": null}',
                        '{"session_id": ""}', '{"session_id": "--last"}',
                        '{"session_id": "123e4567e89b12d3a456426614174000----"}'):
            with self.subTest(content=content):
                self.marker().unlink(missing_ok=True)
                if content is not None:
                    self.marker().write_text(content)
                self.run_adapter(2)
                self.assertFalse(self.capture.exists())
                if content is not None:
                    self.assertEqual(self.marker().read_text(), content)

    def test_missing_executable_and_workspace_fail_without_marker(self):
        self.env["TRAEX_CLI"] = str(self.work / "missing-executable")
        self.run_adapter(2)
        self.assertFalse(self.marker().exists())
        self.assertFalse(self.capture.exists())
        for directory in ("", str(self.work / "missing-directory")):
            self.env["SLASHIE_SESSION_DIR"] = directory
            self.run_adapter(2)
            self.assertFalse(self.capture.exists())

    def test_silent_success_and_recording_flag_do_not_save_transcripts(self):
        self.env.update(FAKE_MODE="silent", SLASHIE_RECORD_TURNS="1")
        self.assertEqual(self.run_adapter().stdout, "\n")
        self.assertEqual(list(self.workspace.iterdir()), [self.marker()])

    def test_marker_replace_failure_keeps_existing_target(self):
        self.marker().mkdir()
        self.run_adapter(2)
        self.assertTrue(self.marker().is_dir())
        self.assertFalse(list(self.workspace.glob(".traex-session-*.tmp")))


if __name__ == "__main__":
    unittest.main()
