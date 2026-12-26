"""Gate G7: Comprehensive Headless QEMU QMP & Physical-RAM End-to-End Tests for LamaOS v5.0."""

from __future__ import annotations

import struct
import time
from typing import List

import pytest

from tests.qemu.harness import DEFAULT_IMAGE_PATH, QemuHarness, find_qemu_binary

pytestmark = pytest.mark.qemu


def _require_qemu_and_image() -> None:
    if find_qemu_binary() is None:
        pytest.skip("QEMU binary (qemu-system-i386 / qemu-system-x86_64) is not installed")
    if not DEFAULT_IMAGE_PATH.is_file():
        pytest.skip(f"LamaOS disk image not found at {DEFAULT_IMAGE_PATH}")


def _wait_for_vga_text(vm: QemuHarness, needle: str, timeout: float = 14.0) -> List[str]:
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
def test_lamaos_v5_boot_kcb_mcb_and_proctable_in_ram() -> None:
    """Verify LamaOS v5.0 boot sequence, KCB @ 0x0800, MCB @ 0x3000/0x9000, and ProcessTable."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True, enable_ne2k=True) as vm:
        serial_log = vm.wait_for_serial("[READY] LamaOS v5.0 boot complete", timeout=15.0)
        assert "[LamaOS] Kernel v5.0" in serial_log
        assert "[MEM] MCB" in serial_log
        assert "[FS] FAT12 Hierarchical" in serial_log
        assert "PANIC" not in serial_log.upper()

        _wait_for_vga_text(vm, "LamaOS>", timeout=14.0)

        # Inspect KCB at physical 0x08000 (0x0800:0x0000)
        kcb_hdr = vm.read_phys_mem(0x08000, 64)
        magic, ver = struct.unpack_from("<HH", kcb_hdr, 0)
        assert magic == 0x4C4B, f"Expected KCB magic 0x4C4B ('LK'), got {magic:#06x}"
        assert ver == 0x0500, f"Expected KCB version 0x0500, got {ver:#06x}"

        # Inspect Low Pool MCB @ 0x30000 (SHELL.BIN allocated -> tag 'M'=0x4D, in_use=1, pid=1)
        low_mcb = vm.read_phys_mem(0x30000, 16)
        assert low_mcb[0] in (0x4D, 0x5A)
        assert low_mcb[1] == 1  # in_use == 1 (SHELL.BIN)

        # Inspect High Pool MCB @ 0x90000 (free head -> tag 'Z'=0x5A)
        high_mcb = vm.read_phys_mem(0x90000, 16)
        assert high_mcb[0] in (0x4D, 0x5A)

        # Inspect ProcessTable slot 0 @ 0x08200 (0x0800:0x0200): SHELL.BIN PID=1 RUNNING
        proc0 = vm.read_phys_mem(0x08200, 32)
        pid, state, parent_pid, code_seg = struct.unpack_from("<HHHH", proc0, 0)
        assert pid == 1
        assert state == 1
        assert parent_pid == 0
        assert code_seg == 0x3001


@pytest.mark.qemu
def test_lamaos_v5_hierarchical_fs_and_child_process_isolation() -> None:
    """Verify mkdir/cd/pwd, file redirection, child process exec (/BIN/HELLO.BIN), and clean return."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        _wait_for_vga_text(vm, "LamaOS>", timeout=15.0)

        vm.send_keys("mkdir WORK", delay_s=0.03, press_enter=True)
        time.sleep(0.4)
        vm.send_keys("cd WORK", delay_s=0.03, press_enter=True)
        _wait_for_vga_text(vm, "WORK", timeout=10.0)

        vm.send_keys("echo V5_OK > NOTE.TXT", delay_s=0.03, press_enter=True)
        time.sleep(0.5)
        vm.send_keys("cat NOTE.TXT", delay_s=0.03, press_enter=True)
        _wait_for_vga_text(vm, "V5_OK", timeout=10.0)

        # Launch external /BIN/HELLO.BIN from inside A:\WORK via PATH resolution and verify return!
        vm.send_keys("hello", delay_s=0.03, press_enter=True)
        time.sleep(0.8)
        vm.send_keys("pwd", delay_s=0.03, press_enter=True)
        screen = _wait_for_vga_text(vm, "WORK", timeout=10.0)
        assert "LamaOS>" in "\n".join(screen)
        assert "PANIC" not in vm.get_serial_log().upper()


@pytest.mark.qemu
def test_lamaos_v5_gui_mode13_and_clean_exit_to_shell() -> None:
    """Launch GUI.BIN (Mode 0x13), capture PPM screendump, press ESC, verify clean return to text shell."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        _wait_for_vga_text(vm, "LamaOS>", timeout=15.0)

        vm.send_keys("gui", delay_s=0.04, press_enter=True)
        time.sleep(1.8)

        w, h, rgb = vm.screendump_ppm()
        assert w >= 320 and h >= 200
        # Verify rich non-black Mode 0x13 desktop rendering
        non_black = sum(1 for i in range(0, len(rgb), 30) if (rgb[i] or rgb[i + 1] or rgb[i + 2]))
        assert non_black > 50, "Expected rendered GUI desktop pixels in Mode 0x13"
        assert "PANIC" not in vm.get_serial_log().upper()

        # Press ESC to cleanly exit GUI.BIN (mouse.shutdown + vga.reset -> retf back to SHELL.BIN!)
        vm.send_special_key("esc")
        time.sleep(0.8)
        vm.send_keys("whoami", delay_s=0.04, press_enter=True)
        screen = _wait_for_vga_text(vm, "LamaOS>", timeout=10.0)
        assert len(screen) == 25
        assert "PANIC" not in vm.get_serial_log().upper()


@pytest.mark.qemu
def test_lamaos_v5_sysnet_loopback_and_self_hosted_toolchain() -> None:
    """Verify SYSNET INT 0x82 loopback ping and on-device TLCC -> LASM -> nested exec pipeline."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True, enable_ne2k=True) as vm:
        _wait_for_vga_text(vm, "LamaOS>", timeout=15.0)

        # 1. Exercise SYSNET (INT 0x82) ICMP loopback via /BIN/PING.BIN
        vm.send_keys("ping -c 1 127.0.0.1", delay_s=0.03, press_enter=True)
        _wait_for_vga_text(vm, "0% packet loss", timeout=12.0)

        # 2. Exercise self-hosted TLCC.BIN -> LASM.BIN -> DEMO.BIN nested process execution
        vm.send_keys("cd HOME", delay_s=0.03, press_enter=True)
        _wait_for_vga_text(vm, "HOME", timeout=10.0)
        vm.send_keys("tlcc DEMO.TNS --run", delay_s=0.03, press_enter=True)
        screen = _wait_for_vga_text(vm, "Hello from TLCC v5.0!", timeout=20.0)
        joined = "\n".join(screen)
        assert "42" in joined
        assert "PANIC" not in vm.get_serial_log().upper()

        # Verify clean return to interactive shell after 3-level nested exec (SHELL -> TLCC -> DEMO)
        vm.send_keys("pwd", delay_s=0.03, press_enter=True)
        screen2 = _wait_for_vga_text(vm, "HOME", timeout=10.0)
        assert "LamaOS>" in "\n".join(screen2)
        assert "PANIC" not in vm.get_serial_log().upper()

