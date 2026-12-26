# tensorlang/core/debug_info.py
import sys
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
from typing import Dict, List, Any, Set
from tensorlang.ast import *
from dataclasses import dataclass, field
from collections import defaultdict

@dataclass
class DebugInfo:
    """Информация для отладки"""
    # Переменные
    variables: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    
    # Узлы AST
    ast_nodes: List[Dict[str, Any]] = field(default_factory=list)
    
    # Статистика
    stats: Dict[str, int] = field(default_factory=lambda: {
        'total_statements': 0,
        'print_statements': 0,
        'assignments': 0,
        'if_statements': 0,
        'while_statements': 0,
        'for_statements': 0,
        'expressions': 0,
        'conditions': 0,
        'imports': 0,
        'module_calls': 0
    })
    
    # Ошибки и предупреждения
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    
    # Связи между узлами (для графа)
    relations: List[tuple] = field(default_factory=list)
    
    def add_variable(self, name: str, var_type: str, line_num: int, 
                     size: int = 1, initial_value: Any = None):
        """Добавление информации о переменной"""
        self.variables[name] = {
            'type': var_type,
            'declared_at': line_num,
            'size': size,
            'initial_value': initial_value,
            'assigned_values': [],
            'access_count': 0
        }
    
    def add_array(self, name: str, length: int, elem_type: str, line_num: int):
        """Добавление информации о массиве"""
        self.variables[name] = {
            'type': 'array',
            'length': length,
            'element_type': elem_type,
            'declared_at': line_num,
            'access_count': 0
        }
    
    def record_assignment(self, var_name: str, value: Any, line_num: int):
        """Запись присваивания значения переменной"""
        if var_name in self.variables:
            self.variables[var_name]['assigned_values'].append({
                'value': value,
                'line': line_num
            })
            self.stats['assignments'] += 1
    
    def record_access(self, var_name: str):
        """Запись обращения к переменной"""
        if var_name in self.variables:
            self.variables[var_name]['access_count'] += 1
    
    def add_ast_node(self, node_type: str, details: Dict[str, Any], 
                     line_num: int, parent: int = None) -> int:
        """Добавление узла AST в дерево отладки"""
        node_id = len(self.ast_nodes)
        node_info = {
            'id': node_id,
            'type': node_type,
            'line': line_num,
            'details': details,
            'children': []
        }
        self.ast_nodes.append(node_info)
        
        if parent:
            self.relations.append((parent, node_id))
        
        return node_id
    
    def print_debug_info(self):
        """Вывод отладочной информации"""
        try:
            print("\n" + "="*60)
            print("📊 ОТЛАДОЧНАЯ ИНФОРМАЦИЯ КОМПИЛЯЦИИ")
            print("="*60)
        except UnicodeEncodeError:
            print("\n" + "="*60)
            print("[DEBUG] Compilation Info")
            print("="*60)
        
        # Статистика
        print("\n📈 СТАТИСТИКА:")
        for key, value in self.stats.items():
            print(f"  {key.replace('_', ' ').title()}: {value}")
        
        # Переменные
        if self.variables:
            print("\n🔧 ПЕРЕМЕННЫЕ:")
            for name, info in self.variables.items():
                if info['type'] == 'array':
                    print(f"  📦 {name} (array[{info['length']}] of {info['element_type']})")
                else:
                    var_type_symbol = "🔢" if info['type'] == 'number' else "📝" if info['type'] == 'string' else "❓"
                    print(f"  {var_type_symbol} {name} ({info['type']})")
                    print(f"      Объявлена в строке: {info['declared_at']}")
                    if info.get('assigned_values'):
                        print(f"      Присвоенные значения:")
                        for assign in info['assigned_values']:
                            val = assign['value']
                            if isinstance(val, (int, str)):
                                print(f"        line {assign['line']}: {val}")
                            else:
                                print(f"        line {assign['line']}: {type(val).__name__}")
        
        # Предупреждения
        if self.warnings:
            print("\n⚠️ ПРЕДУПРЕЖДЕНИЯ:")
            for warning in self.warnings:
                print(f"  - {warning}")
        
        # Ошибки
        if self.errors:
            print("\n❌ ОШИБКИ:")
            for error in self.errors:
                print(f"  - {error}")
        
        print("\n" + "="*60)
