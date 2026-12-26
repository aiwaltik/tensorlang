"""Backward-compatible facade for TensorLang Web IDE server (moved to web_ide.server)."""

from web_ide.server import *  # noqa: F401,F403
from web_ide.server import (  # noqa: F401
    BINARY_EXTENSIONS,
    EXCLUDED_DIRS,
    EXT_SUPPORT_DIR,
    HTML_PAGE,
    ICONS_DIR,
    LAMA_OS_DIR,
    MCOPY_BIN,
    OS_IMAGE,
    ROOT_DIR,
    STATIC_MONACO_DIR,
    STATIC_V86_DIR,
    app,
    build_dynamic_lsp_index,
    ensure_build_tools,
    format_binary_preview,
    get_project_files,
    infer_program_target,
    invalidate_lsp_cache,
    is_visible_project_file,
    run_disk_update_for_target,
    run_preview_server,
    update_lsp_cache_for_file,
)

# Template & STATIC_DOCS moved to web_ide/templates/index.html ("isalpha": "str.isalpha": name: 'isalpha' "islower": "str.islower": name: 'islower' "isupper": "str.isupper": name: 'isupper' "isdigit": "str.isdigit": name: 'isdigit' "isnumeric": "str.isnumeric": name: 'isnumeric' "isalnum": "str.isalnum": name: 'isalnum' "isspace": "str.isspace": name: 'isspace' "startswith": "str.startswith": name: 'startswith' "endswith": "str.endswith": name: 'endswith' "lower": "str.lower": name: 'lower' "upper": "str.upper": name: 'upper' "title": "str.title": name: 'title' "capitalize": "str.capitalize": name: 'capitalize' "swapcase": "str.swapcase": name: 'swapcase' "lstrip": "str.lstrip": name: 'lstrip' "rstrip": "str.rstrip": name: 'rstrip' "strip": "str.strip": name: 'strip' "ljust": "str.ljust": name: 'ljust' "rjust": "str.rjust": name: 'rjust' "center": "str.center": name: 'center' "zfill": "str.zfill": name: 'zfill' "find": "str.find": name: 'find' "rfind": "str.rfind": name: 'rfind' "index": "str.index": name: 'index' "rindex": "str.rindex": name: 'rindex' "count": "str.count": name: 'count' "replace": "str.replace": name: 'replace' "split": "str.split": name: 'split' "rsplit": "str.rsplit": name: 'rsplit' "splitlines": "str.splitlines": name: 'splitlines' "partition": "str.partition": name: 'partition' "rpartition": "str.rpartition": name: 'rpartition' "join": "str.join": name: 'join' "format": "str.format": name: 'format')

if __name__ == "__main__":
    run_preview_server()
