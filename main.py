#!/usr/bin/env python3
# main.py
import sys
from tensorlang.cli.runner import main

if __name__ == '__main__':
    if len(sys.argv) > 1:
        main()
    else:
        from tensorlang.web_preview import run_preview_server
        run_preview_server()