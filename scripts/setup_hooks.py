#!/usr/bin/env python3
import os
import sys
import importlib.util

# Add framework root and scripts directory to sys.path
script_dir = os.path.dirname(os.path.realpath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

from load_config import get_framework_root
framework_root = get_framework_root()

# Path to canonical setup_hooks implementation in ngpowers-bootstrap skill
skill_hooks_script = os.path.join(framework_root, "skills", "ngpowers-bootstrap", "scripts", "setup_hooks.py")

if os.path.exists(skill_hooks_script):
    spec = importlib.util.spec_from_file_location("setup_hooks_skill", skill_hooks_script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    install_git_hook = module.install_git_hook
    install_hooks_in_dir = getattr(module, "install_hooks_in_dir", None)
    main = getattr(module, "main", None)
else:
    def install_git_hook(git_dir):
        print(f"Error: Skill hooks script not found at {skill_hooks_script}", file=sys.stderr)
        return False

    def main():
        print(f"Error: Skill hooks script not found at {skill_hooks_script}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    if callable(main):
        main()
    else:
        print("Error: main function not found in target hook script.", file=sys.stderr)
        sys.exit(1)

