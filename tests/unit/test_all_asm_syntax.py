# tests/unit/test_all_asm_syntax.py
import os
import shutil
import tempfile
import unittest

from tensorlang.ast import Program
from tensorlang.backend import Assembler
from tensorlang.codegen import CodeGenerator
from tensorlang.driver.compiler import TensorLangCompiler
from tensorlang.runtime import ASMRepository, RuntimeLinker, registry


class TestAllAsmSyntax(unittest.TestCase):
    def setUp(self):
        self.repo = ASMRepository.get_instance()
        self.linker = RuntimeLinker(self.repo)
        self.tmpdir = tempfile.mkdtemp(prefix="tensorlang_asm_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_runtime_linker_links_all_registered_functions(self):
        all_repo_funcs = set(self.repo.functions.keys())
        self.assertGreaterEqual(len(all_repo_funcs), 80)

        # Ensure every registered library signature's dependencies exist and can be linked
        for (mod, name), sig in registry.functions.items():
            for dep in sig.dependencies:
                resolved = self.linker.resolve_dependencies({dep})
                self.assertIn(dep, resolved)
                linked_lines = self.linker.link({dep})
                self.assertGreater(len(linked_lines), 0)

        # Ensure every function in ASMRepository can be linked individually
        for fn_name in sorted(all_repo_funcs):
            linked = self.linker.link({fn_name})
            self.assertTrue(
                any(line.strip() for line in linked),
                f"RuntimeLinker returned empty output for {fn_name}",
            )

    def test_nasm_assembles_all_runtime_asm_functions(self):
        # Link and assemble all unique runtime ASM routines with NASM in 16-bit mode
        cg = CodeGenerator(opt_level=0)
        unique_funcs = set(self.repo.functions.keys()) - {"str_pop"}
        cg.used_functions.update(unique_funcs)
        asm_lines = cg.generate(Program([]), is_kernel=False)

        asm_path = os.path.join(self.tmpdir, "all_runtime.asm")
        bin_path = os.path.join(self.tmpdir, "all_runtime.bin")
        with open(asm_path, "w", encoding="utf-8") as f:
            f.write("\n".join(asm_lines) + "\n")

        assembler = Assembler()
        success = assembler.assemble(asm_path, bin_path, silent=True)
        self.assertTrue(success, "NASM failed to assemble linked runtime ASM functions")
        self.assertTrue(os.path.exists(bin_path))
        self.assertGreater(os.path.getsize(bin_path), 0)

        # Also verify the str_pop alias template assembles cleanly
        cg_alias = CodeGenerator(opt_level=0)
        cg_alias.used_functions.add("str_pop")
        alias_asm_lines = cg_alias.generate(Program([]), is_kernel=False)
        alias_asm_path = os.path.join(self.tmpdir, "str_pop_alias.asm")
        alias_bin_path = os.path.join(self.tmpdir, "str_pop_alias.bin")
        with open(alias_asm_path, "w", encoding="utf-8") as f:
            f.write("\n".join(alias_asm_lines) + "\n")
        self.assertTrue(assembler.assemble(alias_asm_path, alias_bin_path, silent=True))

    def test_compile_shell_integration(self):
        compiler = TensorLangCompiler(opt_level=1)
        asm_out = os.path.join(self.tmpdir, "shell.asm")
        bin_out = os.path.join(self.tmpdir, "shell.bin")
        compiler.compile(
            "lama_os/programs/shell/shell.tns",
            output_asm=asm_out,
            output_bin=bin_out,
            is_kernel=False,
            use_spinner=False,
        )
        self.assertTrue(os.path.exists(asm_out))
        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)


if __name__ == "__main__":
    unittest.main()
