# tensorlang/backend/assembler.py
import subprocess
import os
import math
from typing import Optional
from tensorlang.core.diagnostics import Diagnostics

class Assembler:
    """Wrapper for NASM assembler and QEMU emulator."""
    
    @staticmethod
    def assemble(asm_file: str, bin_file: str, silent: bool = False) -> bool:
        """Assembles an ASM file into a binary using NASM."""
        try:
            cmd = ['nasm', '-f', 'bin', asm_file, '-o', bin_file]
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode == 0:
                size = os.path.getsize(bin_file)
                if not silent:
                    Diagnostics.success(f"BIN file created: {bin_file} (Size: {size} bytes, {math.ceil(size/512)} sectors)")
                return True
            else:
                Diagnostics.error(f"NASM Error:\n{result.stderr}")
                return False
                
        except (subprocess.CalledProcessError, FileNotFoundError):
            Diagnostics.error("NASM is not installed or not found in PATH.")
            return False
    
    @staticmethod
    def run_in_qemu(bin_file: str):
        """Runs the binary in QEMU floppy emulation."""
        try:
            cmd = ['qemu-system-x86_64', '-drive', f'file={bin_file},format=raw,if=floppy', '-net', 'nic,model=ne2k_isa', '-net', 'user']
            subprocess.run(cmd)
        except FileNotFoundError:
            Diagnostics.error("QEMU is not installed or not found in PATH.")
