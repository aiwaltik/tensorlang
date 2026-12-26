"""Comprehensive Headless QEMU Visual, VRAM, CP866 & All-45-Programs QA Test Suite.

Covers all 5 user-reported quality gates and exercises all 45 `/BIN/*.BIN` programs:
  1. `test_terminal_bright_white_and_cls_zero_indent`
  2. `test_ls_and_dir_clean_formatting`
  3. `test_russian_cp866_font_and_keyboard_input_text_and_gfx`
  4. `test_cli_and_tui_programs_clean_layout_and_exit`
  5. `test_gui_and_games_mode13h_render_and_clean_exit`

Strict safety invariant: EVERY `QemuHarness` instance uses `copy_image=True` so the
master `os-image.img` is never mutated during test runs.
"""

from __future__ import annotations

import re
import time
from typing import List, Optional, Sequence, Set, Tuple

import pytest

try:
    from tests.qemu.harness import DEFAULT_IMAGE_PATH, QemuHarness, find_qemu_binary
except ImportError:  # pragma: no cover - direct execution fallback
    from harness import DEFAULT_IMAGE_PATH, QemuHarness, find_qemu_binary  # type: ignore


pytestmark = pytest.mark.qemu

PRIVET_STR = "\u043f\u0440\u0438\u0432\u0435\u0442"  # "привет"
PRIVET_CP866 = b"\xaf\xe0\xa8\xa2\xa5\xe2"  # exact CP866 bytes for "привет"
assert PRIVET_CP866.decode("cp866") == PRIVET_STR


# ==============================================================================
# Core Diagnostic, Memory, VGA & Prompt Synchronization Helpers
# ==============================================================================


def _require_qemu_and_image() -> None:
    if find_qemu_binary() is None:
        pytest.skip("QEMU binary (qemu-system-i386 / qemu-system-x86_64) is not installed")
    if not DEFAULT_IMAGE_PATH.is_file():
        pytest.skip(f"LamaOS disk image not found at {DEFAULT_IMAGE_PATH}")


def _decode_vga_lines(raw_vga: bytes) -> List[str]:
    """Decode a 4000-byte 0xB8000 VGA text dump into 25 right-trimmed CP866 lines."""
    assert len(raw_vga) == 4000, f"Expected 4000 VGA text bytes, got {len(raw_vga)}"
    lines: List[str] = []
    for row in range(25):
        row_chars = bytearray(80)
        base = row * 160
        for col in range(80):
            ch = raw_vga[base + col * 2]
            row_chars[col] = 0x20 if ch == 0x00 else ch
        lines.append(row_chars.decode("cp866", errors="replace").rstrip(" "))
    return lines


def _read_vga_raw_and_lines(vm: QemuHarness) -> Tuple[bytes, List[str]]:
    """Read physical 0xB8000 once and return `(raw_4000_bytes, decoded_25_lines)`."""
    raw = vm.read_phys_mem(0xB8000, 4000)
    return raw, _decode_vga_lines(raw)


def _read_bda_video_and_cursor(vm: QemuHarness) -> Tuple[int, int, int, bytes, bool]:
    """Read BDA `0x041A..0x04F6` in one QMP dump -> `(mode, cur_col, cur_row, bda_4f0_7, kb_empty)`."""
    # Span 0x041A .. 0x04F7 is 0xDD (221) bytes -> 1 fast QMP pmemsave call!
    blk = vm.read_phys_mem(0x041A, 0xDD)
    kb_head = int.from_bytes(blk[0:2], "little")  # 0x041A
    kb_tail = int.from_bytes(blk[2:4], "little")  # 0x041C
    mode = blk[0x0449 - 0x041A]  # 0x0449
    cur_col = blk[0x0450 - 0x041A]  # 0x0450
    cur_row = blk[0x0451 - 0x041A]  # 0x0451
    bda_4f0 = blk[0x04F0 - 0x041A : 0x04F7 - 0x041A]  # 0x04F0..0x04F6 (7 bytes)
    return mode, cur_col, cur_row, bda_4f0, (kb_head == kb_tail)


def _diag_snapshot(
    vm: QemuHarness,
    context: str,
    raw_vga: Optional[bytes] = None,
) -> str:
    """Build a rich failure report showing context, BDA registers, VGA rows, and COM1 tail."""
    parts = [f"=== QA DIAGNOSTIC SNAPSHOT [{context}] ==="]
    try:
        mode, col, row, bda_4f0, kb_empty = _read_bda_video_and_cursor(vm)
        parts.append(
            f"BDA: video_mode=0x{mode:02X}, cursor=(col={col}, row={row}), "
            f"kb_empty={kb_empty}, 0x04F0..0x04F6={bda_4f0.hex(' ')}"
        )
    except Exception as exc:  # pragma: no cover - defensive diagnostic path
        parts.append(f"BDA read failed: {exc}")

    try:
        if raw_vga is None:
            raw_vga = vm.read_phys_mem(0xB8000, 4000)
        lines = _decode_vga_lines(raw_vga)
        parts.append("VGA 0xB8000 Text Rows [00..24]:")
        for idx, line in enumerate(lines):
            parts.append(f"  [{idx:02d}] {line!r}")
    except Exception as exc:  # pragma: no cover - defensive diagnostic path
        parts.append(f"VGA text read failed: {exc}")

    try:
        ser = vm.get_serial_log()
        tail = ser[-600:] if len(ser) > 600 else ser
        parts.append(f"COM1 Serial Tail ({len(ser)} chars total):\n{tail!r}")
    except Exception as exc:  # pragma: no cover - defensive diagnostic path
        parts.append(f"Serial log read failed: {exc}")

    return "\n".join(parts)


def _assert_no_panic(vm: QemuHarness, lines: Optional[Sequence[str]], context: str) -> None:
    ser = vm.get_serial_log()
    assert "PANIC" not in ser.upper(), (
        f"[{context}] Kernel PANIC detected on COM1 serial!\n{_diag_snapshot(vm, context)}"
    )
    if lines is not None:
        joined = "\n".join(lines)
        assert "PANIC" not in joined.upper(), (
            f"[{context}] Kernel PANIC detected on VGA screen!\n{_diag_snapshot(vm, context)}"
        )


def _assert_no_vga_mojibake(vm: QemuHarness, raw_vga: bytes, context: str) -> None:
    """Assert ZERO control-char mojibake bytes (`0x01..0x1F`) exist in `0xB8000` char cells."""
    bad_cells: List[str] = []
    for row in range(25):
        base = row * 160
        for col in range(80):
            ch = raw_vga[base + col * 2]
            if 0x01 <= ch <= 0x1F:
                attr = raw_vga[base + col * 2 + 1]
                bad_cells.append(f"(row={row}, col={col}, ch=0x{ch:02X}, attr=0x{attr:02X})")
                if len(bad_cells) >= 12:
                    break
        if len(bad_cells) >= 12:
            break

    assert not bad_cells, (
        f"[{context}] Control-character mojibake (0x01..0x1F) found in 0xB8000: "
        f"{', '.join(bad_cells)}\n{_diag_snapshot(vm, context, raw_vga)}"
    )


def _find_vga_byte_occurrences(
    raw_vga: bytes,
    needle: bytes,
) -> List[Tuple[int, int, List[int]]]:
    """Locate all `(row, col, attr_list)` occurrences of `needle` (CP866 bytes) in `0xB8000`."""
    matches: List[Tuple[int, int, List[int]]] = []
    nlen = len(needle)
    if nlen == 0 or nlen > 80:
        return matches

    for row in range(25):
        base = row * 160
        row_chars = bytes(
            (0x20 if raw_vga[base + c * 2] == 0x00 else raw_vga[base + c * 2])
            for c in range(80)
        )
        start = 0
        while True:
            pos = row_chars.find(needle, start)
            if pos == -1:
                break
            attrs = [raw_vga[base + (pos + k) * 2 + 1] for k in range(nlen)]
            matches.append((row, pos, attrs))
            start = pos + 1
    return matches


def _wait_for_idle_shell_prompt(
    vm: QemuHarness,
    context: str,
    timeout: float = 14.0,
    collect_scroll: bool = False,
) -> Tuple[bytes, List[str], int, int, List[str]]:
    """Wait until VGA is in Mode `0x03` and the active BDA cursor row ends with `LamaOS>`.

    Because typing a command appends characters after `LamaOS> ` (and running a command moves
    the cursor to output rows), checking `lines[cur_row].endswith("LamaOS>")` while in Mode
    `0x03` deterministically detects when `SHELL.BIN` is back in `readline_interactive()`.
    """
    deadline = time.monotonic() + timeout
    seen_scroll_lines: List[str] = []
    seen_set: Set[str] = set()
    last_raw = b""
    last_lines: List[str] = []

    while time.monotonic() < deadline:
        mode, cur_col, cur_row, _, kb_empty = _read_bda_video_and_cursor(vm)
        if mode == 0x03:
            last_raw, last_lines = _read_vga_raw_and_lines(vm)
            _assert_no_panic(vm, last_lines, context)
            if collect_scroll:
                for ln in last_lines:
                    s = ln.strip()
                    if s and s not in seen_set:
                        seen_set.add(s)
                        seen_scroll_lines.append(ln)

            if kb_empty and 0 <= cur_row < 25:
                active_line = last_lines[cur_row]
                if "LamaOS>" in active_line and active_line.endswith("LamaOS>"):
                    # Verify cursor is positioned right after "LamaOS>" (with optional space)
                    if cur_col >= len(active_line):
                        return last_raw, last_lines, cur_col, cur_row, seen_scroll_lines

        time.sleep(0.03 if collect_scroll else 0.10)

    raise AssertionError(
        f"[{context}] Timed out after {timeout:.1f}s waiting for idle 'LamaOS>' prompt.\n"
        f"{_diag_snapshot(vm, context, last_raw if len(last_raw) == 4000 else None)}"
    )


def _boot_to_shell(vm: QemuHarness, timeout: float = 16.0) -> Tuple[bytes, List[str]]:
    """Wait for kernel FAT12 boot on COM1 and idle `LamaOS>` prompt on VGA Mode `0x03`."""
    serial_log = vm.wait_for_serial("[FS] FAT12", timeout=timeout)
    assert "PANIC" not in serial_log.upper(), f"Boot PANIC on serial:\n{serial_log}"
    raw, lines, _, _, _ = _wait_for_idle_shell_prompt(vm, "boot_to_shell", timeout=timeout)
    return raw, lines


def _send_keys_flow_controlled(
    vm: QemuHarness,
    text: str,
    *,
    delay_s: float = 0.025,
    press_enter: bool = False,
) -> None:
    """Type `text` without ever overflowing the 15-key BIOS ring buffer (`0x041A..0x041D`)."""
    chunk_sz = 10
    for off in range(0, len(text), chunk_sz):
        chunk = text[off : off + chunk_sz]
        vm.send_keys(chunk, delay_s=delay_s, press_enter=False)
        if off + chunk_sz < len(text):
            drain_deadline = time.monotonic() + 2.0
            while time.monotonic() < drain_deadline:
                if _read_bda_video_and_cursor(vm)[4]:
                    break
                time.sleep(0.02)
    if press_enter:
        drain_deadline = time.monotonic() + 2.0
        while time.monotonic() < drain_deadline:
            if _read_bda_video_and_cursor(vm)[4]:
                break
            time.sleep(0.02)
        vm.send_special_key("ret")


def _run_shell_cmd(
    vm: QemuHarness,
    cmd: str,
    *,
    timeout: float = 14.0,
    delay_s: float = 0.025,
    collect_scroll: bool = False,
) -> Tuple[bytes, List[str], int, int, List[str]]:
    """Type `cmd` + Enter in `SHELL.BIN` and wait for clean return to a fresh `LamaOS>` prompt."""
    _send_keys_flow_controlled(vm, cmd, delay_s=delay_s, press_enter=True)
    time.sleep(0.04 if collect_scroll else 0.10)
    return _wait_for_idle_shell_prompt(
        vm,
        context=f"cmd:{cmd}",
        timeout=timeout,
        collect_scroll=collect_scroll,
    )


def _wait_bda_byte(
    vm: QemuHarness,
    phys_addr: int,
    expected: int,
    context: str,
    timeout: float = 4.0,
) -> None:
    """Poll a single physical byte (e.g. `0x0449` mode or `0x04F4` layout) until `expected`."""
    deadline = time.monotonic() + timeout
    last_val = -1
    while time.monotonic() < deadline:
        last_val = vm.read_phys_mem(phys_addr, 1)[0]
        if last_val == expected:
            return
        time.sleep(0.06)
    raise AssertionError(
        f"[{context}] Expected phys [0x{phys_addr:04X}] == 0x{expected:02X}, "
        f"got 0x{last_val:02X}.\n{_diag_snapshot(vm, context)}"
    )


def _count_ppm_rgb_stats(rgb: bytes) -> Tuple[int, int]:
    """Return `(non_black_pixels, distinct_rgb_colors)` for a raw 24-bit RGB buffer."""
    non_black = 0
    colors: Set[Tuple[int, int, int]] = set()
    # Step every pixel (64,000 pixels in 320x200 takes ~6ms in Python)
    n = len(rgb)
    for i in range(0, n - 2, 3):
        r = rgb[i]
        g = rgb[i + 1]
        b = rgb[i + 2]
        if r or g or b:
            non_black += 1
        if len(colors) < 64:
            colors.add((r, g, b))
    return non_black, len(colors)


def _exercise_mode13h_app(
    vm: QemuHarness,
    cmd: str,
    exit_special_key: str = "esc",
    render_timeout: float = 9.0,
    exit_timeout: float = 8.0,
) -> None:
    """Launch a Mode `0x13` GUI/Game app, verify real pixel rendering, and exit cleanly."""
    _send_keys_flow_controlled(vm, cmd, delay_s=0.025, press_enter=True)

    # 1. Poll until BDA [0x0449] == 0x13 AND 0xA0000 framebuffer has > 500 non-black pixels
    #    and >= 3 distinct palette indices (handles double-buffered apps like mandel/paint).
    deadline = time.monotonic() + render_timeout
    vram_non_black = 0
    vram_distinct = 0
    last_mode = -1
    rendered_ok = False

    while time.monotonic() < deadline:
        _assert_no_panic(vm, None, f"{cmd}:launch")
        last_mode = vm.read_phys_mem(0x0449, 1)[0]
        if last_mode == 0x13:
            vram = vm.read_phys_mem(0xA0000, 64000)
            vram_non_black = 64000 - vram.count(0)
            vram_distinct = len(set(vram))
            if vram_non_black > 500 and vram_distinct >= 3:
                rendered_ok = True
                break
        time.sleep(0.15)

    assert last_mode == 0x13, (
        f"[{cmd}] Did not enter VGA Mode 0x13 (BDA [0x0449] == 0x{last_mode:02X}).\n"
        f"{_diag_snapshot(vm, f'{cmd}:mode13_check')}"
    )
    assert rendered_ok, (
        f"[{cmd}] Mode 0x13 framebuffer 0xA0000 appeared blank/insufficient "
        f"(non_black={vram_non_black}, distinct_indices={vram_distinct}; expected >500 and >=3).\n"
        f"{_diag_snapshot(vm, f'{cmd}:vram_check')}"
    )

    # 2. Verify actual monitor output via screendump_ppm() (proves DAC palette isn't all black)
    width, height, rgb = vm.screendump_ppm()
    assert width >= 320 and height >= 200, (
        f"[{cmd}] Unexpected screendump dimensions {width}x{height}"
    )
    ppm_non_black, ppm_distinct = _count_ppm_rgb_stats(rgb)
    assert ppm_non_black > 500 and ppm_distinct >= 3, (
        f"[{cmd}] screendump_ppm() lacked visible UI rendering "
        f"(non_black={ppm_non_black}, distinct_rgb={ppm_distinct}; expected >500 and >=3).\n"
        f"{_diag_snapshot(vm, f'{cmd}:ppm_check')}"
    )

    # 3. Send exact exit key and wait for Mode 0x03 + idle LamaOS> prompt
    vm.send_special_key(exit_special_key)
    time.sleep(0.12)

    exit_deadline = time.monotonic() + exit_timeout
    resent_key = False
    while time.monotonic() < exit_deadline:
        mode = vm.read_phys_mem(0x0449, 1)[0]
        if mode == 0x03:
            break
        # If still in Mode 0x13 halfway through timeout, re-send exit key once safely
        if not resent_key and (exit_deadline - time.monotonic()) < (exit_timeout * 0.5):
            vm.send_special_key(exit_special_key)
            resent_key = True
        time.sleep(0.10)

    raw_after, _, _, _, _ = _wait_for_idle_shell_prompt(
        vm,
        context=f"{cmd}:exit_to_shell",
        timeout=exit_timeout,
    )
    bda_after = vm.read_phys_mem(0x04F0, 7)
    assert bda_after[0] == 0x0F, (
        f"[{cmd}] BDA [0x04F0] default text color was NOT restored to 0x0F after exit "
        f"(got 0x{bda_after[0]:02X}, 0x04F0..0x04F6={bda_after.hex(' ')}).\n"
        f"{_diag_snapshot(vm, f'{cmd}:bda_color_restore', raw_after)}"
    )
    _assert_no_vga_mojibake(vm, raw_after, f"{cmd}:post_exit_vga")


# ==============================================================================
# 1. Terminal Bright White Default (0x0F) & Zero-Indent `cls`
# ==============================================================================


@pytest.mark.qemu
def test_terminal_bright_white_and_cls_zero_indent() -> None:
    """Verify BDA `0x04F0 == 0x0F`, `echo` attribute `0x0F`, and `cls` cursor on row 0."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        raw_boot, _ = _boot_to_shell(vm)
        _assert_no_vga_mojibake(vm, raw_boot, "boot_shell")

        # 1. BDA 0x04F0..0x04F6: default text color must be 0x0F (bright white), NEVER 0x07 gray!
        bda_init = vm.read_phys_mem(0x04F0, 7)
        assert bda_init[0] == 0x0F, (
            f"Expected BDA [0x04F0] == 0x0F (bright white default), got 0x{bda_init[0]:02X} "
            f"(0x04F0..0x04F6={bda_init.hex(' ')}).\n{_diag_snapshot(vm, 'bda_default_white', raw_boot)}"
        )

        # 2. `echo HelloWhite` -> inspect 0xB8000 attribute bytes of "HelloWhite"
        raw_echo, lines_echo, _, _, _ = _run_shell_cmd(vm, "echo HelloWhite")
        _assert_no_vga_mojibake(vm, raw_echo, "echo_HelloWhite")

        matches = _find_vga_byte_occurrences(raw_echo, b"HelloWhite")
        assert matches, (
            f"'HelloWhite' not found in 0xB8000 after 'echo HelloWhite'!\n"
            f"{_diag_snapshot(vm, 'echo_HelloWhite_missing', raw_echo)}"
        )
        # Prefer standalone output line (`col == 0`), and verify all occurrences have 0x0F!
        output_matches = [m for m in matches if m[1] == 0]
        assert output_matches, (
            f"Expected 'HelloWhite' printed at col 0 on its output row, found at {matches}.\n"
            f"{_diag_snapshot(vm, 'echo_HelloWhite_col', raw_echo)}"
        )
        for m_row, m_col, attrs in matches:
            assert all(a == 0x0F for a in attrs), (
                f"'HelloWhite' at (row={m_row}, col={m_col}) has non-bright-white attributes "
                f"{[hex(a) for a in attrs]} (expected all 0x0F, never 0x07 or 0x00)!\n"
                f"{_diag_snapshot(vm, 'echo_HelloWhite_attrs', raw_echo)}"
            )

        # 3. Fill screen rows via `help`, then run `cls` and verify zero vertical indent (row == 0)
        _, lines_help, _, row_after_help, _ = _run_shell_cmd(vm, "help")
        assert row_after_help >= 10, (
            f"Expected `help` to advance cursor row >= 10 before `cls`, got row={row_after_help}.\n"
            f"Screen:\n" + "\n".join(lines_help)
        )

        raw_cls, lines_cls, _, _, _ = _run_shell_cmd(vm, "cls")
        _assert_no_vga_mojibake(vm, raw_cls, "after_cls")

        bda_cursor = vm.read_phys_mem(0x0450, 2)
        cls_col, cls_row = bda_cursor[0], bda_cursor[1]
        assert cls_row == 0, (
            f"Expected BDA cursor on VERY FIRST top row 0 after `cls` (zero vertical indent), "
            f"got (col={cls_col}, row={cls_row})!\n{_diag_snapshot(vm, 'cls_row_zero', raw_cls)}"
        )
        assert "LamaOS>" in lines_cls[0], (
            f"Expected 'LamaOS>' prompt on rows[0] after `cls`, got rows[0]={lines_cls[0]!r}!\n"
            f"{_diag_snapshot(vm, 'cls_prompt_row0', raw_cls)}"
        )
        non_blank_below = [(r, lines_cls[r]) for r in range(1, 25) if lines_cls[r] != ""]
        assert not non_blank_below, (
            f"Expected rows[1..24] completely blank after `cls`, found non-blank: {non_blank_below}\n"
            f"{_diag_snapshot(vm, 'cls_rows_1_24_blank', raw_cls)}"
        )

        # Verify empty space attribute bytes in 0xB8000 (rows 1..24 and trailing spaces on row 0) == 0x0F
        bad_empty_attrs: List[str] = []
        for col in range(cls_col, 80):
            attr = raw_cls[col * 2 + 1]
            if attr != 0x0F:
                bad_empty_attrs.append(f"(row=0, col={col}, attr=0x{attr:02X})")
        for row in range(1, 25):
            base = row * 160
            for col in range(80):
                ch = raw_cls[base + col * 2]
                attr = raw_cls[base + col * 2 + 1]
                if ch not in (0x00, 0x20) or attr != 0x0F:
                    bad_empty_attrs.append(
                        f"(row={row}, col={col}, ch=0x{ch:02X}, attr=0x{attr:02X})"
                    )
                if len(bad_empty_attrs) >= 10:
                    break
            if len(bad_empty_attrs) >= 10:
                break

        assert not bad_empty_attrs, (
            f"Empty cells in 0xB8000 after `cls` must have blank char and attr 0x0F, "
            f"found mismatches: {', '.join(bad_empty_attrs)}\n"
            f"{_diag_snapshot(vm, 'cls_empty_cell_attrs', raw_cls)}"
        )


# ==============================================================================
# 2. `ls` and `dir` Clean Formatting, Numeric Sizes & Attribute Colors
# ==============================================================================


@pytest.mark.qemu
def test_ls_and_dir_clean_formatting() -> None:
    """Verify `ls`, `dir`, and `ls /BIN` have clean formatting, 0x0A .BIN color, and zero mojibake."""
    _require_qemu_and_image()

    int_color_bug_re = re.compile(r"(?:^|\s)(?:10|11|12|13|14|15)[A-Z][A-Z0-9_]*\.[A-Z0-9]+")
    kernel_row_re = re.compile(r"^\s+\d+\s+KERNEL\.BIN$")
    bin_file_row_re = re.compile(r"^\s+\d+\s+([A-Z0-9_]+\.BIN)$")

    with QemuHarness(copy_image=True) as vm:
        _boot_to_shell(vm)
        _run_shell_cmd(vm, "cls")

        # 1. Root `ls`
        raw_ls, lines_ls, _, _, _ = _run_shell_cmd(vm, "ls")
        _assert_no_vga_mojibake(vm, raw_ls, "ls_root")
        joined_ls = "\n".join(lines_ls)

        for expected_dir in ("BIN/", "SYS/", "ETC/", "DOC/", "SRC/", "HOME/"):
            assert expected_dir in joined_ls and "<DIR>" in joined_ls, (
                f"Expected '<DIR>' entry '{expected_dir}' in `ls` output!\n"
                f"{_diag_snapshot(vm, f'ls_missing_{expected_dir}', raw_ls)}"
            )

        assert "10KERNEL.BIN" not in joined_ls and "15SETTINGS.CFG" not in joined_ls, (
            f"Integer-color f-string bug detected in `ls` output!\n"
            f"{_diag_snapshot(vm, 'ls_int_color_bug', raw_ls)}"
        )
        assert not int_color_bug_re.search(joined_ls), (
            f"Integer-color prefix bug matched in `ls` output!\n"
            f"{_diag_snapshot(vm, 'ls_int_prefix_regex', raw_ls)}"
        )

        kernel_lines = [ln for ln in lines_ls if "KERNEL.BIN" in ln]
        assert kernel_lines and any(kernel_row_re.match(ln) for ln in kernel_lines), (
            f"Expected 'KERNEL.BIN' preceded by spaces and numeric byte size "
            f"(r'^\\s+\\d+\\s+KERNEL\\.BIN$'), got {kernel_lines!r}!\n"
            f"{_diag_snapshot(vm, 'ls_kernel_format', raw_ls)}"
        )

        k_matches = _find_vga_byte_occurrences(raw_ls, b"KERNEL.BIN")
        assert k_matches, f"'KERNEL.BIN' bytes missing from 0xB8000!\n{_diag_snapshot(vm, 'ls_k_vga', raw_ls)}"
        _, _, k_attrs = k_matches[-1]
        assert all(a == 0x0A for a in k_attrs), (
            f"Expected KERNEL.BIN attribute bytes in 0xB8000 to be 0x0A (light green), "
            f"got {[hex(a) for a in k_attrs]}!\n{_diag_snapshot(vm, 'ls_kernel_attr_0x0A', raw_ls)}"
        )

        # 2. Repeated `dir` calls -> verify identical clean formatting & zero growing garbage strings
        _run_shell_cmd(vm, "cls")
        raw_dir1, lines_dir1, _, _, _ = _run_shell_cmd(vm, "dir")
        _assert_no_vga_mojibake(vm, raw_dir1, "dir_call_1")
        k_line_dir1 = next((ln for ln in lines_dir1 if kernel_row_re.match(ln)), None)
        assert k_line_dir1 is not None, (
            f"`dir` (call 1) did not format KERNEL.BIN cleanly!\n"
            f"{_diag_snapshot(vm, 'dir_call_1_kernel', raw_dir1)}"
        )

        _run_shell_cmd(vm, "cls")
        raw_dir2, lines_dir2, _, _, _ = _run_shell_cmd(vm, "dir")
        _assert_no_vga_mojibake(vm, raw_dir2, "dir_call_2")
        k_line_dir2 = next((ln for ln in lines_dir2 if kernel_row_re.match(ln)), None)
        assert k_line_dir2 == k_line_dir1, (
            f"Growing/mutating string bug across repeated `dir` calls: "
            f"call1={k_line_dir1!r} vs call2={k_line_dir2!r}!\n"
            f"{_diag_snapshot(vm, 'dir_growing_garbage_check', raw_dir2)}"
        )

        # 3. `ls /BIN` -> verify clean numeric sizes, zero mojibake, and SHELL.BIN / GUI.BIN / IDE.BIN
        raw_bin, lines_bin, _, _, scrolled_bin = _run_shell_cmd(
            vm,
            "ls /BIN",
            timeout=18.0,
            collect_scroll=True,
        )
        _assert_no_vga_mojibake(vm, raw_bin, "ls_BIN")
        joined_bin_final = "\n".join(lines_bin)
        joined_bin_all = "\n".join(scrolled_bin + lines_bin)

        assert not int_color_bug_re.search(joined_bin_all), (
            f"Integer-color prefix bug found in `ls /BIN`!\n"
            f"{_diag_snapshot(vm, 'ls_BIN_int_color_bug', raw_bin)}"
        )

        # Check single-column numeric rows OR multi-column clean layout on the final screen
        visible_bin_rows = [ln for ln in lines_bin if ".BIN" in ln and "LamaOS>" not in ln]
        assert len(visible_bin_rows) >= 5, (
            f"Expected multiple .BIN entries in `ls /BIN`, got {visible_bin_rows!r}!\n"
            f"{_diag_snapshot(vm, 'ls_BIN_rows', raw_bin)}"
        )
        # If single-column format (1 .BIN per line), every file line must have clean numeric size
        for ln in visible_bin_rows:
            if ln.count(".BIN") == 1 and "Directory of" not in ln:
                assert bin_file_row_re.match(ln), (
                    f"Malformed single-column `ls /BIN` row {ln!r} "
                    f"(expected spaces + numeric size + <NAME>.BIN)!\n"
                    f"{_diag_snapshot(vm, 'ls_BIN_row_regex', raw_bin)}"
                )

        assert "SHELL.BIN" in joined_bin_final, (
            f"Expected 'SHELL.BIN' visible in `ls /BIN` output!\n"
            f"{_diag_snapshot(vm, 'ls_BIN_shell', raw_bin)}"
        )
        sh_matches = _find_vga_byte_occurrences(raw_bin, b"SHELL.BIN")
        assert sh_matches and all(a == 0x0A for a in sh_matches[-1][2]), (
            f"Expected 'SHELL.BIN' rendered with light-green attribute 0x0A in `ls /BIN`!\n"
            f"{_diag_snapshot(vm, 'ls_BIN_shell_attr', raw_bin)}"
        )

        # Verify GUI.BIN and IDE.BIN (either captured on screen/scroll or via direct `ls /BIN/<APP>`)
        for target_bin in ("GUI.BIN", "IDE.BIN"):
            if target_bin not in joined_bin_all:
                raw_single, lines_single, _, _, _ = _run_shell_cmd(vm, f"ls /BIN/{target_bin}")
                _assert_no_vga_mojibake(vm, raw_single, f"ls_/BIN/{target_bin}")
                joined_single = "\n".join(lines_single)
                assert re.search(rf"\b\d+\s+B?\s*/?BIN/{re.escape(target_bin)}\b", joined_single) or re.search(
                    rf"^\s+\d+\s+{re.escape(target_bin)}$", joined_single, re.MULTILINE
                ), (
                    f"Expected clean numeric size listing for /BIN/{target_bin}, got:\n{joined_single}\n"
                    f"{_diag_snapshot(vm, f'ls_single_{target_bin}', raw_single)}"
                )


# ==============================================================================
# 3. Russian CP866 Font, F12 Keyboard Layout (Text 0x03 + Graphics 0x13) & `cat`
# ==============================================================================


@pytest.mark.qemu
def test_russian_cp866_font_and_keyboard_input_text_and_gfx() -> None:
    """Verify F12 RU layout (`ghbdtn` -> `привет`), CP866 VRAM & white PPM glyphs, `cat`, and Mode 13h."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True) as vm:
        _boot_to_shell(vm)
        _run_shell_cmd(vm, "cls")

        # Baseline screendump & verify initial EN layout (BDA [0x04F4] == 0)
        w0, h0, _ = vm.screendump_ppm()
        assert w0 >= 640 and h0 >= 400
        assert vm.read_phys_mem(0x04F4, 1)[0] == 0, "Expected BDA [0x04F4] == 0 (EN) at boot"

        # 1. Text Mode (0x03): type "echo " in EN -> F12 (RU) -> "ghbdtn" ("привет") -> F12 (EN) -> Enter
        vm.send_keys("echo ", delay_s=0.03, press_enter=False)
        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 1, "toggle_f12_to_RU_echo")

        vm.send_keys("ghbdtn", delay_s=0.035, press_enter=False)
        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 0, "toggle_f12_back_to_EN_echo")

        vm.send_special_key("ret")
        time.sleep(0.10)
        raw_ru, lines_ru, _, _, _ = _wait_for_idle_shell_prompt(vm, "echo_privet_text")
        _assert_no_vga_mojibake(vm, raw_ru, "echo_privet_text")

        joined_ru = "\n".join(lines_ru)
        assert PRIVET_STR in joined_ru, (
            f"Expected Russian CP866 '{PRIVET_STR}' in read_vga_text_screen()!\n"
            f"{_diag_snapshot(vm, 'privet_missing_text', raw_ru)}"
        )

        privet_matches = _find_vga_byte_occurrences(raw_ru, PRIVET_CP866)
        out_matches = [m for m in privet_matches if m[1] == 0]
        assert out_matches, (
            f"Expected exact CP866 bytes {PRIVET_CP866!r} ('{PRIVET_STR}') at col 0 on echo output row, "
            f"found matches={privet_matches}!\n{_diag_snapshot(vm, 'privet_cp866_bytes', raw_ru)}"
        )
        out_row, out_col, out_attrs = out_matches[-1]
        assert all(a == 0x0F for a in out_attrs), (
            f"Expected '{PRIVET_STR}' attribute bytes to be 0x0F (bright white), "
            f"got {[hex(a) for a in out_attrs]}!\n{_diag_snapshot(vm, 'privet_attrs', raw_ru)}"
        )

        # Verify screendump_ppm() renders non-empty bright white (255, 255, 255) pixels in EACH of the 6 cells!
        pw, ph, prgb = vm.screendump_ppm()
        cell_w = pw // 80
        cell_h = ph // 25
        assert cell_w >= 8 and cell_h >= 8, f"Unexpected text mode PPM dimensions {pw}x{ph}"

        per_cell_white_counts: List[int] = []
        for k in range(len(PRIVET_CP866)):
            x0 = (out_col + k) * cell_w
            y0 = out_row * cell_h
            white_px = 0
            for py in range(y0, y0 + cell_h):
                row_base = py * pw * 3
                for px in range(x0, x0 + cell_w):
                    off = row_base + px * 3
                    if prgb[off] == 255 and prgb[off + 1] == 255 and prgb[off + 2] == 255:
                        white_px += 1
            per_cell_white_counts.append(white_px)

        assert all(cnt > 0 for cnt in per_cell_white_counts), (
            f"Expected non-empty bright white (255, 255, 255) glyph pixels in all 6 cells of "
            f"'{PRIVET_STR}' at row={out_row}, col={out_col}..{out_col + 5}, "
            f"got pixel counts per glyph={per_cell_white_counts}!\n"
            f"{_diag_snapshot(vm, 'privet_ppm_white_glyphs', raw_ru)}"
        )

        # 2. Redirect Russian CP866 word to `/HOME/RU.TXT` and verify `cat /HOME/RU.TXT` preserves CP866!
        vm.send_keys("echo ", delay_s=0.03, press_enter=False)
        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 1, "toggle_f12_to_RU_redirect")
        vm.send_keys("ghbdtn", delay_s=0.035, press_enter=False)
        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 0, "toggle_f12_back_to_EN_redirect")
        _send_keys_flow_controlled(vm, " > /HOME/RU.TXT", delay_s=0.03, press_enter=True)
        time.sleep(0.10)
        _wait_for_idle_shell_prompt(vm, "redirect_privet_to_file")

        _run_shell_cmd(vm, "cls")
        raw_cat, lines_cat, _, _, _ = _run_shell_cmd(vm, "cat /HOME/RU.TXT")
        _assert_no_vga_mojibake(vm, raw_cat, "cat_RU_TXT")
        joined_cat = "\n".join(lines_cat)

        assert "......" not in joined_cat, (
            f"`cat /HOME/RU.TXT` corrupted Russian CP866 bytes into '......'!\n"
            f"{_diag_snapshot(vm, 'cat_dots_corruption', raw_cat)}"
        )
        assert PRIVET_STR in joined_cat and _find_vga_byte_occurrences(raw_cat, PRIVET_CP866), (
            f"Expected `cat /HOME/RU.TXT` to display '{PRIVET_STR}' ({PRIVET_CP866!r})!\n"
            f"{_diag_snapshot(vm, 'cat_privet_missing', raw_cat)}"
        )

        # 3. Graphics Mode (0x13): launch `editor /HOME/RU2.TXT`, toggle F12 RU, type `ghbdtn`,
        #    verify CP866 glyph ink in all 6 8x8 cells (x=36..83, y=31..38), save (F2) & ESC!
        _send_keys_flow_controlled(vm, "editor /HOME/RU2.TXT", delay_s=0.025, press_enter=True)
        deadline = time.monotonic() + 9.0
        while time.monotonic() < deadline:
            if vm.read_phys_mem(0x0449, 1)[0] == 0x13:
                vram0 = vm.read_phys_mem(0xA0000, 64000)
                if (64000 - vram0.count(0)) > 500:
                    break
            time.sleep(0.15)
        assert vm.read_phys_mem(0x0449, 1)[0] == 0x13, (
            f"`editor /HOME/RU2.TXT` failed to enter Mode 0x13!\n"
            f"{_diag_snapshot(vm, 'editor_gfx_ru_enter')}"
        )

        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 1, "editor_mode13_f12_to_RU")
        vm.send_keys("ghbdtn", delay_s=0.04, press_enter=False)
        vm.send_special_key("f12")
        _wait_bda_byte(vm, 0x04F4, 0, "editor_mode13_f12_to_EN")
        time.sleep(0.35)

        vram_gfx_ru = vm.read_phys_mem(0xA0000, 64000)
        gfx_cell_black_ink: List[int] = []
        for k in range(len(PRIVET_CP866)):
            gx0 = 36 + k * 8
            gy0 = 31
            blk_px = 0
            for gy in range(gy0, gy0 + 8):
                rbase = gy * 320
                for gx in range(gx0, gx0 + 8):
                    if vram_gfx_ru[rbase + gx] == 0:
                        blk_px += 1
            gfx_cell_black_ink.append(blk_px)

        assert all(px > 0 for px in gfx_cell_black_ink), (
            f"Expected Russian CP866 typing ('{PRIVET_STR}') in Mode 0x13 `editor` to render "
            f"black glyph pixels in all 6 8x8 cells at (x=36..83, y=31..38), "
            f"got per-cell black pixel counts={gfx_cell_black_ink}!\n"
            f"{_diag_snapshot(vm, 'editor_mode13_ru_glyphs')}"
        )

        # Save `/HOME/RU2.TXT` via F2 (`is_dirty` -> 0), exit cleanly via ESC, and verify via `cat`
        vm.send_special_key("f2")
        time.sleep(0.30)
        vm.send_special_key("esc")
        time.sleep(0.15)
        _wait_for_idle_shell_prompt(vm, "editor_mode13_ru_exit")
        assert vm.read_phys_mem(0x04F0, 1)[0] == 0x0F

        _run_shell_cmd(vm, "cls")
        raw_cat2, lines_cat2, _, _, _ = _run_shell_cmd(vm, "cat /HOME/RU2.TXT")
        _assert_no_vga_mojibake(vm, raw_cat2, "cat_RU2_TXT")
        assert PRIVET_STR in "\n".join(lines_cat2) and _find_vga_byte_occurrences(raw_cat2, PRIVET_CP866), (
            f"Expected `/HOME/RU2.TXT` saved from Mode 0x13 `editor` to contain '{PRIVET_STR}'!\n"
            f"{_diag_snapshot(vm, 'cat_RU2_TXT_privet', raw_cat2)}"
        )


# ==============================================================================
# 4. CLI & TUI / Developer Programs Clean Layout & Clean Exit
# ==============================================================================


@pytest.mark.qemu
def test_cli_and_tui_programs_clean_layout_and_exit() -> None:
    """Run all CLI tools and TUI/dev apps (`top`, `editor`, `ide`, `debug`) in one QEMU session."""
    _require_qemu_and_image()

    with QemuHarness(copy_image=True, enable_ne2k=True) as vm:
        _boot_to_shell(vm)

        # --- Part A: Non-interactive CLI commands & external CLI binaries ---
        cli_specs: List[Tuple[str, Optional[str]]] = [
            ("whoami", None),
            ("ver", "LamaOS"),
            ("mem", "MCB"),
            ("ps", "SHELL"),
            ("tree /ETC", "ETC"),
            ("stat KERNEL.BIN", "KERNEL.BIN"),
            ("colorama", "16-Color"),
            ("hello", None),
            ("fetch", "LamaOS"),
            ("filediff /ETC/SYS.CFG /ETC/SYS.CFG", None),
            ("ping -c 1 127.0.0.1", "127.0.0.1"),
            ("tlcc", None),
            ("lasm", None),
            ("sysbench", "LamaMark"),
        ]

        for cmd, expected_substr in cli_specs:
            _run_shell_cmd(vm, "cls")
            raw_out, lines_out, _, _, _ = _run_shell_cmd(vm, cmd, timeout=18.0)
            _assert_no_vga_mojibake(vm, raw_out, f"cli:{cmd}")
            joined = "\n".join(lines_out)

            assert "unknown command" not in joined.lower(), (
                f"[{cmd}] Shell reported unknown command!\n{_diag_snapshot(vm, f'cli:{cmd}', raw_out)}"
            )
            if expected_substr is not None:
                assert expected_substr in joined, (
                    f"[{cmd}] Expected substring {expected_substr!r} in VGA output!\n"
                    f"{_diag_snapshot(vm, f'cli:{cmd}', raw_out)}"
                )

            if cmd == "ps":
                assert "10RUN" not in joined and "14SUSP" not in joined, (
                    f"[ps] Integer-color f-string bug ('10RUN' / '14SUSP') present in `ps` output!\n"
                    f"{_diag_snapshot(vm, 'cli:ps_bug', raw_out)}"
                )
            elif cmd == "colorama":
                for bad_esc in ("\\x", "\\033", "\x1b[", "10\u2591", "14\u2591", "15\u2591"):
                    assert bad_esc not in joined, (
                        f"[colorama] Literal escape / integer-color bug {bad_esc!r} found in output!\n"
                        f"{_diag_snapshot(vm, 'cli:colorama_escape_bug', raw_out)}"
                    )
                fg_colors = {(raw_out[i + 1] & 0x0F) for i in range(0, 4000, 2) if raw_out[i] not in (0x00, 0x20)}
                assert len(fg_colors) >= 6, (
                    f"[colorama] Expected >= 6 distinct foreground colors in 0xB8000, got {sorted(fg_colors)}!\n"
                    f"{_diag_snapshot(vm, 'cli:colorama_colors', raw_out)}"
                )

            bda_col = vm.read_phys_mem(0x04F0, 1)[0]
            assert bda_col == 0x0F, (
                f"[{cmd}] BDA [0x04F0] changed from 0x0F to 0x{bda_col:02X}!\n"
                f"{_diag_snapshot(vm, f'cli:{cmd}:bda', raw_out)}"
            )

        # --- Part B: `hexview /ETC/SYS.CFG` (interactive pager or direct CLI output) ---
        _run_shell_cmd(vm, "cls")
        _send_keys_flow_controlled(vm, "hexview /ETC/SYS.CFG", delay_s=0.025, press_enter=True)
        hv_deadline = time.monotonic() + 8.0
        hv_raw = b""
        hv_lines: List[str] = []
        hv_still_in_pager = False
        while time.monotonic() < hv_deadline:
            mode, cur_col, cur_row, _, _ = _read_bda_video_and_cursor(vm)
            if mode == 0x03:
                hv_raw, hv_lines = _read_vga_raw_and_lines(vm)
                _assert_no_panic(vm, hv_lines, "hexview")
                hv_joined = "\n".join(hv_lines)
                if "HEXVIEW" in hv_joined or "0000" in hv_joined:
                    hv_still_in_pager = not (
                        0 <= cur_row < 25
                        and hv_lines[cur_row].endswith("LamaOS>")
                        and cur_col >= len(hv_lines[cur_row])
                    )
                    break
            time.sleep(0.10)

        assert hv_lines and ("HEXVIEW" in "\n".join(hv_lines) or "SYS.CFG" in "\n".join(hv_lines)), (
            f"[hexview /ETC/SYS.CFG] Failed to render hex viewer output!\n"
            f"{_diag_snapshot(vm, 'hexview_render', hv_raw if len(hv_raw) == 4000 else None)}"
        )
        _assert_no_vga_mojibake(vm, hv_raw, "hexview_screen")
        if hv_still_in_pager:
            vm.send_keys("q", delay_s=0.03, press_enter=False)
            time.sleep(0.10)
            _wait_for_idle_shell_prompt(vm, "hexview_exit")
        assert vm.read_phys_mem(0x04F0, 1)[0] == 0x0F

        # --- Part C: Interactive TUI & Developer Studio Apps (`top`, `editor`, `ide`, `debug`) ---
        # Note: `top` renders in Mode 0x03 text TUI; `editor`, `ide`, and `debug` render in Mode 0x13
        # (or Mode 0x03 if configured as text TUI). All four exit cleanly on `esc`!
        interactive_apps: List[Tuple[str, str]] = [
            ("top", "esc"),
            ("editor /ETC/ENV.CFG", "esc"),
            ("ide", "esc"),
            ("debug", "esc"),
        ]

        for app_cmd, exit_key in interactive_apps:
            _send_keys_flow_controlled(vm, app_cmd, delay_s=0.025, press_enter=True)
            time.sleep(0.85)

            app_deadline = time.monotonic() + 7.0
            rendered = False
            mode_seen = -1
            while time.monotonic() < app_deadline:
                _assert_no_panic(vm, None, f"tui:{app_cmd}")
                mode_seen = vm.read_phys_mem(0x0449, 1)[0]
                if mode_seen == 0x03:
                    raw_t, lines_t = _read_vga_raw_and_lines(vm)
                    non_empty = [ln for ln in lines_t if ln.strip()]
                    joined_t = "\n".join(lines_t)
                    # Ensure the app actually drew its TUI (not still sitting at shell prompt)
                    if len(non_empty) >= 3 and not joined_t.rstrip().endswith("LamaOS>"):
                        _assert_no_vga_mojibake(vm, raw_t, f"tui_text:{app_cmd}")
                        if app_cmd == "top":
                            assert "TOP" in joined_t.upper(), (
                                f"[top] Expected 'TOP' header on Mode 0x03 TUI screen!\n"
                                f"{_diag_snapshot(vm, 'top_header', raw_t)}"
                            )
                        rendered = True
                        break
                elif mode_seen == 0x13:
                    vram = vm.read_phys_mem(0xA0000, 64000)
                    if (64000 - vram.count(0)) > 500 and len(set(vram)) >= 3:
                        rendered = True
                        break
                time.sleep(0.15)

            assert rendered, (
                f"[{app_cmd}] Interactive app failed to render a valid TUI/GUI screen "
                f"(last BDA mode=0x{mode_seen:02X})!\n{_diag_snapshot(vm, f'tui_render:{app_cmd}')}"
            )
            if app_cmd == "top":
                assert mode_seen == 0x03, f"[top] Expected BDA mode 0x03, got 0x{mode_seen:02X}"

            vm.send_special_key(exit_key)
            time.sleep(0.15)
            raw_ret, _, _, _, _ = _wait_for_idle_shell_prompt(
                vm,
                context=f"{app_cmd}:exit",
                timeout=8.0,
            )
            assert vm.read_phys_mem(0x0449, 1)[0] == 0x03
            bda_attr = vm.read_phys_mem(0x04F0, 1)[0]
            assert bda_attr == 0x0F, (
                f"[{app_cmd}] BDA [0x04F0] was 0x{bda_attr:02X} after exit (expected 0x0F)!\n"
                f"{_diag_snapshot(vm, f'{app_cmd}:bda_04F0', raw_ret)}"
            )
            _assert_no_vga_mojibake(vm, raw_ret, f"{app_cmd}:post_exit")


# ==============================================================================
# 5. All Mode 13h GUI Apps & Games: Render Verification & Clean ESC Exit
# ==============================================================================


MODE13H_APP_BATCHES: List[Tuple[str, bool, List[str]]] = [
    (
        "desktop_and_office",
        False,
        ["gui", "explorer", "settings", "calc", "notes", "sheet", "calendar"],
    ),
    (
        "creative_and_media",
        False,
        ["clock", "slides", "paint", "fontedit", "palette", "mandel", "synth"],
    ),
    (
        "system_storage_and_network",
        True,
        ["browser", "pkg", "archive", "sysmon", "memory", "regedit", "netstat"],
    ),
    (
        "ipc_and_arcade_games",
        False,
        ["ipcchat", "chess", "mine", "tetris", "snake", "pong", "arkanoid"],
    ),
]


@pytest.mark.qemu
def test_gui_and_games_mode13h_render_and_clean_exit() -> None:
    """Batch-verify all 28 Mode `0x13` GUI & Game apps (>500 px, >=3 colors, clean ESC to 0x0F)."""
    _require_qemu_and_image()

    for batch_name, use_ne2k, app_cmds in MODE13H_APP_BATCHES:
        with QemuHarness(copy_image=True, enable_ne2k=use_ne2k) as vm:
            _boot_to_shell(vm)
            for app_cmd in app_cmds:
                _exercise_mode13h_app(
                    vm,
                    cmd=app_cmd,
                    exit_special_key="esc",
                    render_timeout=10.0,
                    exit_timeout=8.0,
                )
