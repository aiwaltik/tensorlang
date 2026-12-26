# tensorlang/core/progress.py
import sys
import time
import threading
from typing import Optional

class ProgressSpinner:
    """
    Sleek, animated console spinner for the compilation pipeline.
    Displays dynamic in-place progress when debug mode is off.
    """
    FRAMES = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏']

    def __init__(self, target_name: str, enabled: bool = True):
        self.target_name = target_name
        self.enabled = enabled
        self._current_stage = "Начало компиляции..."
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._frame_idx = 0

    def start(self):
        if not self.enabled or not sys.stdout.isatty():
            return
        self._running = True
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def _spin(self):
        while self._running:
            frame = self.FRAMES[self._frame_idx % len(self.FRAMES)]
            self._frame_idx += 1
            text = f"\r\033[36m[{frame}]\033[0m \033[1m{self.target_name}\033[0m \033[90m| {self._current_stage}\033[0m    "
            try:
                sys.stdout.write(text)
                sys.stdout.flush()
            except Exception:
                pass
            time.sleep(0.08)

    def set_stage(self, stage_name: str):
        self._current_stage = stage_name
        if not self.enabled or not sys.stdout.isatty():
            # If not a TTY (or piped), don't spam terminal
            pass

    def finish_success(self, out_file: str, size_bytes: int, sectors: int):
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.2)
        size_str = f"{size_bytes} байт" if size_bytes < 1024 else f"{size_bytes / 1024:.1f} КБ"
        clear_line = "\r\033[K"
        msg = f"{clear_line}\033[92m[✓]\033[0m \033[1m{self.target_name:<28}\033[0m ➔ \033[96m{out_file:<24}\033[0m \033[90m({size_str}, {sectors} секторов)\033[0m\n"
        sys.stdout.write(msg)
        sys.stdout.flush()

    def finish_error(self, err_message: str):
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.2)
        clear_line = "\r\033[K"
        if err_message.startswith("Traceback (most recent call last):"):
            msg = f"{clear_line}{err_message}\n"
        else:
            msg = f"{clear_line}\033[91m[✗]\033[0m \033[1m{self.target_name}\033[0m: \033[91m{err_message}\033[0m\n"
        sys.stdout.write(msg)
        sys.stdout.flush()
