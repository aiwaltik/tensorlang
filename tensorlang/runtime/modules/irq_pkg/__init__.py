# tensorlang/runtime/modules/irq_pkg/__init__.py
from .int_calls import register_int_calls
from .vectors_context import register_vectors_context


def register_module(registry):
    """Registers the irq low-level interrupt and context management module."""
    register_int_calls(registry)
    register_vectors_context(registry)
