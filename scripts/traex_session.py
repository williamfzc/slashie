#!/usr/bin/env python3
"""Run Traex in a Slashie conversation workspace and save its exact resume ID.

Credentials and tool permissions remain owned by the CLI. Only a successful
JSONL turn updates the private marker; prompts and tool output are not recorded.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid


def session_id(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError("Missing or invalid Traex session ID")
    if str(uuid.UUID(value)) != value.lower():
        raise ValueError("Invalid Traex session ID")
    return value


def parse_result(output, expected_id):
    saved_id = None
    started = completed = False
    answer = ""
    # JSONL uses LF framing; Unicode separators inside JSON strings are data.
    for line in output.split("\n"):
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("Expected a JSONL event object")
        kind = event.get("type")
        if not isinstance(kind, str) or not kind:
            raise ValueError("Missing JSONL event type")
        if kind in ("error", "turn.failed"):
            raise ValueError("Traex reported a failed turn")
        if kind == "thread.started":
            if saved_id is not None or started:
                raise ValueError("Unexpected Traex session change")
            saved_id = session_id(event.get("thread_id"))
            if expected_id is not None and saved_id != expected_id:
                raise ValueError("Traex resumed a different session")
        elif kind == "turn.started":
            if saved_id is None or started or completed:
                raise ValueError("Unexpected Traex turn start")
            started = True
        elif kind == "item.completed":
            item = event.get("item")
            if not isinstance(item, dict):
                raise ValueError("Expected a Traex item object")
            # Native startup diagnostics (such as a moved hooks file) arrive
            # before turn.started and are not a failed execution.
            if item.get("type") == "error" and started:
                raise ValueError("Traex reported an error during the turn")
            if item.get("type") == "agent_message":
                if not started or completed or not isinstance(item.get("text"), str):
                    raise ValueError("Invalid Traex answer")
                answer = item["text"]
        elif kind == "turn.completed":
            if not started or completed:
                raise ValueError("Unexpected Traex turn completion")
            completed = True
    if saved_id is None or not completed:
        raise ValueError("Missing Traex session ID or completed turn")
    return saved_id, answer


def main():
    temporary = None
    try:
        directory = os.environ.get("SLASHIE_SESSION_DIR")
        if not directory or not Path(directory).is_dir():
            raise ValueError("Traex requires an existing SLASHIE_SESSION_DIR; use --session chat")
        workspace = Path(directory).resolve()
        marker = workspace / "traex-session.json"
        prompt = os.environ.get("SLASHIE_PROMPT")
        if prompt is None:
            prompt = os.environ.get("SLASHIE_ARGS", "")
        if not prompt.strip():
            raise ValueError("No prompt supplied")
        cli = (os.environ.get("TRAEX_CLI") or shutil.which("traex")
               or str(Path.home() / ".local/bin/traex"))
        sandbox = os.environ.get("TRAEX_SANDBOX")
        if sandbox and sandbox not in ("read-only", "workspace-write", "danger-full-access"):
            raise ValueError("Invalid TRAEX_SANDBOX; use read-only, workspace-write or danger-full-access")
        ecosystem = os.environ.get("TRAEX_ECOSYSTEM", "")
        if ecosystem not in ("", "0", "1"):
            raise ValueError("Invalid TRAEX_ECOSYSTEM; use 0 or 1")
        command = [cli]
        if ecosystem == "1":
            command.extend(["--enable", "trae_ecosystem"])
        if sandbox:
            command.extend(["--sandbox", sandbox])
        expected_id = None
        if os.environ.get("SLASHIE_CONTINUE") == "1":
            try:
                expected_id = session_id(json.loads(marker.read_text(encoding="utf-8"))["session_id"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ValueError("Saved Traex session is missing or invalid; reset this conversation first") from error
            # resume has no -C option; the working root belongs to the top-level CLI.
            command.extend(["-C", str(workspace), "exec", "resume"])
        else:
            command.extend(["exec", "-C", str(workspace)])
        command.extend(["--json", "--skip-git-repo-check"])
        model = os.environ.get("TRAEX_MODEL")
        if model:
            command.extend(["--model", model])
        command.append("--")
        if expected_id is not None:
            command.append(expected_id)
        command.append(prompt)
        result = subprocess.run(command, cwd=workspace, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, encoding="utf-8")
        if result.returncode:
            print(result.stderr[-2500:] or "Traex exited unsuccessfully.", file=sys.stderr)
            return result.returncode if result.returncode > 0 else 1
        returned_id, answer = parse_result(result.stdout, expected_id)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=workspace,
                                         prefix=".traex-session-", suffix=".tmp",
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"session_id": returned_id}, stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(marker)
        print(answer)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Traex adapter failed: {error}", file=sys.stderr)
        return 2
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
