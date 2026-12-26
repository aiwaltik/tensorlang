# tensorlang/runtime/modules/mem_pkg/__init__.py
from .scalar_ops import register_scalar_ops
from .block_ops import register_block_ops
from .str_ops import register_str_ops


def register_module(registry):
    """Registers all memory intrinsics into the module registry."""
    register_scalar_ops(registry)
    register_block_ops(registry)
    register_str_ops(registry)
