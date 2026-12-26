# tests/integration/test_compile.py
import unittest
import os
from tensorlang.driver.compiler import TensorLangCompiler

class TestIntegrationCompile(unittest.TestCase):
    def setUp(self):
        self.compiler = TensorLangCompiler(opt_level=1)
        os.makedirs("build/test_bin", exist_ok=True)
        os.makedirs("build/test_asm", exist_ok=True)

    def test_compile_kernel(self):
        asm_out = "build/test_asm/kernel.asm"
        bin_out = "build/test_bin/kernel.bin"
        self.compiler.compile("lama_os/kernel/kernel.tns", output_asm=asm_out, output_bin=bin_out, is_kernel=True)
        self.assertTrue(os.path.exists(asm_out))
        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)

    def test_compile_hello(self):
        asm_out = "build/test_asm/hello.asm"
        bin_out = "build/test_bin/hello.bin"
        self.compiler.compile("lama_os/programs/hello/hello.tns", output_asm=asm_out, output_bin=bin_out, is_kernel=False)
        self.assertTrue(os.path.exists(asm_out))
        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)

    def test_compile_shell(self):
        asm_out = "build/test_asm/shell.asm"
        bin_out = "build/test_bin/shell.bin"
        self.compiler.compile("lama_os/programs/shell/shell.tns", output_asm=asm_out, output_bin=bin_out, is_kernel=False)
        self.assertTrue(os.path.exists(asm_out))
        self.assertTrue(os.path.exists(bin_out))
        self.assertGreater(os.path.getsize(bin_out), 0)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree("build/test_asm", ignore_errors=True)
        shutil.rmtree("build/test_bin", ignore_errors=True)

if __name__ == '__main__':
    unittest.main()
