# tests/unit/test_runtime.py
import unittest
from tensorlang.runtime import registry, MODULE_CONSTANTS, get_module_constant, ASMRepository, RuntimeLinker

class TestRuntime(unittest.TestCase):
    def test_registry_loaded(self):
        self.assertGreaterEqual(len(registry.functions), 80)
        self.assertTrue(registry.is_registered(None, 'len'))
        self.assertTrue(registry.is_registered('os', 'exec'))
        self.assertTrue(registry.is_registered('math', 'sin'))

    def test_module_constants(self):
        self.assertEqual(get_module_constant('color', 'WHITE'), 15)
        self.assertEqual(get_module_constant('color', 'BLACK'), 0)
        self.assertEqual(get_module_constant('keyb', 'ENTER'), 0x1C0D)

    def test_asm_repository(self):
        repo = ASMRepository.get_instance()
        self.assertGreaterEqual(len(repo.functions), 80)
        print_lines = repo.get_function('print_string')
        self.assertTrue(len(print_lines) > 0)
        self.assertTrue(any('print_string:' in line for line in print_lines))

    def test_runtime_linker(self):
        linker = RuntimeLinker()
        resolved = linker.resolve_dependencies({'os_write'})
        self.assertIn('find_free_cluster', resolved)
        self.assertIn('load_fat', resolved)

if __name__ == '__main__':
    unittest.main()
