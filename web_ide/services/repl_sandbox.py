"""Subprocess-isolated Python REPL sandbox for TensorLang Web IDE.

Executes user Python snippets in an isolated child process with a strict wall-clock
timeout so ``sys.exit(...)``, ``quit()``, ``os._exit(...)``, or infinite loops never
terminate or hang the Flask server process.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from typing import Any, Dict, Optional

DEFAULT_REPL_TIMEOUT: float = 5.0
_RESULT_SENTINEL = "\x00__TL_REPL_JSON__:"

_SUBPROCESS_WORKER = r'''
import ast
import builtins
import io
import json
import os
import pickle
import sys
import traceback

SENTINEL = "\x00__TL_REPL_JSON__:"

def _load_state(path):
    ns = {"__name__": "__main__", "__builtins__": builtins}
    if path and os.path.isfile(path):
        try:
            with open(path, "rb") as fh:
                saved = pickle.load(fh)
            if isinstance(saved, dict):
                ns.update(saved)
        except Exception:
            pass
    return ns

def _save_state(path, ns):
    if not path:
        return
    clean = {}
    for k, v in list(ns.items()):
        if k in ("__builtins__", "__name__", "__doc__", "__package__", "__loader__", "__spec__"):
            continue
        try:
            pickle.dumps(v, protocol=pickle.HIGHEST_PROTOCOL)
            clean[k] = v
        except Exception:
            pass
    try:
        with open(path, "wb") as fh:
            pickle.dump(clean, fh, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:
        pass

def _coerce_exit_code(code_val):
    if code_val is None:
        return 0, ""
    if isinstance(code_val, bool):
        return (1 if code_val else 0), ""
    if isinstance(code_val, int):
        return int(code_val), ""
    return 1, str(code_val)

def main():
    state_path = sys.argv[1] if len(sys.argv) > 1 else ""
    src = sys.stdin.read()
    real_stdout = sys.stdout
    buf_out = io.StringIO()
    buf_err = io.StringIO()

    ns = _load_state(state_path)
    ok = True
    exited = False
    exit_code = 0

    sys.stdout = buf_out
    sys.stderr = buf_err
    try:
        tree = ast.parse(src, "<repl>", "exec")
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            prefix_mod = ast.Module(body=tree.body[:-1], type_ignores=[])
            ast.fix_missing_locations(prefix_mod)
            if prefix_mod.body:
                exec(compile(prefix_mod, "<repl>", "exec"), ns)
            expr_node = ast.Expression(body=tree.body[-1].value)
            ast.fix_missing_locations(expr_node)
            val = eval(compile(expr_node, "<repl>", "eval"), ns)
            if val is not None:
                ns["_"] = val
                print(repr(val))
        else:
            exec(compile(tree, "<repl>", "exec"), ns)
    except SystemExit as exc:
        exited = True
        exit_code, msg = _coerce_exit_code(exc.code)
        if msg:
            buf_err.write(msg + "\n")
        ok = (exit_code == 0)
    except BaseException:
        ok = False
        exit_code = 1
        tb_lines = traceback.format_exception(*sys.exc_info())
        filtered = [ln for ln in tb_lines if "_SUBPROCESS_WORKER" not in ln and "in main\n" not in ln]
        buf_err.write("".join(filtered or tb_lines))
    finally:
        sys.stdout = real_stdout
        sys.stderr = sys.__stderr__
        _save_state(state_path, ns)

    out_text = buf_out.getvalue()
    err_text = buf_err.getvalue()
    combined = (out_text + ("\n" if out_text and err_text and not out_text.endswith("\n") else "") + err_text).strip("\r\n")
    meta = {
        "ok": ok,
        "exited": exited,
        "exit_code": exit_code,
        "timed_out": False,
        "stdout": out_text,
        "stderr": err_text,
        "output": combined,
    }
    real_stdout.write(SENTINEL + json.dumps(meta, ensure_ascii=False) + "\n")
    real_stdout.flush()

if __name__ == "__main__":
    main()
'''


class ReplSandbox:
    """Thread-safe subprocess-isolated Python REPL session."""

    def __init__(self, default_timeout: float = DEFAULT_REPL_TIMEOUT) -> None:
        self.default_timeout = float(default_timeout)
        self._lock = threading.Lock()
        fd, state_path = tempfile.mkstemp(prefix="tl_repl_state_", suffix=".pkl")
        os.close(fd)
        try:
            os.remove(state_path)
        except OSError:
            pass
        self._state_path = state_path

    def reset(self) -> None:
        """Clear persisted REPL session variables."""
        with self._lock:
            if os.path.exists(self._state_path):
                try:
                    os.remove(self._state_path)
                except OSError:
                    pass

    def execute(
        self,
        code_str: str,
        *,
        timeout: Optional[float] = None,
        cwd: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute ``code_str`` inside a fresh Python subprocess with persisted variables."""
        effective_timeout = float(timeout if timeout is not None else self.default_timeout)
        effective_timeout = max(0.1, min(effective_timeout, 60.0))
        work_dir = cwd if (cwd and os.path.isdir(cwd)) else os.getcwd()

        if not isinstance(code_str, str) or not code_str.strip():
            return {
                "ok": True,
                "exited": False,
                "exit_code": 0,
                "timed_out": False,
                "stdout": "",
                "stderr": "",
                "output": "",
            }

        env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }

        with self._lock:
            try:
                proc = subprocess.run(
                    [sys.executable, "-u", "-c", _SUBPROCESS_WORKER, self._state_path],
                    input=code_str,
                    cwd=work_dir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=effective_timeout,
                    env=env,
                )
            except subprocess.TimeoutExpired as exc:
                partial_out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
                if _RESULT_SENTINEL in partial_out:
                    partial_out = partial_out.split(_RESULT_SENTINEL, 1)[0]
                msg = f"TimeoutError: REPL execution timed out after {effective_timeout:.1f}s"
                combined = (partial_out.strip() + "\n" + msg).strip() if partial_out.strip() else msg
                return {
                    "ok": False,
                    "exited": False,
                    "exit_code": -1,
                    "timed_out": True,
                    "stdout": partial_out,
                    "stderr": msg,
                    "output": combined,
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "exited": False,
                    "exit_code": 1,
                    "timed_out": False,
                    "stdout": "",
                    "stderr": str(exc),
                    "output": str(exc),
                }

        raw_stdout = proc.stdout or ""
        raw_stderr = proc.stderr or ""
        if _RESULT_SENTINEL in raw_stdout:
            before, payload_line = raw_stdout.rsplit(_RESULT_SENTINEL, 1)
            payload_json = payload_line.strip().splitlines()[0] if payload_line.strip() else "{}"
            try:
                parsed = json.loads(payload_json)
                if before:
                    parsed["stdout"] = before + parsed.get("stdout", "")
                    parsed["output"] = (before + parsed.get("output", "")).strip("\r\n")
                return parsed
            except json.JSONDecodeError:
                pass

        # Fallback if the child exited abruptly via os._exit(N) before writing the sentinel
        rc = int(proc.returncode if proc.returncode is not None else 1)
        combined_fallback = (
            raw_stdout + ("\n" if raw_stdout and raw_stderr else "") + raw_stderr
        ).strip("\r\n")
        return {
            "ok": rc == 0,
            "exited": True,
            "exit_code": rc,
            "timed_out": False,
            "stdout": raw_stdout,
            "stderr": raw_stderr,
            "output": combined_fallback,
        }


DEFAULT_REPL_SANDBOX = ReplSandbox(default_timeout=DEFAULT_REPL_TIMEOUT)


def execute_repl_snippet(
    code_str: str,
    *,
    timeout: Optional[float] = None,
    cwd: Optional[str] = None,
    reset: bool = False,
) -> Dict[str, Any]:
    """Execute ``code_str`` in the default subprocess-isolated REPL sandbox."""
    if reset:
        DEFAULT_REPL_SANDBOX.reset()
    return DEFAULT_REPL_SANDBOX.execute(code_str, timeout=timeout, cwd=cwd)
