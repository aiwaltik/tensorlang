import os
import re
import subprocess
from pathlib import Path

from tensorlang.assembler import Assembler
from tensorlang.runtime.asm_repo import ASMRepository


ASM_PATH = (
    Path(__file__).resolve().parents[2]
    / "tensorlang"
    / "runtime"
    / "asm"
    / "collections"
    / "rt_slot_ops.asm"
)


def test_rt_slot_ops_file_and_labels_exist():
    assert ASM_PATH.is_file(), f"Missing {ASM_PATH}"
    content = ASM_PATH.read_text(encoding="utf-8")

    for label in (
        "rt_strcpy_di_si",
        "rt_slot_write_int64",
        "rt_slot_write_bool64",
        "rt_slot_write_str64",
    ):
        assert re.search(rf"^{label}:", content, re.MULTILINE), f"Missing label {label}"


def test_rt_slot_ops_discovered_by_asm_repository():
    repo = ASMRepository()
    repo.load_all()
    lines = repo.get_function("rt_slot_ops")
    assert lines, "ASMRepository did not load 'rt_slot_ops'"
    joined = "\n".join(lines)
    assert "rt_strcpy_di_si:" in joined
    assert "rt_slot_write_int64:" in joined
    assert "rt_slot_write_bool64:" in joined
    assert "rt_slot_write_str64:" in joined


def test_rt_slot_ops_valid_16bit_effective_addresses():
    content = ASM_PATH.read_text(encoding="utf-8")
    for raw_line in content.splitlines():
        code = raw_line.split(";", 1)[0].strip()
        if not code or code.startswith("[BITS") or code.startswith("[ORG"):
            continue
        for match in re.finditer(r"\[([^\]]+)\]", code):
            expr = match.group(1).strip().lower()
            # Ensure no illegal 16-bit base/index registers like ax, cx, dx, sp
            tokens = re.findall(r"\b[a-z]+\b", expr)
            illegal = set(tokens) & {"ax", "cx", "dx", "sp", "al", "ah", "bl", "bh", "cl", "ch", "dl", "dh"}
            assert not illegal, f"Illegal 16-bit effective address [{expr}] in line: {raw_line}"


def test_rt_slot_ops_assembles_cleanly_and_compactly(tmp_path):
    asm_source = "[BITS 16]\n[ORG 0x0000]\n\n" + ASM_PATH.read_text(encoding="utf-8")
    asm_file = tmp_path / "rt_slot_ops_test.asm"
    bin_file = tmp_path / "rt_slot_ops_test.bin"
    asm_file.write_text(asm_source, encoding="utf-8")

    # Assemble via Assembler wrapper
    assert Assembler.assemble(str(asm_file), str(bin_file), silent=True) is True
    assert bin_file.is_file()

    size = os.path.getsize(bin_file)
    # 4 subroutines + "True\0" + "False\0" should be well under 128 bytes
    assert 40 <= size <= 120, f"Unexpected binary size: {size} bytes"

    # Also verify zero NASM warnings/errors directly
    proc = subprocess.run(
        ["nasm", "-f", "bin", "-w+all", str(asm_file), "-o", str(bin_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"NASM failed: {proc.stderr}"
    assert proc.stderr.strip() == "", f"NASM emitted warnings: {proc.stderr}"


def test_rt_slot_ops_caller_integration_assembles(tmp_path):
    body = ASM_PATH.read_text(encoding="utf-8")
    harness = f"""[BITS 16]
[ORG 0x0000]

start:
    mov di, slot_buf
    mov ax, -12345
    call rt_slot_write_int64

    mov di, slot_buf
    mov ax, 1
    call rt_slot_write_bool64

    mov di, slot_buf
    mov si, sample_str
    call rt_slot_write_str64

    mov di, slot_buf
    mov si, sample_str
    call rt_strcpy_di_si
    ret

{body}

sample_str:
    db "hello", 0
slot_buf:
    times 64 db 0
"""
    asm_file = tmp_path / "harness.asm"
    bin_file = tmp_path / "harness.bin"
    asm_file.write_text(harness, encoding="utf-8")

    assert Assembler.assemble(str(asm_file), str(bin_file), silent=True) is True
    assert bin_file.is_file()
    assert os.path.getsize(bin_file) > 64
