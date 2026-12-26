# tensorlang/runtime/modules/cpu_pkg/__init__.py
from .ports import register_ports
from .regs_ctrl import register_regs_ctrl
from .bit_math import register_bit_math
from .tasks_pmode import register_tasks_pmode


def register_module(registry):
    """Registers all CPU intrinsics into the module registry."""
    register_ports(registry)
    register_regs_ctrl(registry)
    register_bit_math(registry)
    register_tasks_pmode(registry)
