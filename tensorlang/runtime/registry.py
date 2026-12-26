# tensorlang/runtime/registry.py
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple, Any

@dataclass
class FunctionSignature:
    """Represents a runtime function's interface and dependencies."""
    module: Optional[str]
    name: str
    return_type: str = 'none'
    dependencies: List[str] = field(default_factory=list)
    generator_callback: Optional[Callable] = None
    param_types: List[str] = field(default_factory=list)
    description: str = ""

class LibraryRegistry:
    """
    Central registry for runtime/standard library functions and constants.
    Allows declarative registration without hardcoding in the compiler.
    """
    def __init__(self):
        self.functions: Dict[Tuple[Optional[str], str], FunctionSignature] = {}
        self.constants: Dict[str, Dict[str, Any]] = {}

    def register(self, module: Optional[str], name: str, return_type: str = 'none', dependencies: Optional[List[str]] = None):
        """Decorator or direct call to register a function."""
        if dependencies is None:
            dependencies = []

        def decorator(func: Callable):
            sig = FunctionSignature(
                module=module,
                name=name,
                return_type=return_type,
                dependencies=dependencies,
                generator_callback=func
            )
            self.functions[(module, name)] = sig
            return func

        return decorator

    def register_signature(self, sig: FunctionSignature):
        """Registers a declarative signature directly."""
        self.functions[(sig.module, sig.name)] = sig

    def is_registered(self, module: Optional[str], name: str) -> bool:
        return (module, name) in self.functions

    def get_signature(self, module: Optional[str], name: str) -> Optional[FunctionSignature]:
        return self.functions.get((module, name))

    def get_return_type(self, module: Optional[str], name: str, default: str = 'unknown') -> str:
        sig = self.functions.get((module, name))
        return sig.return_type if sig else default

    def generate_call(self, ctx: Any, module: Optional[str], name: str, args: list, is_statement: bool) -> str:
        """Invokes the generator callback if present and adds dependencies to used_functions."""
        sig = self.functions.get((module, name))
        if not sig:
            raise KeyError(f"Function {module}.{name} is not registered")

        for dep in sig.dependencies:
            ctx.parent.used_functions.add(dep)

        if sig.generator_callback:
            return sig.generator_callback(ctx, args, is_statement)

        # Generic default call if no bespoke callback is specified
        target_symbol = f"{module}_{name}" if module else name
        ctx.parent.used_functions.add(target_symbol)
        ctx.parent.asm_code.append(f"    call {target_symbol}")
        return "ax"

    def register_constant(self, module: str, key: str, value: Any):
        if module not in self.constants:
            self.constants[module] = {}
        self.constants[module][key] = value

    def get_constant(self, module: str, attribute: str, strict: bool = False) -> Any:
        mod = self.constants.get(module)
        if mod is None:
            if strict:
                raise SyntaxError(f"Compile Error: Module '{module}' does not exist or has no constants.")
            return None
        val = mod.get(attribute)
        if val is None and strict:
            raise SyntaxError(f"Compile Error: Module '{module}' has no attribute '{attribute}'.")
        return val
