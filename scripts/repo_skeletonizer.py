#!/usr/bin/env python3
"""
repo_skeletonizer.py - AST Repomap & Symbol Skeletonizer for NGPowers.
Extracts high-level signatures, interfaces, type definitions, and DTOs from
Go, TypeScript/JavaScript, and Python source code without implementation bodies.
Significantly reduces token consumption and eliminates LLM hallucinations.
"""

import os
import sys
import re
import ast
import json
import argparse
from typing import List, Dict, Optional, Tuple, Any

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

try:
    from load_config import get_project_root, get_component_scope
except ImportError:
    def get_project_root():
        return os.getcwd()
    def get_component_scope(component_name, project_root=None):
        return [component_name]


# ----------------------------------------------------------------------
# Python AST Skeletonizer
# ----------------------------------------------------------------------

class PythonBodyTruncator(ast.NodeTransformer):
    """Replaces statement bodies in functions, methods, and async functions with `...` (Ellipsis)."""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._truncate_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._truncate_func(node)

    def _truncate_func(self, node: Any) -> ast.AST:
        docstring = ast.get_docstring(node)
        new_body = []
        if docstring:
            new_body.append(ast.Expr(value=ast.Constant(value=docstring)))
        new_body.append(ast.Expr(value=ast.Constant(value=Ellipsis)))
        node.body = new_body
        return node


class PythonSkeletonizer:
    @staticmethod
    def skeletonize(code: str) -> str:
        try:
            tree = ast.parse(code)
            transformer = PythonBodyTruncator()
            modified = transformer.visit(tree)
            ast.fix_missing_locations(modified)
            return ast.unparse(modified)
        except Exception:
            # Fallback line-based approach if file has syntax errors
            lines = []
            for line in code.splitlines():
                trimmed = line.strip()
                if (
                    trimmed.startswith("def ")
                    or trimmed.startswith("async def ")
                    or trimmed.startswith("class ")
                    or trimmed.startswith("@")
                    or trimmed.startswith("import ")
                    or trimmed.startswith("from ")
                ):
                    lines.append(line)
            return "\n".join(lines)


# ----------------------------------------------------------------------
# Go Skeletonizer
# ----------------------------------------------------------------------

class GoSkeletonizer:
    """Extracts package, imports, types (structs, interfaces), and func signatures from Go code."""

    FUNC_SIG_RE = re.compile(
        r"^(?P<indent>\s*)func\s*(?:\((?P<recv>[^)]+)\)\s*)?(?P<name>[A-Za-z0-9_]+)\s*(?P<params>\([^)]*\))\s*(?P<returns>[^{;]*?)\s*\{?",
        re.MULTILINE
    )

    @classmethod
    def skeletonize(cls, code: str) -> str:
        lines = code.splitlines()
        skeleton_lines: List[str] = []
        
        in_type_block = False
        in_import_block = False
        in_const_var_block = False
        in_func_sig = False
        in_func_body = False
        brace_depth = 0
        paren_depth = 0
        func_sig_buffer: List[str] = []
        doc_buffer: List[str] = []

        for line in lines:
            trimmed = line.strip()

            # Track doc comments when not inside bodies or multi-line signatures
            if not in_func_body and not in_func_sig and not in_type_block and not in_import_block and not in_const_var_block:
                if trimmed.startswith("//") or trimmed.startswith("/*"):
                    doc_buffer.append(line)
                    continue

            # Import block
            if not in_func_body and not in_func_sig and trimmed.startswith("import ("):
                in_import_block = True
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue
            if in_import_block:
                skeleton_lines.append(line)
                if trimmed == ")":
                    in_import_block = False
                continue

            # Single line import or package
            if not in_func_body and not in_func_sig and (trimmed.startswith("package ") or trimmed.startswith("import ")):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue

            # Const / Var block at package level
            if not in_func_body and not in_func_sig and (trimmed.startswith("const (") or trimmed.startswith("var (")):
                in_const_var_block = True
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue
            if in_const_var_block:
                skeleton_lines.append(line)
                if trimmed == ")":
                    in_const_var_block = False
                continue

            # Type definitions (struct, interface, aliases)
            if not in_func_body and not in_func_sig and trimmed.startswith("type ") and ("struct" in trimmed or "interface" in trimmed):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                if "{" in trimmed and not trimmed.endswith("}"):
                    in_type_block = True
                    brace_depth = trimmed.count("{") - trimmed.count("}")
                continue
            elif in_type_block:
                skeleton_lines.append(line)
                brace_depth += trimmed.count("{") - trimmed.count("}")
                if brace_depth <= 0:
                    in_type_block = False
                continue
            elif not in_func_body and not in_func_sig and trimmed.startswith("type "):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue

            # Multi-line function signature continuation
            if in_func_sig:
                func_sig_buffer.append(trimmed)
                paren_depth += trimmed.count("(") - trimmed.count(")")
                if paren_depth <= 0 and ("{" in trimmed or not trimmed.endswith(",")):
                    joined = " ".join(func_sig_buffer)
                    joined = re.sub(r"\(\s+", "(", joined)
                    joined = re.sub(r",\s*\)", ")", joined)
                    has_body = False
                    if joined.endswith("{"):
                        joined = joined[:-1].rstrip()
                        has_body = True
                    skeleton_lines.append(f"{joined} {{ ... }}")
                    in_func_sig = False
                    if has_body:
                        total_braces = sum(s.count("{") - s.count("}") for s in func_sig_buffer)
                        if total_braces > 0:
                            in_func_body = True
                            brace_depth = total_braces
                    func_sig_buffer.clear()
                continue

            # Function or Method definition start
            if not in_type_block and not in_func_body:
                trimmed_line = line.lstrip()
                if trimmed_line.startswith("func ") and "(" in trimmed_line:
                    skeleton_lines.extend(doc_buffer)
                    doc_buffer.clear()
                    paren_depth = trimmed_line.count("(") - trimmed_line.count(")")
                    if paren_depth > 0 and not trimmed_line.rstrip().endswith("{"):
                        in_func_sig = True
                        func_sig_buffer = [line.rstrip()]
                        continue
                    sig = line.rstrip()
                    has_body = False
                    if sig.endswith("{"):
                        sig = sig[:-1].rstrip()
                        has_body = True
                    skeleton_lines.append(f"{sig} {{ ... }}")
                    if has_body:
                        in_func_body = True
                        brace_depth = line.count("{") - line.count("}")
                        if brace_depth <= 0:
                            in_func_body = False
                    continue

            if in_func_body:
                brace_depth += line.count("{") - line.count("}")
                if brace_depth <= 0:
                    in_func_body = False
                continue

            doc_buffer.clear()

        return "\n".join(skeleton_lines).strip()


# ----------------------------------------------------------------------
# TypeScript / JavaScript Skeletonizer
# ----------------------------------------------------------------------

class TypeScriptSkeletonizer:
    """Extracts interfaces, types, classes, exported function/const signatures from TS/JS code."""

    @classmethod
    def skeletonize(cls, code: str) -> str:
        lines = code.splitlines()
        skeleton_lines: List[str] = []

        in_interface_block = False
        interface_brace_depth = 0

        in_class_block = False
        class_brace_depth = 0
        in_prop_type_block = False
        prop_brace_depth = 0

        in_func_sig = False
        sig_paren_depth = 0
        sig_buffer: List[str] = []
        sig_in_class = False

        in_func_body = False
        func_brace_depth = 0
        doc_buffer: List[str] = []

        for line in lines:
            trimmed = line.strip()

            # Collect JSDoc / TSDoc comments outside bodies and multi-line signatures
            if not in_func_body and not in_func_sig and not in_interface_block and not in_prop_type_block:
                if trimmed.startswith("//") or trimmed.startswith("/*") or trimmed.startswith("*"):
                    doc_buffer.append(line)
                    continue

            # Multi-line function or method signature continuation
            if in_func_sig:
                sig_buffer.append(trimmed)
                sig_paren_depth += trimmed.count("(") - trimmed.count(")")
                if sig_in_class:
                    class_brace_depth += trimmed.count("{") - trimmed.count("}")
                if sig_paren_depth <= 0 and ("{" in trimmed or trimmed.endswith(";")):
                    indent_prefix = re.match(r"^(\s*)", sig_buffer[0]).group(1)
                    joined = " ".join(s.strip() for s in sig_buffer)
                    joined = re.sub(r"\(\s+", "(", joined)
                    joined = re.sub(r",\s*\)", ")", joined)
                    has_body = False
                    if joined.endswith("{"):
                        joined = joined[:-1].rstrip()
                        has_body = True
                    if sig_in_class:
                        skeleton_lines.append(f"{indent_prefix}{joined};")
                    else:
                        skeleton_lines.append(f"{indent_prefix}{joined} {{ ... }}")
                    in_func_sig = False
                    if has_body:
                        total_braces = sum(s.count("{") - s.count("}") for s in sig_buffer)
                        if total_braces > 0:
                            in_func_body = True
                            func_brace_depth = total_braces
                    sig_buffer.clear()
                continue

            # Skip imports to save space, unless they re-export
            if not in_class_block and not in_func_body and (trimmed.startswith("export * from") or trimmed.startswith("export {")):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue

            # Interfaces, type aliases, enums
            if not in_class_block and not in_func_body and re.match(r"^(export\s+)?(interface|type|enum)\s+", trimmed):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                if "{" in trimmed and not trimmed.endswith("}"):
                    in_interface_block = True
                    interface_brace_depth = trimmed.count("{") - trimmed.count("}")
                continue

            if in_interface_block:
                skeleton_lines.append(line)
                interface_brace_depth += trimmed.count("{") - trimmed.count("}")
                if interface_brace_depth <= 0:
                    in_interface_block = False
                continue

            # Class declaration
            if not in_class_block and not in_func_body and re.match(r"^(export\s+)?(abstract\s+)?class\s+", trimmed):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                in_class_block = True
                class_brace_depth = trimmed.count("{") - trimmed.count("}")
                continue

            # Inside class
            if in_class_block:
                if in_func_body:
                    delta = trimmed.count("{") - trimmed.count("}")
                    func_brace_depth += delta
                    class_brace_depth += delta
                    if func_brace_depth <= 0:
                        in_func_body = False
                    continue

                if in_prop_type_block:
                    skeleton_lines.append(line)
                    delta = trimmed.count("{") - trimmed.count("}")
                    prop_brace_depth += delta
                    class_brace_depth += delta
                    if prop_brace_depth <= 0:
                        in_prop_type_block = False
                    continue

                delta = trimmed.count("{") - trimmed.count("}")
                class_brace_depth += delta

                if class_brace_depth <= 0 and (trimmed == "}" or trimmed.startswith("}")):
                    skeleton_lines.append(line)
                    in_class_block = False
                    doc_buffer.clear()
                    continue

                # Multi-line method signature inside class
                if "(" in trimmed and (trimmed.count("(") - trimmed.count(")") > 0) and not trimmed.endswith("{"):
                    skeleton_lines.extend(doc_buffer)
                    doc_buffer.clear()
                    in_func_sig = True
                    sig_in_class = True
                    sig_paren_depth = trimmed.count("(") - trimmed.count(")")
                    sig_buffer = [line.rstrip()]
                    continue

                # Object-typed property inside class (has '{' but no '(' method call)
                if "{" in trimmed and "(" not in trimmed and ":" in trimmed:
                    skeleton_lines.extend(doc_buffer)
                    doc_buffer.clear()
                    skeleton_lines.append(line)
                    if delta > 0:
                        in_prop_type_block = True
                        prop_brace_depth = delta
                    continue

                # Inside class: methods or constructor
                if "{" in trimmed:
                    skeleton_lines.extend(doc_buffer)
                    doc_buffer.clear()
                    sig = line.rstrip()
                    if sig.endswith("{"):
                        sig = sig[:-1].rstrip()
                    skeleton_lines.append(f"{sig};")
                    func_brace_depth = delta
                    if func_brace_depth > 0:
                        in_func_body = True
                    continue
                elif trimmed:
                    # Property / field declaration
                    skeleton_lines.extend(doc_buffer)
                    doc_buffer.clear()
                    skeleton_lines.append(line)
                    continue
                continue

            # Standalone exported or local functions (single-line or multi-line signature)
            if not in_func_body and re.match(r"^(export\s+)?(default\s+)?(async\s+)?function\b", trimmed):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                p_depth = trimmed.count("(") - trimmed.count(")")
                if p_depth > 0 or not ("{" in trimmed or trimmed.endswith(";")):
                    in_func_sig = True
                    sig_in_class = False
                    sig_paren_depth = p_depth
                    sig_buffer = [line.rstrip()]
                    continue
                sig = line.rstrip()
                if sig.endswith("{"):
                    sig = sig[:-1].rstrip()
                skeleton_lines.append(f"{sig} {{ ... }}")
                if "{" in trimmed and not trimmed.endswith("}"):
                    in_func_body = True
                    func_brace_depth = trimmed.count("{") - trimmed.count("}")
                continue

            # Standalone exported const/let signatures
            const_m = re.match(r"^export\s+(const|let|var)\s+([A-Za-z0-9_]+)\s*(:\s*[^=;]+)?", trimmed)
            if const_m and "=" in trimmed and ("=>" in trimmed or "(" in trimmed.split("=", 1)[1]):
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                typ = const_m.group(3) or ""
                skeleton_lines.append(f"export const {const_m.group(2)}{typ} = (...) => {{ ... }};")
                if "{" in trimmed and (trimmed.count("{") - trimmed.count("}") > 0):
                    in_func_body = True
                    func_brace_depth = trimmed.count("{") - trimmed.count("}")
                continue
            elif const_m:
                skeleton_lines.extend(doc_buffer)
                doc_buffer.clear()
                skeleton_lines.append(line)
                continue

            if in_func_body:
                func_brace_depth += trimmed.count("{") - trimmed.count("}")
                if func_brace_depth <= 0:
                    in_func_body = False
                continue

            doc_buffer.clear()

        return "\n".join(skeleton_lines).strip()


# ----------------------------------------------------------------------
# High-Level RepoSkeletonizer
# ----------------------------------------------------------------------

class RepoSkeletonizer:
    """Extracts and formats code skeletons across a project repository."""

    IGNORED_DIRS = {
        ".git", "node_modules", ".next", "dist", "build", "vendor",
        "__pycache__", ".ngpowers", ".agents", "scratch", ".turbo", "tests"
    }

    SUPPORTED_EXTENSIONS = {
        ".go": "go",
        ".py": "python",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".js": "javascript",
        ".jsx": "javascript",
    }

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def skeletonize_file(self, file_path: str) -> Optional[str]:
        """Skeletonizes a single file according to its programming language."""
        if not os.path.isfile(file_path):
            return None

        ext = os.path.splitext(file_path)[1].lower()
        lang = self.SUPPORTED_EXTENSIONS.get(ext)
        if not lang:
            return None

        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                code = f.read()
        except Exception:
            return None

        if lang == "python":
            return PythonSkeletonizer.skeletonize(code)
        elif lang == "go":
            return GoSkeletonizer.skeletonize(code)
        elif lang in ("typescript", "javascript"):
            return TypeScriptSkeletonizer.skeletonize(code)
        return None

    def skeletonize_paths(
        self,
        paths: List[str],
        max_total_lines: int = 1000
    ) -> Dict[str, Any]:
        """Skeletonizes multiple files or directories, returning formatted Markdown and stats."""
        resolved_files: List[str] = []

        for p in paths:
            abs_p = p if os.path.isabs(p) else os.path.join(self.project_root, p)
            if os.path.isfile(abs_p):
                resolved_files.append(abs_p)
            elif os.path.isdir(abs_p):
                for root, dirs, files in os.walk(abs_p):
                    dirs[:] = [d for d in dirs if d not in self.IGNORED_DIRS]
                    for f in files:
                        ext = os.path.splitext(f)[1].lower()
                        if ext in self.SUPPORTED_EXTENSIONS:
                            resolved_files.append(os.path.join(root, f))

        import time
        skeletons: Dict[str, str] = {}
        total_lines = 0
        raw_chars = 0
        skeleton_chars = 0
        markdown_blocks: List[str] = []
        start_time = time.time()

        for f_path in sorted(set(resolved_files)):
            rel_path = os.path.relpath(f_path, self.project_root).replace("\\", "/")
            try:
                raw_chars += os.path.getsize(f_path)
            except Exception:
                pass
            skel = self.skeletonize_file(f_path)
            if not skel:
                continue

            skel_lines = skel.splitlines()
            if total_lines + len(skel_lines) > max_total_lines:
                # Truncate remaining
                remaining_quota = max(0, max_total_lines - total_lines)
                if remaining_quota > 0:
                    skel = "\n".join(skel_lines[:remaining_quota]) + "\n// ... [TRUNCATED DUE TO LINE BUDGET]"
                else:
                    break

            ext = os.path.splitext(f_path)[1].lower()
            lang = self.SUPPORTED_EXTENSIONS.get(ext, "")
            skeletons[rel_path] = skel
            skeleton_chars += len(skel)
            total_lines += len(skel.splitlines())

            markdown_blocks.append(
                f"### [`{rel_path}`](file:///{f_path.replace('\\', '/')})\n```{lang}\n{skel}\n```\n"
            )

            if total_lines >= max_total_lines:
                break

        markdown_doc = "\n".join(markdown_blocks)
        raw_tokens_estimated = raw_chars // 4
        skeleton_tokens_estimated = skeleton_chars // 4
        tokens_saved = max(0, raw_tokens_estimated - skeleton_tokens_estimated)

        try:
            from agent_telemetry import get_telemetry
            import time
            tel = get_telemetry(self.project_root)
            tel.record_span(
                name="tool.repo_skeletonizer",
                duration_ms=max(1, round((time.time() - start_time) * 1000)),
                status="OK",
                attributes={
                    "files_count": len(skeletons),
                    "total_lines": total_lines,
                    "raw_tokens_estimated": raw_tokens_estimated,
                    "skeleton_tokens_estimated": skeleton_tokens_estimated,
                    "tokens_saved": tokens_saved
                }
            )
        except Exception:
            pass

        return {
            "files_count": len(skeletons),
            "total_lines": total_lines,
            "raw_tokens_estimated": raw_tokens_estimated,
            "skeleton_tokens_estimated": skeleton_tokens_estimated,
            "tokens_saved": tokens_saved,
            "skeletons": skeletons,
            "markdown": markdown_doc
        }


# ----------------------------------------------------------------------
# CLI Interface
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="NGPowers AST Repomap & Symbol Skeletonizer")
    parser.add_argument("paths", nargs="*", default=[], help="Files or directories to skeletonize.")
    parser.add_argument("--service", help="Target component or service name to automatically scope AST skeletonization.")
    parser.add_argument("--max-lines", type=int, default=800, help="Maximum line budget across all skeletons.")
    parser.add_argument("--json", action="store_true", help="Output JSON response.")
    parser.add_argument("--output", "-o", help="Optional output path to write Markdown skeleton.")

    args = parser.parse_args()

    skeletonizer = RepoSkeletonizer()
    target_paths = list(args.paths)
    if args.service:
        scoped = get_component_scope(args.service, skeletonizer.project_root)
        for sp in scoped:
            if sp not in target_paths:
                target_paths.append(sp)

    if not target_paths:
        target_paths = ["."]

    res = skeletonizer.skeletonize_paths(target_paths, max_total_lines=args.max_lines)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(res["markdown"])

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("\n" + "=" * 78)
        print(f" [NGPowers] Symbol Skeletonizer ({res['files_count']} files, {res['total_lines']} lines)")
        print("=" * 78 + "\n")
        print(res["markdown"])


if __name__ == "__main__":
    main()
