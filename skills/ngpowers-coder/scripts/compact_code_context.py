#!/usr/bin/env python3
"""
compact_code_context.py - AST Code Summarizer for Token Savings.
Strips internal function implementations, retaining exported structs, interfaces, types, and function signatures.
"""

import os
import sys
import json
import argparse


def _bootstrap_ngpowers():
    for start in (
        os.environ.get("FRAMEWORK_ROOT", ""),
        os.path.realpath(__file__),
        os.path.abspath(__file__),
        os.getcwd(),
    ):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in (
                "scripts",
                os.path.join(".ngpowers", "scripts"),
                os.path.join(".agents", "scripts"),
            ):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths

                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)


_bootstrap_ngpowers()


def compact_code_content(file_path):
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}"}

    ext = os.path.splitext(file_path)[1].lower()
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()

    compacted_lines = []

    if ext == ".go":
        for line in lines:
            line_str = line.strip()
            if line_str.startswith(("package ", "import ", "//", "/*", "*", "type ", "var ", "const ")):
                compacted_lines.append(line)
                continue
            if line_str.startswith("func "):
                sig = line.split("{")[0].strip()
                compacted_lines.append(f"{sig} {{ ... }}\n")
                continue

    elif ext == ".py":
        for line in lines:
            line_str = line.strip()
            if line_str.startswith(("import ", "from ", "#", "class ", "def ", "@", '"""', "'''")):
                if line_str.startswith("def "):
                    sig = line.split(":")[0].strip()
                    compacted_lines.append(f"{sig}: ...\n")
                else:
                    compacted_lines.append(line)
                continue

    elif ext in (".ts", ".js", ".tsx", ".jsx"):
        for line in lines:
            line_str = line.strip()
            if line_str.startswith(
                ("import ", "export type", "export interface", "export class", "export const", "interface ", "type ", "//", "/*", "*")
            ):
                if "function" in line_str or "=>" in line_str:
                    sig = line.split("{")[0].strip()
                    compacted_lines.append(f"{sig} {{ ... }}\n")
                else:
                    compacted_lines.append(line)
                continue

    elif ext == ".rs":
        try:
            from repo_skeletonizer import RustSkeletonizer

            skel = RustSkeletonizer.skeletonize("".join(lines))
            compacted_lines = [skel + "\n"] if skel else lines[:100]
        except Exception:
            for line in lines:
                line_str = line.strip()
                if line_str.startswith(("pub ", "struct ", "enum ", "trait ", "impl", "///", "//!")):
                    if "fn " in line_str and "{" in line_str:
                        sig = line.split("{")[0].strip()
                        compacted_lines.append(f"{sig} {{ ... }}\n")
                    else:
                        compacted_lines.append(f"{line.rstrip()}\n")

    elif ext == ".cs":
        try:
            from repo_skeletonizer import CSharpSkeletonizer

            skel = CSharpSkeletonizer.skeletonize("".join(lines))
            compacted_lines = [skel + "\n"] if skel else lines[:100]
        except Exception:
            for line in lines:
                line_str = line.strip()
                if line_str.startswith(("namespace ", "public ", "internal ", "protected ", "///", "[Indicator", "[DataContract")):
                    if "(" in line_str and "{" in line_str:
                        sig = line.split("{")[0].strip()
                        compacted_lines.append(f"{sig} {{ ... }}\n")
                    else:
                        compacted_lines.append(f"{line.rstrip()}\n")

    else:
        compacted_lines = lines[:100]

    original_text = "".join(lines)
    compact_text = "".join(compacted_lines)

    original_tokens = len(original_text) // 4
    compact_tokens = len(compact_text) // 4
    savings_pct = round((1 - len(compact_text) / max(len(original_text), 1)) * 100, 1)

    return {
        "status": "success",
        "file_path": file_path,
        "original_lines": len(lines),
        "compact_lines": len(compacted_lines),
        "original_tokens": original_tokens,
        "compact_tokens": compact_tokens,
        "savings_percentage": savings_pct,
        "compacted_code": compact_text,
    }


def main():
    parser = argparse.ArgumentParser(description="AST Code Summarizer for Token Savings.")
    parser.add_argument("--file", required=True, help="Target source code file path")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    res = compact_code_content(args.file)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("status") == "success":
            print(
                f"[OK] Compacted {res['file_path']} ({res['original_lines']} -> {res['compact_lines']} lines | {res['savings_percentage']}% token savings)\n"
            )
            print(res["compacted_code"])
        else:
            print(f"[!] {res.get('message')}")


if __name__ == "__main__":
    main()
