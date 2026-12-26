# tests/unit/test_types_and_context.py
import copy
import pytest

from tensorlang.semantics.types import (
    ARRAY_TYPE,
    BOOL_TYPE,
    CHAR_TYPE,
    COMPLEX_TYPE,
    DICT_TYPE,
    FLOAT_TYPE,
    FROZENSET_TYPE,
    FUNCTION_TYPE,
    INT_TYPE,
    NONE_TYPE,
    RANGE_TYPE,
    SET_TYPE,
    STR_PTR_TYPE,
    STRING_TYPE,
    TUPLE_TYPE,
    UNKNOWN_TYPE,
    TensorType,
    TypeKind,
)
from tensorlang.semantics.desugar_pkg import (
    DesugarContext,
    KnownCollectionsProxy,
    VarCompileInfo,
)


class TestTensorType:
    def test_primitive_from_legacy_and_predicates(self):
        t_num = TensorType.from_legacy("number")
        t_int = TensorType.from_legacy("int")
        assert t_num == t_int == INT_TYPE
        assert t_num.kind == TypeKind.INT
        assert t_num.is_int is True
        assert t_num.is_numeric is True
        assert t_num.is_float is False
        assert t_num.is_bool is False
        assert t_num.is_string is False
        assert t_num.is_collection is False
        assert t_num.is_sequence is False
        assert t_num.is_object is False
        assert t_num.to_legacy() == "number"
        assert t_num.to_legacy(prefer_number=False) == "int"
        assert t_num.to_codegen_type() == "int"

        t_flt = TensorType.from_legacy("float")
        assert t_flt == FLOAT_TYPE
        assert t_flt.is_float is True
        assert t_flt.is_numeric is True
        assert t_flt.is_int is False
        assert t_flt.to_legacy() == "float"
        assert t_flt.to_codegen_type() == "float"

        t_bool = TensorType.from_legacy("bool")
        assert t_bool == BOOL_TYPE
        assert t_bool.is_bool is True
        assert t_bool.is_numeric is False
        assert t_bool.to_legacy() == "bool"
        assert t_bool.to_codegen_type() == "bool"

        t_char = TensorType.from_legacy("char")
        assert t_char == CHAR_TYPE
        assert t_char.kind == TypeKind.CHAR
        assert t_char.to_legacy() == "char"
        assert t_char.to_codegen_type() == "char"

        t_cplx = TensorType.from_legacy("complex")
        assert t_cplx == COMPLEX_TYPE
        assert t_cplx.is_numeric is True
        assert t_cplx.to_legacy() == "complex"
        assert t_cplx.to_codegen_type() == "complex"

        t_rng = TensorType.from_legacy("range")
        assert t_rng == RANGE_TYPE
        assert t_rng.is_sequence is True
        assert t_rng.is_collection is False
        assert t_rng.to_legacy() == "range"
        assert t_rng.to_codegen_type() == "range"

    def test_string_and_str_ptr(self):
        t_str = TensorType.from_legacy("string")
        t_ptr = TensorType.from_legacy("str_ptr")

        assert t_str == STRING_TYPE
        assert t_str.kind == TypeKind.STRING
        assert t_str.is_string is True
        assert t_str.is_pointer is False
        assert t_str.is_sequence is True
        assert t_str.is_collection is False
        assert t_str.to_legacy() == "string"
        assert t_str.to_codegen_type() == "string"

        assert t_ptr == STR_PTR_TYPE
        assert t_ptr.kind == TypeKind.STRING
        assert t_ptr.is_string is True
        assert t_ptr.is_pointer is True
        assert t_ptr.is_sequence is True
        assert t_ptr.to_legacy() == "str_ptr"
        assert t_ptr.to_codegen_type() == "str_ptr"

    def test_unknown_and_none(self):
        for raw in (None, "", "   ", "unknown", "UNKNOWN"):
            t = TensorType.from_legacy(raw)
            assert t == UNKNOWN_TYPE
            assert t.kind == TypeKind.UNKNOWN
            assert t.to_legacy() == "unknown"
            assert t.to_codegen_type() == "unknown"

        t_none = TensorType.from_legacy("none")
        assert t_none == NONE_TYPE
        assert t_none.kind == TypeKind.NONE
        assert t_none.to_legacy() == "none"
        assert t_none.to_codegen_type() == "none"

    def test_collection_types_and_nested(self):
        t_arr = TensorType.from_legacy("array")
        assert t_arr == ARRAY_TYPE
        assert t_arr.is_collection is True
        assert t_arr.is_sequence is True
        assert t_arr.elem_type is None
        assert t_arr.to_legacy() == "array"

        t_arr_str = TensorType.from_legacy("array:string")
        assert t_arr_str.kind == TypeKind.ARRAY
        assert t_arr_str.elem_type == STRING_TYPE
        assert t_arr_str.is_collection is True
        assert t_arr_str.is_sequence is True
        assert t_arr_str.to_legacy() == "array:string"
        assert t_arr_str.to_codegen_type() == "array:string"

        t_tup_num = TensorType.from_legacy("tuple:number")
        assert t_tup_num.kind == TypeKind.TUPLE
        assert t_tup_num.elem_type == INT_TYPE
        assert t_tup_num.is_collection is True
        assert t_tup_num.is_sequence is True
        assert t_tup_num.to_legacy() == "tuple:number"
        assert t_tup_num.to_legacy(prefer_number=False) == "tuple:int"
        assert t_tup_num.to_codegen_type() == "tuple:int"

        t_set_str = TensorType.from_legacy("set:string")
        assert t_set_str.kind == TypeKind.SET
        assert t_set_str.elem_type == STRING_TYPE
        assert t_set_str.is_collection is True
        assert t_set_str.is_sequence is False
        assert t_set_str.to_legacy() == "set:string"

        t_fset = TensorType.from_legacy("frozenset:number")
        assert t_fset.kind == TypeKind.FROZENSET
        assert t_fset.elem_type == INT_TYPE
        assert t_fset.is_collection is True
        assert t_fset.is_sequence is False
        assert t_fset.to_legacy() == "frozenset:number"
        assert t_fset.to_codegen_type() == "frozenset:int"

        t_dict_flt = TensorType.from_legacy("dict:float")
        assert t_dict_flt.kind == TypeKind.DICT
        assert t_dict_flt.elem_type == FLOAT_TYPE
        assert t_dict_flt.key_type is None
        assert t_dict_flt.is_collection is True
        assert t_dict_flt.is_sequence is False
        assert t_dict_flt.to_legacy() == "dict:float"
        assert t_dict_flt.to_codegen_type() == "dict:float"

        t_dict_kv = TensorType.from_legacy("dict:string:number")
        assert t_dict_kv.kind == TypeKind.DICT
        assert t_dict_kv.key_type == STRING_TYPE
        assert t_dict_kv.elem_type == INT_TYPE
        assert t_dict_kv.to_legacy() == "dict:string:number"
        assert t_dict_kv.to_codegen_type() == "dict:string:int"

        # Nested collection: array of objects and array of arrays
        t_arr_obj = TensorType.from_legacy("array:object:Person")
        assert t_arr_obj.kind == TypeKind.ARRAY
        assert t_arr_obj.elem_type == TensorType(TypeKind.OBJECT, class_name="Person")
        assert t_arr_obj.elem_type.is_object is True
        assert t_arr_obj.to_legacy() == "array:object:Person"

        t_nested_arr = TensorType.from_legacy("array:tuple:number")
        assert t_nested_arr.kind == TypeKind.ARRAY
        assert t_nested_arr.elem_type == TensorType(TypeKind.TUPLE, elem_type=INT_TYPE)
        assert t_nested_arr.to_legacy() == "array:tuple:number"
        assert t_nested_arr.to_codegen_type() == "array:tuple:int"

    def test_object_class_and_function_types(self):
        t_obj = TensorType.from_legacy("object:Person")
        assert t_obj.kind == TypeKind.OBJECT
        assert t_obj.class_name == "Person"
        assert t_obj.is_object is True
        assert t_obj.to_legacy() == "object:Person"
        assert t_obj.to_codegen_type() == "object:Person"

        t_cls = TensorType.from_legacy("class:Person")
        assert t_cls.kind == TypeKind.CLASS
        assert t_cls.class_name == "Person"
        assert t_cls.is_class is True
        assert t_cls.to_legacy() == "class:Person"
        assert t_cls.to_codegen_type() == "class:Person"

        t_fn = TensorType.from_legacy("function")
        assert t_fn == FUNCTION_TYPE
        assert t_fn.is_function is True
        assert t_fn.to_legacy() == "function"

        # Passing an existing TensorType to from_legacy is idempotent
        assert TensorType.from_legacy(t_obj) is t_obj


class TestKnownCollectionsProxyAndContext:
    def test_typed_api_and_legacy_magic_key_sync(self):
        proxy = KnownCollectionsProxy()

        # 1. Collection storage
        proxy.set_collection("nums", [10, 20, 30])
        assert "nums" in proxy
        assert proxy["nums"] == [10, 20, 30]
        assert proxy.get_collection("nums") == [10, 20, 30]
        info_nums = proxy.get_var_info("nums")
        assert info_nums.has_collection is True
        assert info_nums.collection_value == [10, 20, 30]

        # 2. Exact float string (set via typed API -> read via legacy dict key)
        proxy.set_exact_str("pi", "3.14150")
        assert "__exact_str__pi" in proxy
        assert proxy["__exact_str__pi"] == "3.14150"
        assert proxy.get("__exact_str__pi") == "3.14150"
        assert proxy.get_exact_str("pi") == "3.14150"
        assert proxy.get_var_info("pi").exact_float_str == "3.14150"

        # 3. Iterator kind (set via legacy dict key -> read via typed API)
        proxy["__iter_kind__it"] = "list_iterator"
        assert proxy.get_iter_kind("it") == "list_iterator"
        assert proxy.get_var_info("it").iter_kind == "list_iterator"
        assert proxy.get("__iter_kind__it") == "list_iterator"

        # 4. Password archetype
        proxy["__pwd_archetype__pw"] = "strong_hex"
        assert proxy.get_pwd_archetype("pw") == "strong_hex"
        assert proxy.get_var_info("pw").pwd_archetype == "strong_hex"

        # 5. struct_time metadata
        st_tup = (2025, 5, 20, 12, 30, 0, 1, 140, 0)
        st_call = {"fn": "localtime"}
        proxy.set_struct_time("t_var", tup=st_tup, call=st_call)
        assert proxy["__struct_time__t_var"] is True
        assert proxy["__struct_time_tuple__t_var"] == st_tup
        assert proxy["__struct_time_call__t_var"] == st_call
        t_info = proxy.get_var_info("t_var")
        assert t_info.is_struct_time is True
        assert t_info.struct_time_tuple == st_tup
        assert t_info.struct_time_call == st_call

        # 6. Scheduler event ID
        proxy.set_sched_event("ev1", 42)
        assert proxy["__sched_ev__ev1"] == 42
        assert proxy.get_sched_event("ev1") == 42
        assert proxy.get_var_info("ev1").sched_event_id == 42

    def test_direct_var_compile_info_mutation_syncs_to_dict(self):
        proxy = KnownCollectionsProxy()
        info = proxy.get_var_info("v")
        info.exact_float_str = "0.500"
        info.iter_kind = "tuple_iterator"
        info.sched_event_id = 9
        info.is_struct_time = True
        info.collection_value = {"__dict__": True, "pairs": [("a", 1)]}

        assert proxy["__exact_str__v"] == "0.500"
        assert proxy["__iter_kind__v"] == "tuple_iterator"
        assert proxy["__sched_ev__v"] == 9
        assert proxy["__struct_time__v"] is True
        assert info.has_collection is True
        assert proxy["v"] == {"__dict__": True, "pairs": [("a", 1)]}

        # Popping legacy keys updates VarCompileInfo immediately
        assert proxy.pop("__exact_str__v") == "0.500"
        assert info.exact_float_str is None
        assert proxy.pop("v") == {"__dict__": True, "pairs": [("a", 1)]}
        assert info.has_collection is False
        assert info.collection_value is None

    def test_clear_var_meta_removes_all_associated_keys(self):
        proxy = KnownCollectionsProxy()
        proxy["x"] = [1, 2, 3]
        proxy["__exact_str__x"] = "1.23"
        proxy["__pwd_archetype__x"] = "alnum"
        proxy["__struct_time__x"] = True
        proxy["__struct_time_tuple__x"] = (2025, 1, 1, 0, 0, 0, 2, 1, 0)
        proxy["__struct_time_call__x"] = "call_node"
        proxy["__sched_ev__x"] = 7
        proxy["__iter_kind__x"] = "range_iterator"
        proxy["__num__x"] = 123
        proxy["__str__x"] = "hello"
        proxy["__is_timestamp__x"] = True

        # Keep another variable untouched
        proxy["y"] = [99]
        proxy["__exact_str__y"] = "99.0"

        info_x = proxy.get_var_info("x")
        proxy.clear_var_meta("x")

        assert "x" not in proxy
        assert "__exact_str__x" not in proxy
        assert "__pwd_archetype__x" not in proxy
        assert "__struct_time__x" not in proxy
        assert "__struct_time_tuple__x" not in proxy
        assert "__struct_time_call__x" not in proxy
        assert "__sched_ev__x" not in proxy
        assert "__iter_kind__x" not in proxy
        assert "__num__x" not in proxy
        assert "__str__x" not in proxy
        assert "__is_timestamp__x" not in proxy
        assert info_x.is_empty() is True

        # Variable `y` remains intact
        assert proxy["y"] == [99]
        assert proxy.get_exact_str("y") == "99.0"

    def test_deepcopy_and_clone_isolation(self):
        proxy = KnownCollectionsProxy()
        proxy.set_collection("items", [1, 2, 3])
        proxy.set_exact_str("items", "1.00")
        proxy.set_iter_kind("items", "list_iterator")

        cloned = copy.deepcopy(proxy)
        assert isinstance(cloned, KnownCollectionsProxy)
        assert cloned["items"] == [1, 2, 3]
        assert cloned.get_exact_str("items") == "1.00"
        assert cloned.get_iter_kind("items") == "list_iterator"

        # Mutate cloned collection and metadata; original must not change
        cloned["items"].append(4)
        cloned.set_exact_str("items", "2.00")
        cloned.clear_var_meta("items")

        assert proxy.get_collection("items") == [1, 2, 3]
        assert proxy.get_exact_str("items") == "1.00"
        assert proxy.get_iter_kind("items") == "list_iterator"
        assert "items" not in cloned

    def test_desugar_context_wrapper(self):
        ctx = DesugarContext({"a": [10, 20], "__exact_str__f": "4.50"})
        assert ctx.has_collection("a") is True
        assert ctx.get_collection("a") == [10, 20]
        assert ctx.get_exact_str("f") == "4.50"

        ctx.set_iter_kind("it", "set_iterator")
        assert ctx["__iter_kind__it"] == "set_iterator"

        ctx_copy = ctx.clone()
        ctx_copy.clear_var_meta("a")
        assert ctx.has_collection("a") is True
        assert ctx_copy.has_collection("a") is False
