# tensorlang/semantics/desugar_pkg/context.py
"""
Structured compile-time variable metadata and context for AST desugaring.

Provides:
- `VarCompileInfo`: Typed per-variable compile-time metadata (`collection_value`,
  `exact_float_str`, `pwd_archetype`, `struct_time_*`, `sched_event_id`, `iter_kind`, etc.).
- `KnownCollectionsProxy`: A `dict` subclass that exposes a clean typed API while
  remaining 100% backward-compatible with legacy magic-key dictionary operations
  (`known_cols["__exact_str__x"]`, `known_cols.get("__iter_kind__x")`, `copy.deepcopy`, etc.).
- `DesugarContext`: High-level context wrapper around `KnownCollectionsProxy`.
"""

import copy
from dataclasses import dataclass, fields
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple, Union


# Ordered longest-prefix-first so longer prefixes (e.g. `__struct_time_tuple__`)
# match before shorter prefixes (`__struct_time__`).
_MAGIC_PREFIX_SPEC: Tuple[Tuple[str, str, bool], ...] = (
    ("__struct_time_ts_expr__", "struct_time_ts_expr", False),
    ("__struct_time_tuple__", "struct_time_tuple", False),
    ("__struct_time_call__", "struct_time_call", False),
    ("__is_int_timestamp__", "is_int_timestamp", True),
    ("__ts_extra_offset__", "ts_extra_offset", False),
    ("__pwd_archetype__", "pwd_archetype", False),
    ("__is_timestamp__", "is_timestamp", True),
    ("__struct_time__", "is_struct_time", True),
    ("__is_time_now__", "is_time_now", True),
    ("__exact_str__", "exact_float_str", False),
    ("__iter_kind__", "iter_kind", False),
    ("__was_float__", "was_float", True),
    ("__sched_ev__", "sched_event_id", False),
    ("__decimal__", "decimal_val", False),
    ("__num__", "known_num", False),
    ("__str__", "known_str", False),
)

_ATTR_TO_PREFIX_SPEC: Dict[str, Tuple[str, bool]] = {
    attr_name: (prefix, is_bool)
    for prefix, attr_name, is_bool in _MAGIC_PREFIX_SPEC
}


def _parse_magic_key(key: Any) -> Optional[Tuple[str, str, str, bool]]:
    """
    If `key` starts with a known magic prefix and has a non-empty variable name,
    return `(prefix, var_name, attr_name, is_bool_flag)`. Otherwise return `None`.
    """
    if not isinstance(key, str) or not key.startswith("__"):
        return None
    for prefix, attr_name, is_bool in _MAGIC_PREFIX_SPEC:
        if key.startswith(prefix):
            var_name = key[len(prefix):]
            if var_name:
                return prefix, var_name, attr_name, is_bool
    return None


@dataclass
class VarCompileInfo:
    """
    Structured compile-time metadata for a single variable during desugaring.
    """

    collection_value: Any = None
    has_collection: bool = False
    exact_float_str: Optional[str] = None
    pwd_archetype: Optional[str] = None
    is_struct_time: bool = False
    struct_time_tuple: Optional[Tuple[Any, ...]] = None
    struct_time_call: Any = None
    sched_event_id: Optional[int] = None
    iter_kind: Optional[str] = None

    # Additional metadata tracked by FunctionDesugaringPass
    known_num: Any = None
    known_str: Optional[str] = None
    decimal_val: Any = None
    was_float: bool = False
    struct_time_ts_expr: Any = None
    is_time_now: bool = False
    is_timestamp: bool = False
    is_int_timestamp: bool = False
    ts_extra_offset: Optional[int] = None

    def _bind_owner(self, owner: Optional["KnownCollectionsProxy"], var_name: Optional[str]) -> None:
        object.__setattr__(self, "_owner", owner)
        object.__setattr__(self, "_var_name", var_name)

    def _set_raw(self, attr: str, value: Any) -> None:
        object.__setattr__(self, attr, value)

    def __setattr__(self, name: str, value: Any) -> None:
        object.__setattr__(self, name, value)
        if name.startswith("_"):
            return
        owner: Optional["KnownCollectionsProxy"] = self.__dict__.get("_owner")
        var_name: Optional[str] = self.__dict__.get("_var_name")
        if owner is not None and var_name is not None and not getattr(owner, "_syncing", False):
            if name == "collection_value" and value is not None:
                object.__setattr__(self, "has_collection", True)
            owner._sync_attr_from_info(var_name, self, name, value)

    def reset(self) -> None:
        """Reset all metadata fields to their default values."""
        for f in fields(self):
            default_val = False if f.type is bool or f.default is False else None
            object.__setattr__(self, f.name, default_val)

    def is_empty(self) -> bool:
        """Return True if no metadata or collection is currently active for this variable."""
        return (
            not self.has_collection
            and self.collection_value is None
            and self.exact_float_str is None
            and self.pwd_archetype is None
            and not self.is_struct_time
            and self.struct_time_tuple is None
            and self.struct_time_call is None
            and self.sched_event_id is None
            and self.iter_kind is None
            and self.known_num is None
            and self.known_str is None
            and self.decimal_val is None
            and not self.was_float
            and self.struct_time_ts_expr is None
            and not self.is_time_now
            and not self.is_timestamp
            and not self.is_int_timestamp
            and self.ts_extra_offset is None
        )

    def __deepcopy__(self, memo: Dict[int, Any]) -> "VarCompileInfo":
        cls = self.__class__
        dup = cls.__new__(cls)
        memo[id(self)] = dup
        for f in fields(self):
            val = getattr(self, f.name)
            object.__setattr__(dup, f.name, copy.deepcopy(val, memo))
        object.__setattr__(dup, "_owner", None)
        object.__setattr__(dup, "_var_name", self.__dict__.get("_var_name"))
        return dup


class KnownCollectionsProxy(dict):
    """
    A `dict`-compatible mapping that stores structured `VarCompileInfo` per variable
    while transparently supporting all legacy magic-prefix dictionary operations.
    """

    def __init__(
        self,
        initial: Optional[Union[Mapping[str, Any], "KnownCollectionsProxy"]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self._var_info: Dict[str, VarCompileInfo] = {}
        self._syncing: bool = False
        if initial is not None:
            self.update(initial)
        if kwargs:
            self.update(kwargs)

    # ------------------------------------------------------------------
    # Internal synchronization helpers
    # ------------------------------------------------------------------

    def _ensure_info(self, name: str) -> VarCompileInfo:
        info = self._var_info.get(name)
        if info is None:
            info = VarCompileInfo()
            info._bind_owner(self, name)
            self._var_info[name] = info
        return info

    def _sync_attr_from_info(
        self,
        var_name: str,
        info: VarCompileInfo,
        attr: str,
        value: Any,
    ) -> None:
        prev = self._syncing
        self._syncing = True
        try:
            if attr == "collection_value":
                if info.has_collection:
                    super().__setitem__(var_name, value)
                else:
                    super().pop(var_name, None)
            elif attr == "has_collection":
                if value:
                    super().__setitem__(var_name, info.collection_value)
                else:
                    info._set_raw("collection_value", None)
                    super().pop(var_name, None)
            elif attr in _ATTR_TO_PREFIX_SPEC:
                prefix, is_bool = _ATTR_TO_PREFIX_SPEC[attr]
                key = f"{prefix}{var_name}"
                if is_bool:
                    if bool(value):
                        super().__setitem__(key, True)
                    else:
                        super().pop(key, None)
                else:
                    if value is not None:
                        super().__setitem__(key, value)
                    else:
                        super().pop(key, None)
        finally:
            self._syncing = prev

    def _apply_key_delete_to_info(self, key: Any) -> None:
        parsed = _parse_magic_key(key)
        if parsed is not None:
            _, var_name, attr_name, is_bool = parsed
            info = self._var_info.get(var_name)
            if info is not None:
                info._set_raw(attr_name, False if is_bool else None)
        elif isinstance(key, str):
            info = self._var_info.get(key)
            if info is not None:
                info._set_raw("collection_value", None)
                info._set_raw("has_collection", False)

    # ------------------------------------------------------------------
    # Standard dict overrides
    # ------------------------------------------------------------------

    def __setitem__(self, key: str, value: Any) -> None:
        parsed = _parse_magic_key(key)
        prev = self._syncing
        self._syncing = True
        try:
            if parsed is not None:
                _, var_name, attr_name, is_bool = parsed
                info = self._ensure_info(var_name)
                if is_bool:
                    b_val = bool(value)
                    info._set_raw(attr_name, b_val)
                    if b_val:
                        super().__setitem__(key, value)
                    else:
                        super().pop(key, None)
                else:
                    info._set_raw(attr_name, value)
                    if value is not None:
                        super().__setitem__(key, value)
                    else:
                        super().pop(key, None)
            else:
                super().__setitem__(key, value)
                if isinstance(key, str):
                    info = self._ensure_info(key)
                    info._set_raw("collection_value", value)
                    info._set_raw("has_collection", True)
        finally:
            self._syncing = prev

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        prev = self._syncing
        self._syncing = True
        try:
            self._apply_key_delete_to_info(key)
        finally:
            self._syncing = prev

    def pop(self, key: str, *args: Any) -> Any:
        val = super().pop(key, *args)
        prev = self._syncing
        self._syncing = True
        try:
            self._apply_key_delete_to_info(key)
        finally:
            self._syncing = prev
        return val

    def clear(self) -> None:
        super().clear()
        prev = self._syncing
        self._syncing = True
        try:
            for info in self._var_info.values():
                info.reset()
                info._bind_owner(None, None)
            self._var_info.clear()
        finally:
            self._syncing = prev

    def update(self, *args: Any, **kwargs: Any) -> None:
        if args:
            if len(args) > 1:
                raise TypeError(f"update expected at most 1 argument, got {len(args)}")
            other = args[0]
            if isinstance(other, Mapping):
                for k, v in other.items():
                    self[k] = v
            else:
                for k, v in other:
                    self[k] = v
        for k, v in kwargs.items():
            self[k] = v

    def setdefault(self, key: str, default: Any = None) -> Any:
        if key in self:
            return self[key]
        self[key] = default
        return self[key]

    def copy(self) -> "KnownCollectionsProxy":
        return self.clone()

    def __deepcopy__(self, memo: Dict[int, Any]) -> "KnownCollectionsProxy":
        dup = KnownCollectionsProxy()
        memo[id(self)] = dup
        dup._syncing = True
        try:
            for k, v in super().items():
                dict.__setitem__(dup, copy.deepcopy(k, memo), copy.deepcopy(v, memo))
            for var_name, info in self._var_info.items():
                cloned_info = copy.deepcopy(info, memo)
                cloned_info._bind_owner(dup, var_name)
                dup._var_info[var_name] = cloned_info
        finally:
            dup._syncing = False
        return dup

    # ------------------------------------------------------------------
    # Clean Typed API
    # ------------------------------------------------------------------

    def get_var_info(self, name: str) -> VarCompileInfo:
        """Return the structured `VarCompileInfo` for `name` (creating one if absent)."""
        return self._ensure_info(name)

    def clear_var_meta(self, name: str) -> None:
        """
        Clear all collection and compile-time metadata associated with variable `name`.
        Matches `FunctionDesugaringPass._clear_var_meta` plus `__iter_kind__` and `__was_float__`.
        """
        prev = self._syncing
        self._syncing = True
        try:
            super().pop(name, None)
            for prefix, _, _ in _MAGIC_PREFIX_SPEC:
                super().pop(f"{prefix}{name}", None)
            info = self._var_info.get(name)
            if info is not None:
                info.reset()
        finally:
            self._syncing = prev

    def set_collection(self, name: str, val: Any) -> None:
        """Set the compile-time known collection value for `name`."""
        if val is None:
            prev = self._syncing
            self._syncing = True
            try:
                super().pop(name, None)
                info = self._var_info.get(name)
                if info is not None:
                    info._set_raw("collection_value", None)
                    info._set_raw("has_collection", False)
            finally:
                self._syncing = prev
        else:
            self[name] = val

    def get_collection(self, name: str, default: Any = None) -> Any:
        """Return the compile-time known collection for `name`, or `default` if absent."""
        info = self._var_info.get(name)
        if info is not None and info.has_collection:
            return info.collection_value
        return super().get(name, default)

    def has_collection(self, name: str) -> bool:
        """Return True if `name` currently holds a known collection."""
        info = self._var_info.get(name)
        return bool(info is not None and info.has_collection)

    def set_exact_str(self, name: str, s: Optional[str]) -> None:
        """Set or clear the exact float/decimal string representation for `name`."""
        key = f"__exact_str__{name}"
        if s is None:
            self.pop(key, None)
        else:
            self[key] = s

    def get_exact_str(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Get the exact float/decimal string representation for `name`."""
        info = self._var_info.get(name)
        if info is not None and info.exact_float_str is not None:
            return info.exact_float_str
        return default

    def set_pwd_archetype(self, name: str, archetype: Optional[str]) -> None:
        """Set or clear the password archetype tag for `name`."""
        key = f"__pwd_archetype__{name}"
        if archetype is None:
            self.pop(key, None)
        else:
            self[key] = archetype

    def get_pwd_archetype(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Get the password archetype tag for `name`."""
        info = self._var_info.get(name)
        if info is not None and info.pwd_archetype is not None:
            return info.pwd_archetype
        return default

    def set_iter_kind(self, name: str, kind: Optional[str]) -> None:
        """Set or clear the iterator kind tag for `name`."""
        key = f"__iter_kind__{name}"
        if kind is None:
            self.pop(key, None)
        else:
            self[key] = kind

    def get_iter_kind(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Get the iterator kind tag for `name`."""
        info = self._var_info.get(name)
        if info is not None and info.iter_kind is not None:
            return info.iter_kind
        return default

    def set_struct_time(
        self,
        name: str,
        tup: Optional[Tuple[Any, ...]] = None,
        call: Any = None,
        active: bool = True,
        ts_expr: Any = None,
    ) -> None:
        """Set `struct_time` metadata for `name`."""
        if not active:
            self.pop(f"__struct_time__{name}", None)
            self.pop(f"__struct_time_tuple__{name}", None)
            self.pop(f"__struct_time_call__{name}", None)
            self.pop(f"__struct_time_ts_expr__{name}", None)
            return

        self[f"__struct_time__{name}"] = True
        if tup is not None:
            self[f"__struct_time_tuple__{name}"] = tup
        else:
            self.pop(f"__struct_time_tuple__{name}", None)

        if call is not None:
            self[f"__struct_time_call__{name}"] = call
        else:
            self.pop(f"__struct_time_call__{name}", None)

        if ts_expr is not None:
            self[f"__struct_time_ts_expr__{name}"] = ts_expr

    def get_struct_time_tuple(self, name: str) -> Optional[Tuple[Any, ...]]:
        """Return the 9-tuple of struct_time fields for `name`, if known."""
        info = self._var_info.get(name)
        return info.struct_time_tuple if info is not None else None

    def get_struct_time_call(self, name: str) -> Any:
        """Return the AST `FunctionCall` that produced the `struct_time` for `name`, if known."""
        info = self._var_info.get(name)
        return info.struct_time_call if info is not None else None

    def set_sched_event(self, name: str, ev_id: Optional[int]) -> None:
        """Set or clear the scheduler event ID for `name`."""
        key = f"__sched_ev__{name}"
        if ev_id is None:
            self.pop(key, None)
        else:
            self[key] = ev_id

    def get_sched_event(self, name: str, default: Optional[int] = None) -> Optional[int]:
        """Return the scheduler event ID for `name`, or `default` if absent."""
        info = self._var_info.get(name)
        if info is not None and info.sched_event_id is not None:
            return info.sched_event_id
        return default

    def clone(self) -> "KnownCollectionsProxy":
        """Return an isolated deep copy of this `KnownCollectionsProxy`."""
        return copy.deepcopy(self)


class DesugarContext:
    """
    High-level desugaring context wrapping a `KnownCollectionsProxy` (`known_cols`)
    and exposing both the typed variable metadata API and dict-compatible operations.
    """

    def __init__(
        self,
        known_cols: Optional[Union[KnownCollectionsProxy, Mapping[str, Any]]] = None,
    ) -> None:
        if isinstance(known_cols, KnownCollectionsProxy):
            self.known_cols: KnownCollectionsProxy = known_cols
        else:
            self.known_cols = KnownCollectionsProxy(known_cols)

    # ------------------------------------------------------------------
    # Typed API delegation
    # ------------------------------------------------------------------

    def get_var_info(self, name: str) -> VarCompileInfo:
        return self.known_cols.get_var_info(name)

    def clear_var_meta(self, name: str) -> None:
        self.known_cols.clear_var_meta(name)

    def set_collection(self, name: str, val: Any) -> None:
        self.known_cols.set_collection(name, val)

    def get_collection(self, name: str, default: Any = None) -> Any:
        return self.known_cols.get_collection(name, default=default)

    def has_collection(self, name: str) -> bool:
        return self.known_cols.has_collection(name)

    def set_exact_str(self, name: str, s: Optional[str]) -> None:
        self.known_cols.set_exact_str(name, s)

    def get_exact_str(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.known_cols.get_exact_str(name, default=default)

    def set_pwd_archetype(self, name: str, archetype: Optional[str]) -> None:
        self.known_cols.set_pwd_archetype(name, archetype)

    def get_pwd_archetype(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.known_cols.get_pwd_archetype(name, default=default)

    def set_iter_kind(self, name: str, kind: Optional[str]) -> None:
        self.known_cols.set_iter_kind(name, kind)

    def get_iter_kind(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self.known_cols.get_iter_kind(name, default=default)

    def set_struct_time(
        self,
        name: str,
        tup: Optional[Tuple[Any, ...]] = None,
        call: Any = None,
        active: bool = True,
        ts_expr: Any = None,
    ) -> None:
        self.known_cols.set_struct_time(name, tup=tup, call=call, active=active, ts_expr=ts_expr)

    def get_struct_time_tuple(self, name: str) -> Optional[Tuple[Any, ...]]:
        return self.known_cols.get_struct_time_tuple(name)

    def get_struct_time_call(self, name: str) -> Any:
        return self.known_cols.get_struct_time_call(name)

    def set_sched_event(self, name: str, ev_id: Optional[int]) -> None:
        self.known_cols.set_sched_event(name, ev_id)

    def get_sched_event(self, name: str, default: Optional[int] = None) -> Optional[int]:
        return self.known_cols.get_sched_event(name, default=default)

    def clone(self) -> "DesugarContext":
        return DesugarContext(self.known_cols.clone())

    # ------------------------------------------------------------------
    # Dict-protocol delegation
    # ------------------------------------------------------------------

    def __getitem__(self, key: str) -> Any:
        return self.known_cols[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.known_cols[key] = value

    def __delitem__(self, key: str) -> None:
        del self.known_cols[key]

    def __contains__(self, key: object) -> bool:
        return key in self.known_cols

    def __len__(self) -> int:
        return len(self.known_cols)

    def __iter__(self) -> Iterator[str]:
        return iter(self.known_cols)

    def get(self, key: str, default: Any = None) -> Any:
        return self.known_cols.get(key, default)

    def pop(self, key: str, *args: Any) -> Any:
        return self.known_cols.pop(key, *args)

    def keys(self):
        return self.known_cols.keys()

    def values(self):
        return self.known_cols.values()

    def items(self):
        return self.known_cols.items()

    def clear(self) -> None:
        self.known_cols.clear()

    def __deepcopy__(self, memo: Dict[int, Any]) -> "DesugarContext":
        dup = DesugarContext(copy.deepcopy(self.known_cols, memo))
        memo[id(self)] = dup
        return dup


__all__ = [
    "VarCompileInfo",
    "KnownCollectionsProxy",
    "DesugarContext",
]
