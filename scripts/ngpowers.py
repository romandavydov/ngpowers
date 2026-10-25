#!/usr/bin/env python3
"""
ngpowers.py - Enables `python -m ngpowers <command> [args...]` execution globally,
even when the Python user Scripts directory is not on the system PATH.
"""

from ngpowers_cli import main

if __name__ == "__main__":
    main()
