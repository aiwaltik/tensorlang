"""Headless QEMU integration tests for LamaOS boot, serial POST, shell input, and QMP inspection."""

from __future__ import annotations

import time
from typing import List

import pytest

try:
    from tests.qemu.harness import DEFAULT_IMAGE_PATH, QemuHarness, find_qemu_binary
except ImportError:  # pragma: no cover - direct script execution fallback
    from harness import DEFAULT_IMAGE_PATH, QemuHarness, find_qemu_binary  # type: ignore


pytestmark = pytest.mark.qemu


def _require_qemu_and_image() -> None:
    if find_qemu_binary() is None:
        pytest.skip("QEMU binary (qemu-system-i386 / qemu-system-x86_64) is not installed")
    if not DEFAULT_IMAGE_PATH.is_file():
        pytest.skip(f"LamaOS disk image not found at {DEFAULT_IMAGE_PATH}")


def _wait_for_vga_text(vm: QemuHarness, needle: str, timeout: float = 12.0) -> List[str]:
    deadline = time.monotonic() + timeout
    last_screen: List[str] = []
    while time.monotonic() < deadline:
        last_screen = vm.read_vga_text_screen()
        joined = "\n".join(last_screen)
        assert "PANIC" not in joined.upper(), f"Kernel panic detected on VGA screen:\n{joined}"
        if needle in joined:
            return last_screen
        time.sleep(0.2)
    joined = "\n".join(last_screen)
    raise AssertionError(
        f"Timed out after {timeout:.1f}s waiting for {needle!r} on VGA screen.\n"
        f"Current VGA screen:\n{joined}"
    )


@pytest.mark.qemu
def test_qemu_boot_and_serial_post() -> None:
    """Boot os-image.img headlessly, verify COM1 POST & no PANIC, and run `help` in SHELL.BIN."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        serial_log = vm.wait_for_serial("[LamaOS]", timeout=12.0)
        assert "[LamaOS]" in serial_log

        serial_log = vm.wait_for_serial("[FS] FAT12", timeout=12.0)
        assert "[FS] FAT12" in serial_log
        assert "PANIC" not in serial_log.upper()

        vga_before = _wait_for_vga_text(vm, "LamaOS>", timeout=12.0)
        assert len(vga_before) == 25

        vm.send_keys("help", delay_s=0.04, press_enter=True)

        vga_after = _wait_for_vga_text(vm, "exit   - exit shell", timeout=10.0)
        vga_after_joined = "\n".join(vga_after)

        assert vga_after != vga_before
        assert "LamaOS>" in vga_after_joined
        assert "PANIC" not in vga_after_joined.upper()
        assert "PANIC" not in vm.get_serial_log().upper()


@pytest.mark.qemu
def test_qemu_screendump_and_phys_mem() -> None:
    """Verify physical memory reads (`0x7C00` boot signature) and PPM P6 screendump capture."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        vm.wait_for_serial("[FS] FAT12", timeout=12.0)

        boot_sector = vm.read_phys_mem(0x7C00, 512)
        assert len(boot_sector) == 512
        assert boot_sector.endswith(b"\x55\xaa")

        width, height, rgb_bytes = vm.screendump_ppm()
        assert width > 0 and height > 0
        assert len(rgb_bytes) == width * height * 3
        assert any(channel != 0 for channel in rgb_bytes), "Screendump RGB buffer is completely black"
