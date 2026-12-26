# tensorlang/semantics/types.py
"""
Structured type representation for TensorLang semantics and codegen.

Provides `TypeKind` and immutable `TensorType` with bidirectional conversion
to and from legacy TensorLang string type tags (e.g., `'number'`, `'int'`,
`'str_ptr'`, `'array:string'`, `'tuple:number'`, `'dict:float'`, `'object:Person'`).
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union


class TypeKind(str, Enum):
    """Canonical enumeration of TensorLang value and symbol types."""

    UNKNOWN = "unknown"
    NONE = "none"
    INT = "int"
    U8 = "u8"
    I8 = "i8"
    U16 = "u16"
    I16 = "i16"
    U32 = "u32"
    I32 = "i32"
    FAR_PTR = "far_ptr"
    FLOAT = "float"
    BOOL = "bool"
    CHAR = "char"
    STRING = "string"
    COMPLEX = "complex"
    RANGE = "range"
    ARRAY = "array"
    TUPLE = "tuple"
    SET = "set"
    FROZENSET = "frozenset"
    DICT = "dict"
    OBJECT = "object"
    CLASS = "class"
    FUNCTION = "function"


_SIZED_INT_KINDS = frozenset({
    TypeKind.U8,
    TypeKind.I8,
    TypeKind.U16,
    TypeKind.I16,
    TypeKind.U32,
    TypeKind.I32,
})

_INT_KINDS = frozenset({
    TypeKind.INT,
    TypeKind.U8,
    TypeKind.I8,
    TypeKind.U16,
    TypeKind.I16,
    TypeKind.U32,
    TypeKind.I32,
})

_UNSIGNED_KINDS = frozenset({
    TypeKind.U8,
    TypeKind.U16,
    TypeKind.U32,
    TypeKind.FAR_PTR,
})

_SIGNED_INT_KINDS = frozenset({
    TypeKind.INT,
    TypeKind.I8,
    TypeKind.I16,
    TypeKind.I32,
})

_BIT_WIDTH_MAP = {
    TypeKind.U8: 8,
    TypeKind.I8: 8,
    TypeKind.CHAR: 8,
    TypeKind.INT: 16,
    TypeKind.U16: 16,
    TypeKind.I16: 16,
    TypeKind.BOOL: 16,
    TypeKind.U32: 32,
    TypeKind.I32: 32,
    TypeKind.FAR_PTR: 32,
    TypeKind.FLOAT: 32,
    TypeKind.COMPLEX: 64,
}

_COLLECTION_KINDS = frozenset({
    TypeKind.ARRAY,
    TypeKind.TUPLE,
    TypeKind.SET,
    TypeKind.FROZENSET,
    TypeKind.DICT,
})

_SEQUENCE_KINDS = frozenset({
    TypeKind.ARRAY,
    TypeKind.TUPLE,
    TypeKind.STRING,
    TypeKind.RANGE,
})

_NUMERIC_KINDS = frozenset(_INT_KINDS | {
    TypeKind.FLOAT,
    TypeKind.COMPLEX,
})

_PRIMITIVE_KEY_PREFIXES = frozenset({
    "number",
    "int",
    "u8",
    "i8",
    "u16",
    "i16",
    "u32",
    "i32",
    "far_ptr",
    "float",
    "bool",
    "char",
    "string",
    "str",
    "str_ptr",
    "complex",
})


@dataclass(frozen=True)
class TensorType:
    """
    Immutable structured type descriptor for TensorLang expressions and symbols.
    """

    kind: TypeKind = TypeKind.UNKNOWN
    elem_type: Optional["TensorType"] = None
    key_type: Optional["TensorType"] = None
    class_name: Optional[str] = None
    is_pointer: bool = False

    def __post_init__(self) -> None:
        if self.kind == TypeKind.FAR_PTR and not self.is_pointer:
            object.__setattr__(self, "is_pointer", True)

    # ------------------------------------------------------------------
    # Helper predicates
    # ------------------------------------------------------------------

    @property
    def is_unknown(self) -> bool:
        return self.kind == TypeKind.UNKNOWN

    @property
    def is_none(self) -> bool:
        return self.kind == TypeKind.NONE

    @property
    def is_string(self) -> bool:
        return self.kind == TypeKind.STRING

    @property
    def is_char(self) -> bool:
        return self.kind == TypeKind.CHAR

    @property
    def is_numeric(self) -> bool:
        return self.kind in _NUMERIC_KINDS

    @property
    def is_int(self) -> bool:
        return self.kind in _INT_KINDS

    @property
    def is_sized_int(self) -> bool:
        return self.kind in _SIZED_INT_KINDS

    @property
    def is_unsigned(self) -> bool:
        return self.kind in _UNSIGNED_KINDS

    @property
    def is_signed(self) -> bool:
        return self.kind in _SIGNED_INT_KINDS or self.kind in (TypeKind.FLOAT, TypeKind.COMPLEX)

    @property
    def is_far_ptr(self) -> bool:
        return self.kind == TypeKind.FAR_PTR

    @property
    def bit_width(self) -> Optional[int]:
        if self.kind in _BIT_WIDTH_MAP:
            return _BIT_WIDTH_MAP[self.kind]
        if self.is_pointer:
            return 16
        return None

    @property
    def byte_size(self) -> Optional[int]:
        bw = self.bit_width
        return (bw // 8) if bw is not None else None

    @property
    def is_float(self) -> bool:
        return self.kind == TypeKind.FLOAT

    @property
    def is_bool(self) -> bool:
        return self.kind == TypeKind.BOOL

    @property
    def is_complex(self) -> bool:
        return self.kind == TypeKind.COMPLEX

    @property
    def is_collection(self) -> bool:
        return self.kind in _COLLECTION_KINDS

    @property
    def is_sequence(self) -> bool:
        return self.kind in _SEQUENCE_KINDS

    @property
    def is_object(self) -> bool:
        return self.kind == TypeKind.OBJECT

    @property
    def is_class(self) -> bool:
        return self.kind == TypeKind.CLASS

    @property
    def is_function(self) -> bool:
        return self.kind == TypeKind.FUNCTION

    # ------------------------------------------------------------------
    # Factory constructors
    # ------------------------------------------------------------------

    @classmethod
    def array(cls, elem_type: Optional[Union["TensorType", str]] = None) -> "TensorType":
        et = cls.from_legacy(elem_type) if isinstance(elem_type, str) else elem_type
        return cls(kind=TypeKind.ARRAY, elem_type=et)

    @classmethod
    def tuple(cls, elem_type: Optional[Union["TensorType", str]] = None) -> "TensorType":
        et = cls.from_legacy(elem_type) if isinstance(elem_type, str) else elem_type
        return cls(kind=TypeKind.TUPLE, elem_type=et)

    @classmethod
    def set(cls, elem_type: Optional[Union["TensorType", str]] = None) -> "TensorType":
        et = cls.from_legacy(elem_type) if isinstance(elem_type, str) else elem_type
        return cls(kind=TypeKind.SET, elem_type=et)

    @classmethod
    def frozenset(cls, elem_type: Optional[Union["TensorType", str]] = None) -> "TensorType":
        et = cls.from_legacy(elem_type) if isinstance(elem_type, str) else elem_type
        return cls(kind=TypeKind.FROZENSET, elem_type=et)

    @classmethod
    def dict(
        cls,
        elem_type: Optional[Union["TensorType", str]] = None,
        key_type: Optional[Union["TensorType", str]] = None,
    ) -> "TensorType":
        et = cls.from_legacy(elem_type) if isinstance(elem_type, str) else elem_type
        kt = cls.from_legacy(key_type) if isinstance(key_type, str) else key_type
        return cls(kind=TypeKind.DICT, elem_type=et, key_type=kt)

    @classmethod
    def object(cls, class_name: Optional[str] = None) -> "TensorType":
        return cls(kind=TypeKind.OBJECT, class_name=class_name or None)

    @classmethod
    def class_type(cls, class_name: Optional[str] = None) -> "TensorType":
        return cls(kind=TypeKind.CLASS, class_name=class_name or None)

    # ------------------------------------------------------------------
    # Legacy conversion
    # ------------------------------------------------------------------

    @classmethod
    def from_legacy(cls, type_str: Optional[Union[str, "TensorType"]]) -> "TensorType":
        """
        Parse a legacy TensorLang string type tag into a structured `TensorType`.
        """
        if isinstance(type_str, TensorType):
            return type_str
        if type_str is None or not isinstance(type_str, str):
            return UNKNOWN_TYPE

        raw = type_str.strip()
        if not raw:
            return UNKNOWN_TYPE

        low = raw.lower()
        if low == "unknown":
            return UNKNOWN_TYPE
        if low == "none":
            return NONE_TYPE
        if low in ("number", "int"):
            return INT_TYPE
        if low in ("u8", "uint8", "byte"):
            return U8_TYPE
        if low in ("i8", "int8", "sbyte"):
            return I8_TYPE
        if low in ("u16", "uint16", "word", "ushort"):
            return U16_TYPE
        if low in ("i16", "int16", "short"):
            return I16_TYPE
        if low in ("u32", "uint32", "dword", "ulong"):
            return U32_TYPE
        if low in ("i32", "int32", "long"):
            return I32_TYPE
        if low in ("far_ptr", "farptr"):
            return FAR_PTR_TYPE
        if low == "float":
            return FLOAT_TYPE
        if low == "bool":
            return BOOL_TYPE
        if low == "char":
            return CHAR_TYPE
        if low in ("string", "str"):
            return STRING_TYPE
        if low == "str_ptr":
            return STR_PTR_TYPE
        if low == "complex":
            return COMPLEX_TYPE
        if low == "range":
            return RANGE_TYPE
        if low in ("function", "func"):
            return FUNCTION_TYPE
        if low in ("array", "list"):
            return ARRAY_TYPE
        if low == "tuple":
            return TUPLE_TYPE
        if low == "set":
            return SET_TYPE
        if low == "frozenset":
            return FROZENSET_TYPE
        if low == "dict":
            return DICT_TYPE
        if low == "object":
            return cls(kind=TypeKind.OBJECT)
        if low == "class":
            return cls(kind=TypeKind.CLASS)

        if "[" in raw and raw.endswith("]"):
            prefix, inner = raw.split("[", 1)
            p_low = prefix.strip().lower()
            inner = inner[:-1].strip()
            if p_low in ("list", "array", "tuple", "set", "frozenset"):
                kind_map = {
                    "array": TypeKind.ARRAY,
                    "list": TypeKind.ARRAY,
                    "tuple": TypeKind.TUPLE,
                    "set": TypeKind.SET,
                    "frozenset": TypeKind.FROZENSET,
                }
                if p_low == "tuple" and "," in inner:
                    parts = [seg.strip() for seg in inner.split(",") if seg.strip() and seg.strip() != "..."]
                    elem_t = cls.from_legacy(parts[0]) if parts else None
                else:
                    elem_t = cls.from_legacy(inner) if inner else None
                return cls(kind=kind_map[p_low], elem_type=elem_t)
            if p_low == "dict":
                if not inner:
                    return DICT_TYPE
                if "," in inner:
                    k_seg, v_seg = inner.split(",", 1)
                    return cls(
                        kind=TypeKind.DICT,
                        key_type=cls.from_legacy(k_seg.strip()),
                        elem_type=cls.from_legacy(v_seg.strip()),
                    )
                return cls(kind=TypeKind.DICT, elem_type=cls.from_legacy(inner))

        if ":" in raw:
            prefix, rest = raw.split(":", 1)
            p_low = prefix.strip().lower()
            rest = rest.strip()

            if p_low == "object":
                return cls(kind=TypeKind.OBJECT, class_name=rest or None)
            if p_low == "class":
                return cls(kind=TypeKind.CLASS, class_name=rest or None)
            if p_low in ("function", "func"):
                ret_t = cls.from_legacy(rest) if rest else None
                return cls(kind=TypeKind.FUNCTION, elem_type=ret_t)

            if p_low in ("array", "list", "tuple", "set", "frozenset"):
                kind_map = {
                    "array": TypeKind.ARRAY,
                    "list": TypeKind.ARRAY,
                    "tuple": TypeKind.TUPLE,
                    "set": TypeKind.SET,
                    "frozenset": TypeKind.FROZENSET,
                }
                elem_t = cls.from_legacy(rest) if rest else None
                return cls(kind=kind_map[p_low], elem_type=elem_t)

            if p_low == "dict":
                if not rest:
                    return DICT_TYPE
                if ":" in rest:
                    first_seg, second_seg = rest.split(":", 1)
                    if first_seg.strip().lower() in _PRIMITIVE_KEY_PREFIXES:
                        return cls(
                            kind=TypeKind.DICT,
                            key_type=cls.from_legacy(first_seg),
                            elem_type=cls.from_legacy(second_seg),
                        )
                return cls(kind=TypeKind.DICT, elem_type=cls.from_legacy(rest))

        return UNKNOWN_TYPE

    def to_legacy(self, prefer_number: bool = True) -> str:
        """
        Convert back to a legacy TensorLang string type tag.

        When `prefer_number=True` (the default for `SemanticAnalyzer` and `TypeChecker`),
        `TypeKind.INT` converts to `'number'`. When `prefer_number=False`, it converts to `'int'`.
        """
        if self.kind == TypeKind.UNKNOWN:
            return "unknown"
        if self.kind == TypeKind.NONE:
            return "none"
        if self.kind == TypeKind.INT:
            return "number" if prefer_number else "int"
        if self.kind in _SIZED_INT_KINDS:
            return self.kind.value
        if self.kind == TypeKind.FAR_PTR:
            return "far_ptr"
        if self.kind == TypeKind.FLOAT:
            return "float"
        if self.kind == TypeKind.BOOL:
            return "bool"
        if self.kind == TypeKind.CHAR:
            return "char"
        if self.kind == TypeKind.STRING:
            return "str_ptr" if self.is_pointer else "string"
        if self.kind == TypeKind.COMPLEX:
            return "complex"
        if self.kind == TypeKind.RANGE:
            return "range"
        if self.kind == TypeKind.FUNCTION:
            if self.elem_type is not None and self.elem_type.kind != TypeKind.UNKNOWN:
                return f"function:{self.elem_type.to_legacy(prefer_number=prefer_number)}"
            return "function"
        if self.kind == TypeKind.OBJECT:
            return f"object:{self.class_name}" if self.class_name else "object"
        if self.kind == TypeKind.CLASS:
            return f"class:{self.class_name}" if self.class_name else "class"

        if self.kind in (TypeKind.ARRAY, TypeKind.TUPLE, TypeKind.SET, TypeKind.FROZENSET):
            base = self.kind.value
            if self.elem_type is not None and self.elem_type.kind != TypeKind.UNKNOWN:
                return f"{base}:{self.elem_type.to_legacy(prefer_number=prefer_number)}"
            return base

        if self.kind == TypeKind.DICT:
            if self.key_type is not None and self.elem_type is not None:
                kt = self.key_type.to_legacy(prefer_number=prefer_number)
                vt = self.elem_type.to_legacy(prefer_number=prefer_number)
                return f"dict:{kt}:{vt}"
            if self.elem_type is not None and self.elem_type.kind != TypeKind.UNKNOWN:
                return f"dict:{self.elem_type.to_legacy(prefer_number=prefer_number)}"
            return "dict"

        return "unknown"

    def to_codegen_type(self) -> str:
        """
        Convert to codegen type tag convention (returns `'int'` instead of `'number'`,
        matching `ExpressionGenerator._get_expr_type`).
        """
        return self.to_legacy(prefer_number=False)

    def __str__(self) -> str:
        return self.to_legacy(prefer_number=True)


# Singleton instances for common unparameterized types
UNKNOWN_TYPE = TensorType(TypeKind.UNKNOWN)
NONE_TYPE = TensorType(TypeKind.NONE)
INT_TYPE = TensorType(TypeKind.INT)
U8_TYPE = TensorType(TypeKind.U8)
I8_TYPE = TensorType(TypeKind.I8)
U16_TYPE = TensorType(TypeKind.U16)
I16_TYPE = TensorType(TypeKind.I16)
U32_TYPE = TensorType(TypeKind.U32)
I32_TYPE = TensorType(TypeKind.I32)
FAR_PTR_TYPE = TensorType(TypeKind.FAR_PTR, is_pointer=True)
FLOAT_TYPE = TensorType(TypeKind.FLOAT)
BOOL_TYPE = TensorType(TypeKind.BOOL)
CHAR_TYPE = TensorType(TypeKind.CHAR)
STRING_TYPE = TensorType(TypeKind.STRING, is_pointer=False)
STR_PTR_TYPE = TensorType(TypeKind.STRING, is_pointer=True)
COMPLEX_TYPE = TensorType(TypeKind.COMPLEX)
RANGE_TYPE = TensorType(TypeKind.RANGE)
FUNCTION_TYPE = TensorType(TypeKind.FUNCTION)
ARRAY_TYPE = TensorType(TypeKind.ARRAY)
TUPLE_TYPE = TensorType(TypeKind.TUPLE)
SET_TYPE = TensorType(TypeKind.SET)
FROZENSET_TYPE = TensorType(TypeKind.FROZENSET)
DICT_TYPE = TensorType(TypeKind.DICT)

__all__ = [
    "TypeKind",
    "TensorType",
    "UNKNOWN_TYPE",
    "NONE_TYPE",
    "INT_TYPE",
    "U8_TYPE",
    "I8_TYPE",
    "U16_TYPE",
    "I16_TYPE",
    "U32_TYPE",
    "I32_TYPE",
    "FAR_PTR_TYPE",
    "FLOAT_TYPE",
    "BOOL_TYPE",
    "CHAR_TYPE",
    "STRING_TYPE",
    "STR_PTR_TYPE",
    "COMPLEX_TYPE",
    "RANGE_TYPE",
    "FUNCTION_TYPE",
    "ARRAY_TYPE",
    "TUPLE_TYPE",
    "SET_TYPE",
    "FROZENSET_TYPE",
    "DICT_TYPE",
]
