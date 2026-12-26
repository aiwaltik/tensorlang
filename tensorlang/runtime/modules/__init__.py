# tensorlang/runtime/modules/__init__.py
from .constants import MODULE_CONSTANTS
from . import (
    builtins, time_mod, random_mod, math_mod, os_mod,
    color_mod, vga_mod, mouse_mod, re_mod, net_mod,
    cpu_pkg, mem_pkg, irq_pkg, boot_mod
)

def register_all_modules(registry):
    """Registers all standard library and builtin modules into the registry."""
    # Register constants
    for mod_name, const_dict in MODULE_CONSTANTS.items():
        for k, v in const_dict.items():
            registry.register_constant(mod_name, k, v)

    # Register module functions
    builtins.register_module(registry)
    time_mod.register_module(registry)
    random_mod.register_module(registry)
    math_mod.register_module(registry)
    os_mod.register_module(registry)
    color_mod.register_module(registry)
    vga_mod.register_module(registry)
    mouse_mod.register_module(registry)
    re_mod.register_module(registry)
    net_mod.register_module(registry)
    cpu_pkg.register_module(registry)
    mem_pkg.register_module(registry)
    irq_pkg.register_module(registry)
    boot_mod.register_module(registry)
