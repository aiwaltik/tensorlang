"""Headless QEMU QMP & Serial Test Harness for LamaOS 16-bit Real Mode testing."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IMAGE_PATH = REPO_ROOT / "os-image.img"


class QemuError(RuntimeError):
    """Base exception for QEMU harness errors."""


class QemuQmpError(QemuError):
    """Raised when a QMP command returns an error."""


_CHAR_KEY_MAP: Dict[str, str] = {
    " ": "spc",
    ".": "dot",
    "/": "slash",
    "\\": "backslash",
    "-": "minus",
    "=": "equal",
    ":": "shift-semicolon",
    "_": "shift-minus",
    "\n": "ret",
    "\t": "tab",
    ";": "semicolon",
    ",": "comma",
    "'": "apostrophe",
    '"': "shift-apostrophe",
    "[": "bracket_left",
    "]": "bracket_right",
    "{": "shift-bracket_left",
    "}": "shift-bracket_right",
    "`": "grave_accent",
    "~": "shift-grave_accent",
    "!": "shift-1",
    "@": "shift-2",
    "#": "shift-3",
    "$": "shift-4",
    "%": "shift-5",
    "^": "shift-6",
    "&": "shift-7",
    "*": "shift-8",
    "(": "shift-9",
    ")": "shift-0",
    "+": "shift-equal",
    "<": "shift-comma",
    ">": "shift-dot",
    "?": "shift-slash",
    "|": "shift-backslash",
}

_SPECIAL_KEY_ALIASES: Dict[str, str] = {
    "enter": "ret",
    "return": "ret",
    "space": "spc",
    "escape": "esc",
}

_VALID_SPECIAL_KEYS = {
    "esc",
    "tab",
    "up",
    "down",
    "left",
    "right",
    "spc",
    "ret",
    "ctrl-c",
    "ctrl-d",
    "ctrl-z",
    "backspace",
    "delete",
    "insert",
    "home",
    "end",
    "pgup",
    "pgdn",
    *(f"f{i}" for i in range(1, 13)),
}

_MOUSE_BUTTON_BITS: Dict[str, int] = {
    "left": 1,
    "middle": 2,
    "right": 4,
}


def find_qemu_binary() -> Optional[str]:
    """Auto-discover QEMU system emulator binary, preferring i386 for 16-bit Real Mode speed."""
    env_bin = os.environ.get("QEMU_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin

    candidates = [
        r"C:\Program Files\qemu\qemu-system-i386.exe",
        shutil.which("qemu-system-i386"),
        shutil.which("qemu-system-i386.exe"),
        r"C:\Program Files\qemu\qemu-system-x86_64.exe",
        shutil.which("qemu-system-x86_64"),
        shutil.which("qemu-system-x86_64.exe"),
        r"C:\Program Files (x86)\qemu\qemu-system-i386.exe",
        r"C:\Program Files (x86)\qemu\qemu-system-x86_64.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def _allocate_ephemeral_port(exclude: Tuple[int, ...] = ()) -> int:
    """Allocate a free ephemeral TCP port on 127.0.0.1."""
    for _ in range(16):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
            if port not in exclude:
                return port
    raise QemuError("Failed to allocate unique ephemeral localhost TCP port")


def _char_to_qemu_key(ch: str) -> str:
    """Map a single character to QEMU HMP sendkey key name."""
    if "a" <= ch <= "z" or "0" <= ch <= "9":
        return ch
    if "A" <= ch <= "Z":
        return f"shift-{ch.lower()}"
    if ch in _CHAR_KEY_MAP:
        return _CHAR_KEY_MAP[ch]
    raise ValueError(f"Unsupported character for QEMU sendkey: {ch!r}")


def _parse_ppm_p6(data: bytes) -> Tuple[int, int, bytes]:
    """Parse binary PPM (P6) image bytes into (width, height, rgb_bytes)."""
    n = len(data)
    idx = 0

    def _read_token() -> bytes:
        nonlocal idx
        while idx < n:
            b = data[idx]
            if b in (9, 10, 13, 32):  # whitespace
                idx += 1
            elif b == 35:  # '#' comment to end of line
                while idx < n and data[idx] != 10:
                    idx += 1
            else:
                break
        start = idx
        while idx < n and data[idx] not in (9, 10, 13, 32, 35):
            idx += 1
        return data[start:idx]

    magic = _read_token()
    if magic != b"P6":
        raise QemuError(f"Expected PPM P6 header, got {magic!r}")

    width_tok = _read_token()
    height_tok = _read_token()
    maxval_tok = _read_token()
    if not width_tok or not height_tok or not maxval_tok:
        raise QemuError("Truncated PPM P6 header")

    width = int(width_tok)
    height = int(height_tok)
    maxval = int(maxval_tok)
    if width <= 0 or height <= 0 or maxval <= 0 or maxval > 255:
        raise QemuError(f"Invalid PPM dimensions/maxval: {width}x{height} maxval={maxval}")

    # Skip potential comments and the single whitespace separator before raw pixel data
    while idx < n and data[idx] == 35:
        while idx < n and data[idx] != 10:
            idx += 1
    if idx >= n or data[idx] not in (9, 10, 13, 32):
        raise QemuError("Missing whitespace delimiter after PPM maxval")
    # Handle CRLF if written in text mode on Windows, unless remaining matches exact RGB size
    expected_bytes = width * height * 3
    if data[idx : idx + 2] == b"\r\n" and (n - (idx + 2)) == expected_bytes:
        idx += 2
    else:
        idx += 1

    rgb = data[idx : idx + expected_bytes]
    if len(rgb) < expected_bytes:
        raise QemuError(
            f"Truncated PPM pixel payload: got {len(rgb)} bytes, expected {expected_bytes}"
        )
    return width, height, rgb


class QemuHarness:
    """Context-managed headless QEMU instance with QMP JSON control and COM1 serial capture."""

    def __init__(
        self,
        fda_path: Optional[Union[str, Path]] = None,
        *,
        qemu_bin: Optional[str] = None,
        copy_image: bool = True,
        enable_ne2k: bool = False,
        extra_args: Optional[Sequence[str]] = None,
        connect_timeout: float = 10.0,
    ) -> None:
        self.source_fda_path = Path(fda_path) if fda_path is not None else DEFAULT_IMAGE_PATH
        if not self.source_fda_path.is_absolute():
            self.source_fda_path = (REPO_ROOT / self.source_fda_path).resolve()

        self.qemu_bin = qemu_bin or find_qemu_binary()
        self.copy_image = copy_image
        self.enable_ne2k = enable_ne2k
        self.extra_args = list(extra_args) if extra_args else []
        self.connect_timeout = connect_timeout

        self.qmp_port: int = 0
        self.ser_port: int = 0
        self.ne2k_active: bool = False
        self.qmp_events: List[Dict[str, Any]] = []

        self._temp_dir: Optional[Path] = None
        self._working_fda_path: Optional[Path] = None
        self._stderr_path: Optional[Path] = None
        self._stderr_file: Optional[Any] = None

        self.proc: Optional[subprocess.Popen[bytes]] = None
        self._qmp_sock: Optional[socket.socket] = None
        self._qmp_rx_buf = bytearray()
        self._qmp_lock = threading.Lock()

        self._ser_sock: Optional[socket.socket] = None
        self._serial_buf = bytearray()
        self._serial_cond = threading.Condition()
        self._serial_thread: Optional[threading.Thread] = None
        self._closed = False
        self._tmp_counter = 0

    def __enter__(self) -> "QemuHarness":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def start(self) -> None:
        """Launch headless QEMU, negotiate QMP, attach COM1 serial reader, and start CPU."""
        if self.proc is not None:
            return
        if not self.qemu_bin or not Path(self.qemu_bin).is_file():
            raise FileNotFoundError(
                "QEMU executable not found (checked C:\\Program Files\\qemu and PATH)"
            )
        if not self.source_fda_path.is_file():
            raise FileNotFoundError(f"Floppy image not found: {self.source_fda_path}")

        self._closed = False
        self._temp_dir = Path(tempfile.mkdtemp(prefix="lamaos_qemu_"))

        if self.copy_image:
            self._working_fda_path = self._temp_dir / "fda_working.img"
            shutil.copyfile(self.source_fda_path, self._working_fda_path)
        else:
            self._working_fda_path = self.source_fda_path

        if self.enable_ne2k:
            net_variants: List[Tuple[bool, List[str]]] = [
                (
                    True,
                    [
                        "-netdev",
                        "user,id=n0",
                        "-device",
                        "ne2k_isa,iobase=0x300,irq=9,netdev=n0",
                    ],
                ),
                (
                    True,
                    [
                        "-netdev",
                        "user,id=n0",
                        "-device",
                        "ne2k_pci,netdev=n0",
                    ],
                ),
                (False, []),
            ]
        else:
            net_variants = [(False, [])]

        last_err: Optional[Exception] = None
        for is_ne2k, net_args in net_variants:
            try:
                self._launch_once(net_args)
                self.ne2k_active = is_ne2k
                return
            except Exception as exc:
                last_err = exc
                self._cleanup_sockets_and_proc()

        self.close()
        raise QemuError(f"Failed to start QEMU ({self.qemu_bin}): {last_err}") from last_err

    def _launch_once(self, net_args: Sequence[str]) -> None:
        assert self._temp_dir is not None and self._working_fda_path is not None
        assert self.qemu_bin is not None

        self.qmp_port = _allocate_ephemeral_port()
        self.ser_port = _allocate_ephemeral_port(exclude=(self.qmp_port,))
        self._qmp_rx_buf.clear()
        self.qmp_events.clear()
        with self._serial_cond:
            self._serial_buf.clear()

        self._stderr_path = self._temp_dir / "qemu_stderr.log"
        self._stderr_file = open(self._stderr_path, "wb")

        fda_arg = f"file={self._working_fda_path.as_posix()},format=raw,if=floppy,index=0"
        compact_args: List[str] = []
        if "-m" not in self.extra_args:
            compact_args.extend(["-m", "64"])
        if "-accel" not in self.extra_args and "-machine" not in self.extra_args:
            compact_args.extend(["-accel", "tcg,tb-size=32"])
        cmd: List[str] = [
            self.qemu_bin,
            "-drive",
            fda_arg,
            "-display",
            "none",
            "-no-reboot",
            "-S",
            *compact_args,
            "-qmp",
            f"tcp:127.0.0.1:{self.qmp_port},server,nowait",
            "-serial",
            f"tcp:127.0.0.1:{self.ser_port},server,nowait",
            *net_args,
            *self.extra_args,
        ]

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_file,
            creationflags=creationflags,
        )

        deadline = time.monotonic() + self.connect_timeout
        self._ser_sock = self._connect_tcp(self.ser_port, deadline)
        self._serial_thread = threading.Thread(
            target=self._serial_reader_loop,
            name=f"qemu-serial-{self.ser_port}",
            daemon=True,
        )
        self._serial_thread.start()

        self._qmp_sock = self._connect_tcp(self.qmp_port, deadline)
        greeting = self._read_qmp_json(timeout=max(1.0, deadline - time.monotonic()))
        if "QMP" not in greeting:
            raise QemuQmpError(f"Unexpected QMP greeting: {greeting!r}")

        self.qmp("qmp_capabilities")
        self.qmp("cont")

    def _connect_tcp(self, port: int, deadline: float) -> socket.socket:
        last_err: Optional[Exception] = None
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                stderr_txt = self._read_stderr()
                raise QemuError(
                    f"QEMU exited early (code={self.proc.returncode}): {stderr_txt.strip()}"
                )
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=0.5)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return sock
            except OSError as exc:
                last_err = exc
                time.sleep(0.03)
        raise TimeoutError(f"Timed out connecting to QEMU localhost:{port} ({last_err})")

    def _read_stderr(self) -> str:
        if self._stderr_file is not None:
            try:
                self._stderr_file.flush()
            except OSError:
                pass
        if self._stderr_path is not None and self._stderr_path.is_file():
            try:
                return self._stderr_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""
        return ""

    def _serial_reader_loop(self) -> None:
        sock = self._ser_sock
        if sock is None:
            return
        sock.settimeout(0.25)
        while not self._closed:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            with self._serial_cond:
                self._serial_buf.extend(chunk)
                self._serial_cond.notify_all()
        with self._serial_cond:
            self._serial_cond.notify_all()

    def _read_qmp_json(self, timeout: float) -> Dict[str, Any]:
        if self._qmp_sock is None:
            raise QemuQmpError("QMP socket is not connected")
        deadline = time.monotonic() + timeout
        while True:
            nl_idx = self._qmp_rx_buf.find(b"\n")
            if nl_idx != -1:
                raw_line = bytes(self._qmp_rx_buf[:nl_idx]).strip()
                del self._qmp_rx_buf[: nl_idx + 1]
                if not raw_line:
                    continue
                msg = json.loads(raw_line.decode("utf-8", errors="replace"))
                if not isinstance(msg, dict):
                    raise QemuQmpError(f"Non-object QMP JSON message: {msg!r}")
                return msg

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for QMP JSON message")

            self._qmp_sock.settimeout(min(remaining, 0.5))
            try:
                chunk = self._qmp_sock.recv(4096)
            except socket.timeout:
                if self.proc is not None and self.proc.poll() is not None:
                    raise QemuError(
                        f"QEMU exited while awaiting QMP reply: {self._read_stderr().strip()}"
                    )
                continue
            if not chunk:
                raise QemuQmpError("QMP socket closed by QEMU")
            self._qmp_rx_buf.extend(chunk)

    def qmp(
        self,
        command: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: float = 10.0,
    ) -> Any:
        """Execute a synchronous QMP command, safely queuing any interleaved async events."""
        with self._qmp_lock:
            if self._qmp_sock is None:
                raise QemuQmpError("QMP socket is not connected")
            payload: Dict[str, Any] = {"execute": command}
            if arguments is not None:
                payload["arguments"] = arguments
            wire = (json.dumps(payload) + "\n").encode("utf-8")
            self._qmp_sock.sendall(wire)

            deadline = time.monotonic() + timeout
            while True:
                remaining = max(0.05, deadline - time.monotonic())
                msg = self._read_qmp_json(timeout=remaining)
                if "event" in msg and "return" not in msg and "error" not in msg:
                    self.qmp_events.append(msg)
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for QMP {command!r} response")
                    continue
                if "error" in msg:
                    raise QemuQmpError(f"QMP {command!r} failed: {msg['error']}")
                if "return" in msg:
                    return msg["return"]

    def hmp(self, cmd: str) -> str:
        """Execute a QEMU Human Monitor Protocol (HMP) command via QMP."""
        res = self.qmp("human-monitor-command", {"command-line": cmd})
        return res if isinstance(res, str) else str(res)

    def get_serial_log(self) -> str:
        """Return all COM1 serial output captured so far."""
        with self._serial_cond:
            raw = bytes(self._serial_buf)
        return raw.decode("utf-8", errors="replace")

    def wait_for_serial(self, substring: str, timeout: float = 12.0) -> str:
        """Wait until `substring` appears in COM1 serial output and return the full serial log."""
        deadline = time.monotonic() + timeout
        with self._serial_cond:
            while True:
                current = self._serial_buf.decode("utf-8", errors="replace")
                if substring in current:
                    return current
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    stderr_txt = self._read_stderr().strip()
                    raise TimeoutError(
                        f"Timed out after {timeout:.1f}s waiting for serial substring "
                        f"{substring!r}.\nCaptured serial ({len(current)} chars):\n{current!r}"
                        + (f"\nQEMU stderr: {stderr_txt}" if stderr_txt else "")
                    )
                if self.proc is not None and self.proc.poll() is not None:
                    # Drain brief remaining socket buffer before failing
                    self._serial_cond.wait(timeout=0.1)
                    current = self._serial_buf.decode("utf-8", errors="replace")
                    if substring in current:
                        return current
                    raise QemuError(
                        f"QEMU exited (code={self.proc.returncode}) before serial {substring!r}.\n"
                        f"Serial: {current!r}\nStderr: {self._read_stderr().strip()}"
                    )
                self._serial_cond.wait(timeout=min(remaining, 0.25))

    def send_keys(
        self,
        text: str,
        delay_s: float = 0.04,
        press_enter: bool = False,
    ) -> None:
        """Send typed characters to guest PS/2 keyboard via HMP `sendkey`."""
        idx = 0
        n = len(text)
        while idx < n:
            ch = text[idx]
            if ch == "\r":
                if idx + 1 < n and text[idx + 1] == "\n":
                    idx += 1
                    continue
                key_name = "ret"
            else:
                key_name = _char_to_qemu_key(ch)
            self.hmp(f"sendkey {key_name}")
            if delay_s > 0:
                time.sleep(delay_s)
            idx += 1

        if press_enter:
            self.hmp("sendkey ret")
            if delay_s > 0:
                time.sleep(delay_s)

    def send_special_key(self, key_name: str) -> None:
        """Send a special key (`esc`, `tab`, `f1..f12`, arrows, `spc`, `ret`, `ctrl-c`)."""
        norm = key_name.strip().lower()
        norm = _SPECIAL_KEY_ALIASES.get(norm, norm)
        if norm not in _VALID_SPECIAL_KEYS and not norm.startswith(("ctrl-", "alt-", "shift-")):
            raise ValueError(f"Unsupported special key: {key_name!r}")
        self.hmp(f"sendkey {norm}")

    send_key = send_special_key

    def mouse_move(self, dx: int, dy: int) -> None:
        """Move guest PS/2 mouse by relative delta `(dx, dy)` via HMP."""
        self.hmp(f"mouse_move {int(dx)} {int(dy)}")

    def mouse_click(self, button: str = "left") -> None:
        """Click and release guest PS/2 mouse button (`left`, `middle`, `right`) via HMP."""
        norm = button.strip().lower()
        if norm not in _MOUSE_BUTTON_BITS:
            raise ValueError(f"Unsupported mouse button {button!r}; expected left/middle/right")
        mask = _MOUSE_BUTTON_BITS[norm]
        self.hmp(f"mouse_button {mask}")
        time.sleep(0.03)
        self.hmp("mouse_button 0")

    def _next_temp_path(self, prefix: str, suffix: str) -> Path:
        if self._temp_dir is None:
            raise QemuError("QemuHarness is not started")
        self._tmp_counter += 1
        return self._temp_dir / f"{prefix}_{self._tmp_counter}{suffix}"

    def read_phys_mem(self, phys_addr: int, size: int) -> bytes:
        """Dump `size` bytes from physical address `phys_addr` via `pmemsave` and clean up temp file."""
        if size < 0:
            raise ValueError(f"Invalid size: {size}")
        if size == 0:
            return b""

        tmp_file = self._next_temp_path("pmem", ".bin")
        try:
            try:
                self.qmp(
                    "pmemsave",
                    {
                        "val": int(phys_addr),
                        "size": int(size),
                        "filename": str(tmp_file),
                    },
                )
            except QemuQmpError:
                self.hmp(f'pmemsave {int(phys_addr)} {int(size)} "{tmp_file.as_posix()}"')

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if tmp_file.is_file() and tmp_file.stat().st_size >= size:
                    break
                time.sleep(0.02)

            if not tmp_file.is_file():
                raise QemuError(f"pmemsave did not produce output file at {tmp_file}")
            data = tmp_file.read_bytes()
            if len(data) != size:
                raise QemuError(f"pmemsave returned {len(data)} bytes, expected {size}")
            return data
        finally:
            tmp_file.unlink(missing_ok=True)

    def read_vga_text_screen(self) -> List[str]:
        """Read 4000-byte VGA text buffer at `0xB8000` and decode 25x80 screen in `cp866`."""
        raw = self.read_phys_mem(0xB8000, 4000)
        lines: List[str] = []
        for row in range(25):
            row_chars = bytearray(80)
            base = row * 160
            for col in range(80):
                ch = raw[base + col * 2]
                row_chars[col] = 0x20 if ch == 0x00 else ch
            lines.append(row_chars.decode("cp866", errors="replace").rstrip(" "))
        return lines

    def screendump_ppm(self) -> Tuple[int, int, bytes]:
        """Capture QEMU display to temporary PPM (`P6`), return `(w, h, rgb_bytes)`, and delete temp file."""
        tmp_ppm = self._next_temp_path("screen", ".ppm")
        try:
            try:
                self.qmp("screendump", {"filename": str(tmp_ppm)})
            except QemuQmpError:
                self.hmp(f'screendump "{tmp_ppm.as_posix()}"')

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if tmp_ppm.is_file() and tmp_ppm.stat().st_size > 16:
                    break
                time.sleep(0.02)

            if not tmp_ppm.is_file():
                raise QemuError(f"screendump did not produce PPM file at {tmp_ppm}")
            raw_ppm = tmp_ppm.read_bytes()
            return _parse_ppm_p6(raw_ppm)
        finally:
            tmp_ppm.unlink(missing_ok=True)

    def _cleanup_sockets_and_proc(self) -> None:
        self._closed = True
        if self._qmp_sock is not None:
            try:
                with self._qmp_lock:
                    self._qmp_sock.settimeout(0.5)
                    self._qmp_sock.sendall(b'{"execute": "quit"}\n')
            except OSError:
                pass
            try:
                self._qmp_sock.close()
            except OSError:
                pass
            self._qmp_sock = None

        if self._ser_sock is not None:
            try:
                self._ser_sock.close()
            except OSError:
                pass
            self._ser_sock = None

        if self._serial_thread is not None and self._serial_thread.is_alive():
            self._serial_thread.join(timeout=1.0)
        self._serial_thread = None

        if self.proc is not None:
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=2.0)
                except OSError:
                    pass
            self.proc = None

        if self._stderr_file is not None:
            try:
                self._stderr_file.close()
            except OSError:
                pass
            self._stderr_file = None

    def close(self) -> None:
        """Shut down QEMU cleanly and delete all temporary files."""
        self._cleanup_sockets_and_proc()
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None
            self._working_fda_path = None
            self._stderr_path = None
