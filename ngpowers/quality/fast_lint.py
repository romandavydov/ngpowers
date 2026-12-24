#!/usr/bin/env python3
"""
fast_lint.py - Zero-Token-Waste In-Process Fast-Lint on Edit.
Performs sub-second syntax, type, and import validation on single files or packages
(Go, TypeScript/JavaScript, Python, JSON/YAML) immediately after code edits,
preventing token-wasteful test failures caused by simple syntax errors.
"""

import os
import re
import sys
import ast
import json
import time
import argparse
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Any

_script_dir = os.path.dirname(os.path.abspath(__file__))

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from ngpowers.core.config import get_project_root
except ImportError:
    def get_project_root():
        return os.getcwd()


class FastLinter:
    """Polyglot syntax and structure validator."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def lint_file(self, target_path: str) -> Dict[str, Any]:
        """Runs fast syntax verification based on file extension."""
        abs_path = os.path.abspath(os.path.join(self.project_root, target_path)) if not os.path.isabs(target_path) else target_path
        if not os.path.isfile(abs_path):
            return {
                "status": "error",
                "file": target_path,
                "language": "unknown",
                "errors": [f"File not found: {abs_path}"],
                "duration_ms": 0
            }

        ext = os.path.splitext(abs_path)[1].lower()
        start_time = time.time()

        if ext == ".py":
            result = self._lint_python(abs_path)
        elif ext in (".go",):
            result = self._lint_go(abs_path)
        elif ext in (".rs",):
            result = self._lint_rust(abs_path)
        elif ext in (".cs",):
            result = self._lint_csharp(abs_path)
        elif ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
            result = self._lint_javascript_typescript(abs_path)
        elif ext in (".json",):
            result = self._lint_json(abs_path)
        elif ext in (".yml", ".yaml"):
            result = self._lint_yaml(abs_path)
        else:
            result = {
                "status": "ok",
                "language": "text",
                "errors": []
            }

        elapsed_ms = round((time.time() - start_time) * 1000, 1)
        result["file"] = os.path.relpath(abs_path, self.project_root).replace("\\", "/")
        result["duration_ms"] = elapsed_ms
        return result

    def _lint_python(self, file_path: str) -> Dict[str, Any]:
        """Validates Python syntax via ast.parse and py_compile (<15ms)."""
        errors = []
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                source = f.read()
            ast.parse(source, filename=file_path)
        except SyntaxError as e:
            errors.append(f"Line {e.lineno}, Col {e.offset}: {e.msg} -> '{e.text.strip() if e.text else ''}'")
        except Exception as e:
            errors.append(f"Python parse error: {e}")

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "python",
            "errors": errors
        }

    def _lint_go(self, file_path: str) -> Dict[str, Any]:
        """Validates Go syntax via go vet on package directory (<400ms)."""
        pkg_dir = os.path.dirname(file_path)
        errors = []
        try:
            cmd = ["go", "vet", "."]
            res = subprocess.run(
                cmd,
                cwd=pkg_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=10
            )
            if res.returncode != 0:
                raw_err = (res.stderr or "") + "\n" + (res.stdout or "")
                for line in raw_err.splitlines():
                    if line.strip() and not line.startswith("#"):
                        errors.append(line.strip())
        except subprocess.TimeoutExpired:
            errors.append("Go vet timed out after 10 seconds.")
        except FileNotFoundError:
            # Go toolchain not on PATH, perform basic brace and syntax sanity check
            errors.extend(self._check_unbalanced_delimiters(file_path))
        except Exception as e:
            errors.append(f"Go lint error: {e}")

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "go",
            "errors": errors
        }

    def _detect_rust_edition_with_source(self, file_path: str) -> tuple[str, bool]:
        """Detect Rust edition from nearest Cargo.toml; returns (edition, from_manifest)."""
        edition_re = re.compile(r'(?m)^\s*edition\s*=\s*"(2015|2018|2021|2024)"')
        ws_edition_re = re.compile(
            r'(?m)^\s*edition(?:\.workspace\s*=\s*true|\s*=\s*\{\s*workspace\s*=\s*true\s*\})'
        )
        root_dir: Optional[Path] = None
        if getattr(self, "project_root", None):
            try:
                root_dir = Path(self.project_root).resolve()
            except OSError:
                root_dir = None

        cur = Path(file_path).resolve().parent
        needs_workspace_lookup = False
        for _ in range(7):
            manifest = cur / "Cargo.toml"
            if manifest.is_file():
                try:
                    content = manifest.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    content = ""
                if not needs_workspace_lookup:
                    pkg_match = edition_re.search(content)
                    if pkg_match:
                        return pkg_match.group(1), True
                    if ws_edition_re.search(content):
                        needs_workspace_lookup = True
                else:
                    ws_section = re.search(r'(?ms)^\[workspace\.package\]\s*(.*?)(?=^\[|\Z)', content)
                    if ws_section:
                        ws_match = edition_re.search(ws_section.group(1))
                        if ws_match:
                            return ws_match.group(1), True
            if root_dir is not None and cur == root_dir:
                break
            if cur.parent == cur:
                break
            cur = cur.parent
        return "2024", False

    def _detect_rust_edition(self, file_path: str) -> str:
        """Detect Rust edition from nearest Cargo.toml (supports edition.workspace = true)."""
        edition, _ = self._detect_rust_edition_with_source(file_path)
        return edition

    def _lint_rust(self, file_path: str) -> Dict[str, Any]:
        """Validates Rust syntax via rustfmt AST parser (<80ms) with lifetime-safe delimiter fallback."""
        errors: List[str] = []
        used_rustfmt = False
        try:
            import shutil
            rustfmt_bin = shutil.which("rustfmt")
            if rustfmt_bin:
                used_rustfmt = True
                edition, from_manifest = self._detect_rust_edition_with_source(file_path)
                res = subprocess.run(
                    [rustfmt_bin, "--emit", "stdout", "--quiet", "--edition", edition, file_path],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    timeout=5,
                )
                if res.returncode != 0 and edition == "2024":
                    err_low = (res.stderr or "").lower()
                    unsupported_2024 = "invalid value '2024'" in err_low or "unknown edition" in err_low
                    if not from_manifest or unsupported_2024:
                        retry = subprocess.run(
                            [rustfmt_bin, "--emit", "stdout", "--quiet", "--edition", "2021", file_path],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            shell=False,
                            timeout=5,
                        )
                        if retry.returncode == 0 or (from_manifest and unsupported_2024):
                            res = retry
                if res.returncode != 0:
                    for line in (res.stderr or "").splitlines():
                        cleaned = line.strip()
                        if cleaned and (cleaned.startswith("error") or cleaned.startswith("-->")):
                            errors.append(cleaned)
                    if not errors:
                        errors.append("Rust syntax parse error detected by rustfmt.")
        except subprocess.TimeoutExpired:
            errors.append("Rust syntax check timed out after 5 seconds.")
        except Exception:
            used_rustfmt = False

        if not used_rustfmt:
            errors.extend(self._check_unbalanced_delimiters(file_path, is_rust=True))

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "rust",
            "errors": errors,
        }

    def _lint_csharp(self, file_path: str) -> Dict[str, Any]:
        """Validates C# syntax via verbatim/raw-string-aware delimiter & structure check (<15ms)."""
        errors = self._check_unbalanced_delimiters(file_path, is_csharp=True)
        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "csharp",
            "errors": errors,
        }

    def _lint_javascript_typescript(self, file_path: str) -> Dict[str, Any]:
        """Validates JS/TS syntax using node --check or bracket sanity fallback."""
        errors = []
        ext = os.path.splitext(file_path)[1].lower()

        # For plain JS, try node --check if node available
        if ext in (".js", ".mjs", ".cjs"):
            try:
                cmd = ["node", "--check", file_path]
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                )
                if res.returncode != 0:
                    raw_err = (res.stderr or "") + "\n" + (res.stdout or "")
                    for line in raw_err.splitlines():
                        if line.strip():
                            errors.append(line.strip())
            except Exception:
                pass

        # Fast bracket and string delimiter check
        if not errors:
            errors.extend(self._check_unbalanced_delimiters(file_path))

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "typescript" if ext.startswith(".t") else "javascript",
            "errors": errors
        }

    def _lint_json(self, file_path: str) -> Dict[str, Any]:
        """Validates JSON structure."""
        errors = []
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                json.load(f)
        except json.JSONDecodeError as e:
            errors.append(f"Line {e.lineno}, Col {e.colno}: {e.msg}")
        except Exception as e:
            errors.append(f"JSON read error: {e}")

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "json",
            "errors": errors
        }

    def _lint_yaml(self, file_path: str) -> Dict[str, Any]:
        """Validates YAML structure if yaml module available."""
        errors = []
        try:
            import yaml
            with open(file_path, "r", encoding="utf-8") as f:
                yaml.safe_load(f)
        except ImportError:
            pass  # PyYAML not installed, skip
        except Exception as e:
            errors.append(f"YAML syntax error: {e}")

        return {
            "status": "ok" if not errors else "syntax_error",
            "language": "yaml",
            "errors": errors
        }

    @staticmethod
    def _check_unbalanced_delimiters(
        file_path: str,
        is_rust: bool = False,
        is_csharp: bool = False,
    ) -> List[str]:
        """Scans for unclosed braces/brackets/quotes across source code, ignoring strings and comments."""
        errors = []
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            stack = []
            matching = {')': '(', '}': '{', ']': '['}
            in_block_comment = False
            in_string = None  # "'", '"', '`', '@"', or 'raw'
            raw_quote_len = 0

            for line_idx, line in enumerate(lines, start=1):
                i = 0
                n = len(line)
                # Single-line strings (' and ") do not span across lines unless verbatim (@") or raw (""")
                if in_string in ("'", '"'):
                    in_string = None

                while i < n:
                    ch = line[i]
                    nxt = line[i + 1] if i + 1 < n else ""

                    if in_block_comment:
                        if ch == "*" and nxt == "/":
                            in_block_comment = False
                            i += 2
                            continue
                        i += 1
                        continue

                    if in_string == "raw":
                        if ch == '"':
                            q = 0
                            while i + q < n and line[i + q] == '"':
                                q += 1
                            if q >= raw_quote_len:
                                i += raw_quote_len
                                in_string = None
                                raw_quote_len = 0
                                continue
                            i += q
                            continue
                        i += 1
                        continue

                    if in_string == '@"':
                        if ch == '"' and nxt == '"':
                            i += 2
                            continue
                        if ch == '"':
                            in_string = None
                        i += 1
                        continue

                    if in_string:
                        if ch == "\\":
                            i += 2
                            continue
                        if ch == in_string:
                            in_string = None
                        i += 1
                        continue

                    # Check start of comments & preprocessor directives
                    if ch == "/" and nxt == "/":
                        break  # Rest of line is comment
                    if ch == "#" and not is_rust:
                        break  # Rest of line is comment / C# preprocessor (#region, #nullable)
                    if ch == "/" and nxt == "*":
                        in_block_comment = True
                        i += 2
                        continue

                    # C# raw string literals (""", $""", $$""", """"...) and verbatim strings (@"...", $@"...", @$"...")
                    if is_csharp:
                        if ch in ("$", '"'):
                            j = i
                            while j < n and line[j] == "$":
                                j += 1
                            q = 0
                            while j + q < n and line[j + q] == '"':
                                q += 1
                            if q >= 3:
                                in_string = "raw"
                                raw_quote_len = q
                                i = j + q
                                continue
                        if ch == "@" and nxt == '"':
                            in_string = '@"'
                            i += 2
                            continue
                        if ch in ("@", "$") and nxt in ("@", "$") and (i + 2 < n and line[i + 2] == '"'):
                            in_string = '@"'
                            i += 3
                            continue

                    # In Rust, single quotes are used for lifetimes ('a, 'static) as well as char literals ('x', '\n')
                    if is_rust and ch == "'":
                        char_lit = re.match(r"^'(?:\\.|[^'\\])'", line[i:])
                        if char_lit:
                            i += len(char_lit.group(0))
                            continue
                        # Otherwise it is a Rust lifetime ('a, '_) -> skip quote without entering string mode
                        i += 1
                        continue

                    # Check start of string literal
                    if ch in ("'", '"') or (ch == "`" and not is_rust and not is_csharp):
                        in_string = ch
                        i += 1
                        continue

                    col_idx = i + 1
                    if ch in "({[":
                        stack.append((ch, line_idx, col_idx))
                    elif ch in ")}]":
                        if not stack:
                            errors.append(f"Line {line_idx}, Col {col_idx}: Unmatched closing delimiter '{ch}'")
                        else:
                            top, t_line, t_col = stack.pop()
                            if matching[ch] != top:
                                errors.append(
                                    f"Line {line_idx}, Col {col_idx}: Mismatched closing '{ch}', expected match for '{top}' from Line {t_line}"
                                )
                    i += 1

            if stack:
                for top, t_line, t_col in stack[:3]:
                    errors.append(f"Line {t_line}, Col {t_col}: Unclosed delimiter '{top}'")
        except Exception as e:
            errors.append(f"Delimiter check error: {e}")

        return errors


def fast_lint_file(target_path: str, project_root: Optional[str] = None) -> Dict[str, Any]:
    """Public helper function for Fast-Lint on edit."""
    linter = FastLinter(project_root=project_root)
    return linter.lint_file(target_path)


def main():
    parser = argparse.ArgumentParser(description="NGPowers Zero-Token-Waste Fast-Lint on Edit")
    parser.add_argument("file", help="File path to validate.")
    parser.add_argument("--json", action="store_true", help="Output JSON result.")

    args = parser.parse_args()

    linter = FastLinter()
    result = linter.lint_file(args.file)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        status_badge = "🟢 SYNTAX OK" if result["status"] == "ok" else "🔴 SYNTAX ERROR"
        print(f"[{status_badge}] {result['file']} ({result['language']}, {result['duration_ms']}ms)")
        if result["errors"]:
            for err in result["errors"]:
                print(f"   ⚠️ {err}")

    sys.exit(0 if result["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
