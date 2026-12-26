# tensorlang/runtime/linker.py
import re
from typing import Dict, List, Set
from .asm_repo import ASMRepository

class RuntimeLinker:
    """
    Resolves symbols and links assembly routines into the final output.
    Only includes routines that are actually referenced, minimizing binary size.
    """
    def __init__(self, repo: ASMRepository = None):
        self.repo = repo or ASMRepository.get_instance()
        # Explicit transitive dependencies if not automatically detected in code
        self.dependencies: Dict[str, List[str]] = {
            'os_write': ['len_string', 'find_free_cluster', 'write_fat_sectors', 'write_sector', 'read_sector', 'init_disk_params', 'load_fat', 'get_next_cluster', 'os_cat'],
            'os_cat': ['read_sector', 'load_fat', 'get_next_cluster', 'init_disk_params'],
            'os_files': ['read_sector', 'init_disk_params'],
            'os_size': ['read_sector', 'init_disk_params'],
            'os_rm': ['write_sector', 'read_sector', 'init_disk_params'],
            'os_touch': ['write_sector', 'read_sector', 'init_disk_params'],
            'os_exec': ['load_cp866_font', 'print_char', 'print_newline'],
            'check_ctrl_c': ['print_char', 'print_newline'],
            'time_now': ['format_time', 'bcd_to_ascii_store'],
            'read_string': ['print_char', 'print_newline', 'read_char'],
            'read_number': ['print_char', 'print_newline', 'read_char'],
            'net_init': ['net_data', 'net_send_frame', 'net_recv_frame', 'net_arp_gateway'],
            'net_ping': ['net_init', 'net_data', 'net_send_frame', 'net_recv_frame', 'net_calc_checksum', 'net_arp_gateway', 'net_dns_resolve', 'net_parse_ip_str', 'net_format_ip', 'print_string', 'print_string_no_newline', 'print_char', 'print_number', 'print_newline'],
            'net_resolve': ['net_init', 'net_data', 'net_send_frame', 'net_recv_frame', 'net_calc_checksum', 'net_arp_gateway', 'net_dns_resolve', 'net_parse_ip_str', 'net_format_ip'],
            'net_ip': ['net_get_ip', 'net_data', 'net_format_ip'],
            'net_mac': ['net_get_mac', 'net_data'],
            're_search_proc': ['re_match_proc'],
            're_find_proc': ['re_match_proc'],
            'cos': ['sin'],
            'randint': ['random'],
            'mouse': ['vga_flip'],
            'print_string_no_newline': ['print_string'],
        }

    def resolve_dependencies(self, symbols: Set[str]) -> Set[str]:
        """Transitively resolves all dependencies for the given set of symbols."""
        resolved: Set[str] = set(symbols)
        queue = list(symbols)

        while queue:
            sym = queue.pop()
            deps = list(self.dependencies.get(sym, []))

            # Automatically extract 'call <sym>' dependencies from the template itself
            template = self.repo.get_function(sym)
            if template:
                for line in template:
                    code = line.split(';')[0].strip()
                    for target in re.findall(r'\bcall\s+([a-zA-Z_][a-zA-Z0-9_]*)', code):
                        if target in self.repo.functions and target != sym:
                            deps.append(target)

            for dep in deps:
                if dep not in resolved:
                    resolved.add(dep)
                    queue.append(dep)

        return resolved

    def link(self, symbols: Set[str]) -> List[str]:
        """
        Gathers all required assembly templates for the requested symbols
        and returns them as a unified list of assembly lines.
        """
        all_symbols = self.resolve_dependencies(symbols)
        asm_lines = [
            "",
            "; ========== СТАНДАРТНЫЕ ФУНКЦИИ РАНТАЙМА ==========",
            ""
        ]

        for sym in sorted(all_symbols):
            template = self.repo.get_function(sym)
            if template:
                asm_lines.extend(template)
                asm_lines.append("")

        return asm_lines
