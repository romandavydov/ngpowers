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
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

try:
    from load_config import AGENT_ENV_DIRS, find_git_root, get_project_root, get_component_scope
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })
    def get_project_root():
        return os.getcwd()
    def get_component_scope(component_name, project_root=None, include_deps=False):
        return [component_name]
    def find_git_root(start_dir, boundary_root=None):
        return None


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
# Rust Skeletonizer
# ----------------------------------------------------------------------

class RustSkeletonizer:
    """Extracts doc comments, key attributes, structs, enums, traits, impl headers, and fn signatures from Rust code."""

    FN_START_RE = re.compile(
        r"^(?:pub(?:\([^)]+\))?\s+)?(?:default\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?(?:extern\s+(?:\"[^\"]+\"\s+)?)?fn\b"
    )
    TYPE_BLOCK_RE = re.compile(
        r"^(?:pub(?:\([^)]+\))?\s+)?(?:unsafe\s+)?(?:struct|enum|union|trait)\b"
    )
    IMPL_START_RE = re.compile(r"^(?:unsafe\s+)?impl\b")
    CONST_STATIC_RE = re.compile(r"^(?:pub(?:\([^)]+\))?\s+)?(?:const|static)\s+[A-Za-z0-9_]+\s*:")

    @staticmethod
    def _strip_strings_and_comments(line: str) -> str:
        """Removes string literals, char literals, and line comments for accurate delimiter counting."""
        out: List[str] = []
        i = 0
        n = len(line)
        in_str = False
        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""
            if in_str:
                if ch == "\\":
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
                i += 1
                continue
            if ch == "/" and nxt == "/":
                break
            if ch == '"':
                in_str = True
                i += 1
                continue
            if ch == "'":
                m_char = re.match(r"^'(?:\\.|[^'\\])'", line[i:])
                if m_char:
                    i += len(m_char.group(0))
                    continue
            out.append(ch)
            i += 1
        return "".join(out)

    @classmethod
    def _brace_delta(cls, line: str) -> Tuple[int, int, int]:
        clean = cls._strip_strings_and_comments(line)
        opens = clean.count("{")
        closes = clean.count("}")
        return opens - closes, opens, closes

    @classmethod
    def _paren_delta(cls, line: str) -> int:
        clean = cls._strip_strings_and_comments(line)
        return clean.count("(") - clean.count(")")

    @classmethod
    def skeletonize(cls, code: str) -> str:
        lines = code.splitlines()
        skeleton_lines: List[str] = []
        meta_buffer: List[str] = []

        in_type_block = False
        type_brace_depth = 0

        in_impl_block = False
        impl_header_pending = False
        impl_header_buffer: List[str] = []
        impl_brace_depth = 0

        in_fn_sig = False
        fn_paren_depth = 0
        fn_sig_buffer: List[str] = []

        in_fn_body = False
        fn_brace_depth = 0

        in_const_skip = False
        const_delim_depth = 0

        pending_cfg_test = False

        for line in lines:
            trimmed = line.strip()

            # Skip remaining file once top-level #[cfg(test)] module starts
            if pending_cfg_test:
                if trimmed.startswith("mod ") or trimmed.startswith("pub mod "):
                    skeleton_lines.append("// #[cfg(test)] module omitted")
                    break
                if not trimmed.startswith("#[") and not trimmed.startswith("//") and trimmed:
                    pending_cfg_test = False

            # Skipping multi-line const/static array or struct initializer
            if in_const_skip:
                clean = cls._strip_strings_and_comments(line)
                const_delim_depth += (clean.count("[") - clean.count("]")) + (clean.count("{") - clean.count("}"))
                if const_delim_depth <= 0 and ";" in clean:
                    in_const_skip = False
                continue

            # Skipping function body
            if in_fn_body:
                delta, _, _ = cls._brace_delta(line)
                fn_brace_depth += delta
                if in_impl_block:
                    impl_brace_depth += delta
                if fn_brace_depth <= 0:
                    in_fn_body = False
                continue

            # Multi-line impl header continuation (e.g. impl<T> Trait for Type where T: Clone {)
            if impl_header_pending:
                impl_header_buffer.append(trimmed)
                delta, opens, _ = cls._brace_delta(line)
                if opens > 0:
                    joined = " ".join(impl_header_buffer)
                    skeleton_lines.append(joined)
                    impl_header_pending = False
                    impl_header_buffer.clear()
                    if delta > 0:
                        in_impl_block = True
                        impl_brace_depth = delta
                continue

            # Multi-line function signature continuation
            if in_fn_sig:
                fn_sig_buffer.append(trimmed)
                fn_paren_depth += cls._paren_delta(line)
                delta, opens, _ = cls._brace_delta(line)
                if in_impl_block:
                    impl_brace_depth += delta
                clean = cls._strip_strings_and_comments(line).strip()
                if fn_paren_depth <= 0 and (opens > 0 or clean.endswith(";")):
                    indent = re.match(r"^(\s*)", fn_sig_buffer[0]).group(1)
                    joined = " ".join(s.strip() for s in fn_sig_buffer)
                    joined = re.sub(r"\(\s+", "(", joined)
                    joined = re.sub(r",\s*\)", ")", joined)
                    if clean.endswith(";") and opens == 0:
                        skeleton_lines.append(f"{indent}{joined}")
                    else:
                        sig_head = joined.rsplit("{", 1)[0].rstrip() if "{" in joined else joined
                        skeleton_lines.append(f"{indent}{sig_head} {{ ... }}")
                        total_fn_delta = sum(cls._brace_delta(s)[0] for s in fn_sig_buffer)
                        if total_fn_delta > 0:
                            in_fn_body = True
                            fn_brace_depth = total_fn_delta
                    in_fn_sig = False
                    fn_sig_buffer.clear()
                continue

            # Inside struct / enum / trait block
            if in_type_block:
                skeleton_lines.append(line)
                delta, _, _ = cls._brace_delta(line)
                type_brace_depth += delta
                if type_brace_depth <= 0:
                    in_type_block = False
                continue

            # Detect #[cfg(test)] at top level
            if not in_impl_block and re.match(r"^#\[\s*cfg\s*\(\s*test\s*\)\s*\]", trimmed):
                pending_cfg_test = True
                meta_buffer.clear()
                continue

            # Collect doc comments and meaningful attributes
            if trimmed.startswith("//!"):
                skeleton_lines.append(line)
                continue
            if trimmed.startswith("///"):
                meta_buffer.append(line)
                continue
            if trimmed.startswith("#[") or trimmed.startswith("#!["):
                if trimmed.startswith("#!["):
                    skeleton_lines.append(line)
                elif any(k in trimmed for k in ("derive", "repr", "error", "serde")):
                    meta_buffer.append(line)
                continue
            if trimmed.startswith("//"):
                continue

            # Closing brace of impl block
            if in_impl_block:
                delta_check, opens_check, closes_check = cls._brace_delta(line)
                if impl_brace_depth + delta_check <= 0 and closes_check > 0 and not cls.FN_START_RE.match(trimmed):
                    impl_brace_depth = 0
                    in_impl_block = False
                    meta_buffer.clear()
                    skeleton_lines.append(line)
                    continue

            # Module declarations & pub use facades
            if not in_impl_block and (
                re.match(r"^(?:pub(?:\([^)]+\))?\s+)?mod\s+[A-Za-z0-9_]+\s*;", trimmed)
                or re.match(r"^pub(?:\([^)]+\))?\s+use\s+", trimmed)
                or re.match(r"^(?:pub(?:\([^)]+\))?\s+)?type\s+", trimmed)
            ):
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                skeleton_lines.append(line)
                continue

            # Const / Static definitions (collapse multi-line literals)
            if cls.CONST_STATIC_RE.match(trimmed):
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                clean = cls._strip_strings_and_comments(line).strip()
                if in_impl_block:
                    impl_brace_depth += cls._brace_delta(line)[0]
                if clean.endswith(";"):
                    skeleton_lines.append(line)
                else:
                    lhs = line.split("=", 1)[0].rstrip()
                    skeleton_lines.append(f"{lhs} = ...;")
                    const_delim_depth = (clean.count("[") - clean.count("]")) + (clean.count("{") - clean.count("}"))
                    in_const_skip = True
                continue

            # Struct / Enum / Union / Trait definitions
            if not in_impl_block and cls.TYPE_BLOCK_RE.match(trimmed):
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                skeleton_lines.append(line)
                delta, opens, _ = cls._brace_delta(line)
                if opens > 0 and delta > 0:
                    in_type_block = True
                    type_brace_depth = delta
                continue

            # Impl blocks
            if not in_impl_block and cls.IMPL_START_RE.match(trimmed):
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                delta, opens, _ = cls._brace_delta(line)
                if opens > 0:
                    skeleton_lines.append(line)
                    if delta > 0:
                        in_impl_block = True
                        impl_brace_depth = delta
                else:
                    impl_header_pending = True
                    impl_header_buffer = [line.rstrip()]
                continue

            # Function / Method definitions (top-level or inside impl)
            if cls.FN_START_RE.match(trimmed):
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                p_delta = cls._paren_delta(line)
                b_delta, b_opens, _ = cls._brace_delta(line)
                clean = cls._strip_strings_and_comments(line).strip()

                if p_delta > 0 or (b_opens == 0 and not clean.endswith(";")):
                    in_fn_sig = True
                    fn_paren_depth = p_delta
                    fn_sig_buffer = [line.rstrip()]
                    if in_impl_block:
                        impl_brace_depth += b_delta
                    continue

                if in_impl_block:
                    impl_brace_depth += b_delta

                if clean.endswith(";") and b_opens == 0:
                    skeleton_lines.append(line.rstrip())
                else:
                    sig_head = line.rsplit("{", 1)[0].rstrip() if "{" in line else line.rstrip()
                    skeleton_lines.append(f"{sig_head} {{ ... }}")
                    if b_delta > 0:
                        in_fn_body = True
                        fn_brace_depth = b_delta
                continue

            if in_impl_block:
                impl_brace_depth += cls._brace_delta(line)[0]
                if impl_brace_depth <= 0:
                    in_impl_block = False

            if trimmed:
                meta_buffer.clear()

        return "\n".join(skeleton_lines).strip()


# ----------------------------------------------------------------------
# C# (.NET) Skeletonizer
# ----------------------------------------------------------------------

class CSharpSkeletonizer:
    """Extracts namespaces, XML docs, key attributes, types, public/protected members, and method signatures from C# code."""

    NAMESPACE_RE = re.compile(r"^namespace\s+[A-Za-z0-9_.]+\s*(?:;|\{)?")
    TYPE_DECL_RE = re.compile(
        r"^(?:(?:public|internal|protected|private|file|abstract|sealed|static|partial|readonly|unsafe|ref|new)\s+)*"
        r"(?P<kind>record\s+struct|record\s+class|record|class|struct|interface|enum)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    )
    DELEGATE_EVENT_RE = re.compile(
        r"^(?:(?:public|internal|protected|static|readonly|new|virtual|override|abstract|sealed|unsafe)\s+)+"
        r"(?:delegate|event)\s+"
    )
    KEEP_ATTR_KEYWORDS = (
        "Indicator",
        "DataContract",
        "DataMember",
        "Json",
        "Http",
        "Route",
        "ApiController",
        "Authorize",
        "OnDeserializ",
        "Fact",
        "Theory",
        "Test",
        "StructLayout",
        "Obsolete",
    )

    @staticmethod
    def _strip_cs_line(line: str, in_block_comment: bool = False) -> Tuple[str, bool]:
        """Strips C# comments, regular strings, verbatim strings (@\"...\"), and char literals for brace counting."""
        out: List[str] = []
        i = 0
        n = len(line)
        in_str = False
        verbatim = False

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

            if in_str:
                if verbatim:
                    if ch == '"' and nxt == '"':
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                        verbatim = False
                    i += 1
                    continue
                else:
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                    i += 1
                    continue

            if ch == "/" and nxt == "/":
                break
            if ch == "/" and nxt == "*":
                in_block_comment = True
                i += 2
                continue
            if ch in ("@", "$") and nxt == '"':
                in_str = True
                verbatim = ch == "@"
                i += 2
                continue
            if ch in ("@", "$") and nxt in ("@", "$") and (i + 2 < n and line[i + 2] == '"'):
                in_str = True
                verbatim = True
                i += 3
                continue
            if ch == '"':
                in_str = True
                verbatim = False
                i += 1
                continue
            if ch == "'":
                m_char = re.match(r"^'(?:\\.|[^'\\])'", line[i:])
                if m_char:
                    i += len(m_char.group(0))
                    continue

            out.append(ch)
            i += 1

        return "".join(out), in_block_comment

    @classmethod
    def skeletonize(cls, code: str) -> str:
        lines = code.splitlines()
        skeleton_lines: List[str] = []
        meta_buffer: List[str] = []

        # Stack items: (kind: "namespace" | "type" | "enum", brace_depth_at_entry)
        scope_stack: List[Tuple[str, int]] = []
        brace_depth = 0
        in_block_comment = False

        pending_scope_kind: Optional[str] = None
        pending_header_lines: List[str] = []

        in_member_sig = False
        member_sig_lines: List[str] = []
        member_paren_depth = 0

        in_member_body = False
        member_body_entry_depth = 0

        in_expr_body = False
        expr_paren_depth = 0

        for line in lines:
            clean, in_block_comment = cls._strip_cs_line(line, in_block_comment)
            trimmed = line.strip()
            clean_trimmed = clean.strip()
            opens = clean.count("{")
            closes = clean.count("}")
            delta = opens - closes

            # 1. Skipping method / property accessor body { ... }
            if in_member_body:
                brace_depth += delta
                if brace_depth <= member_body_entry_depth:
                    in_member_body = False
                continue

            # 2. Skipping multi-line expression body => ...;
            if in_expr_body:
                brace_depth += delta
                expr_paren_depth += clean.count("(") - clean.count(")")
                if expr_paren_depth <= 0 and brace_depth == (scope_stack[-1][1] if scope_stack else 0) and clean_trimmed.endswith(";"):
                    in_expr_body = False
                continue

            # 3. Waiting for opening '{' of a namespace / class / struct / enum
            if pending_scope_kind:
                pending_header_lines.append(line.rstrip())
                prev_depth = brace_depth
                brace_depth += delta
                if opens > 0:
                    for hl in pending_header_lines:
                        skeleton_lines.append(hl)
                    if brace_depth > prev_depth:
                        scope_stack.append((pending_scope_kind, prev_depth + 1))
                    pending_scope_kind = None
                    pending_header_lines.clear()
                elif clean_trimmed.endswith(";"):
                    # Record primary constructor without body (e.g. public sealed record Foo(int X);)
                    for hl in pending_header_lines:
                        skeleton_lines.append(hl)
                    pending_scope_kind = None
                    pending_header_lines.clear()
                continue

            # 4. Multi-line member signature or Allman '{' continuation
            if in_member_sig:
                prev_depth = brace_depth
                brace_depth += delta
                member_paren_depth += clean.count("(") - clean.count(")")

                if clean_trimmed == "{" and member_paren_depth <= 0:
                    indent = re.match(r"^(\s*)", member_sig_lines[0]).group(1)
                    joined = " ".join(s.strip() for s in member_sig_lines)
                    joined = re.sub(r"\(\s+", "(", joined)
                    joined = re.sub(r",\s*\)", ")", joined)
                    skeleton_lines.append(f"{indent}{joined} {{ ... }}")
                    in_member_sig = False
                    member_sig_lines.clear()
                    if brace_depth > prev_depth:
                        in_member_body = True
                        member_body_entry_depth = prev_depth
                    continue

                member_sig_lines.append(trimmed)
                if member_paren_depth <= 0 and (opens > 0 or clean_trimmed.endswith(";") or "=>" in clean_trimmed):
                    indent = re.match(r"^(\s*)", member_sig_lines[0]).group(1)
                    joined = " ".join(s.strip() for s in member_sig_lines)
                    joined = re.sub(r"\(\s+", "(", joined)
                    joined = re.sub(r",\s*\)", ")", joined)
                    if opens > 0:
                        head = joined.split("{", 1)[0].rstrip()
                        skeleton_lines.append(f"{indent}{head} {{ ... }}")
                        if brace_depth > prev_depth:
                            in_member_body = True
                            member_body_entry_depth = prev_depth
                    elif "=>" in clean_trimmed and not clean_trimmed.endswith(";"):
                        head = joined.split("=>", 1)[0].rstrip()
                        skeleton_lines.append(f"{indent}{head} => ...;")
                        in_expr_body = True
                        expr_paren_depth = member_paren_depth
                    elif "=>" in clean_trimmed and clean_trimmed.endswith(";"):
                        head = joined.split("=>", 1)[0].rstrip()
                        skeleton_lines.append(f"{indent}{head} => ...;")
                    else:
                        skeleton_lines.append(f"{indent}{joined}")
                    in_member_sig = False
                    member_sig_lines.clear()
                continue

            # 5. Skip noisy directives and using imports
            if not trimmed or trimmed.startswith(("using ", "global using ", "#region", "#endregion", "#pragma")):
                brace_depth += delta
                continue

            # 6. Collect XML doc comments & key C# attributes
            if trimmed.startswith("///"):
                if len(meta_buffer) < 6:
                    meta_buffer.append(line)
                continue
            if trimmed.startswith("[") and clean_trimmed.endswith("]"):
                if trimmed.startswith("[assembly:"):
                    if "InternalsVisibleTo" in trimmed:
                        skeleton_lines.append(line)
                    continue
                if any(k in trimmed for k in cls.KEEP_ATTR_KEYWORDS):
                    meta_buffer.append(line)
                continue
            if trimmed.startswith("//"):
                continue

            # 7. Closing braces of active scopes (type / enum / namespace)
            if clean_trimmed.startswith("}"):
                prev_depth = brace_depth
                brace_depth += delta
                meta_buffer.clear()
                while scope_stack and brace_depth < scope_stack[-1][1]:
                    scope_stack.pop()
                    skeleton_lines.append(line)
                continue

            # 8. Inside an enum: keep enum member lines
            if scope_stack and scope_stack[-1][0] == "enum":
                brace_depth += delta
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                skeleton_lines.append(line)
                while scope_stack and brace_depth < scope_stack[-1][1]:
                    scope_stack.pop()
                continue

            # 9. Namespace declarations
            if cls.NAMESPACE_RE.match(clean_trimmed):
                meta_buffer.clear()
                prev_depth = brace_depth
                brace_depth += delta
                if clean_trimmed.endswith(";"):
                    skeleton_lines.append(line)
                elif opens > 0:
                    skeleton_lines.append(line)
                    if brace_depth > prev_depth:
                        scope_stack.append(("namespace", prev_depth + 1))
                else:
                    pending_scope_kind = "namespace"
                    pending_header_lines = [line.rstrip()]
                continue

            # 10. Type declarations (class, struct, record, interface, enum)
            m_type = cls.TYPE_DECL_RE.match(clean_trimmed)
            if m_type:
                kind_raw = m_type.group("kind")
                scope_kind = "enum" if kind_raw == "enum" else "type"
                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()
                prev_depth = brace_depth
                brace_depth += delta
                if clean_trimmed.endswith(";") and opens == 0:
                    skeleton_lines.append(line)
                elif opens > 0:
                    skeleton_lines.append(line)
                    if brace_depth > prev_depth:
                        scope_stack.append((scope_kind, prev_depth + 1))
                else:
                    pending_scope_kind = scope_kind
                    pending_header_lines = [line.rstrip()]
                continue

            # 11. Inside a Type (fields, properties, constructors, methods, events, delegates)
            if scope_stack and scope_stack[-1][0] == "type":
                prev_depth = brace_depth
                brace_depth += delta

                is_private_member = clean_trimmed.startswith("private ") and "OnDeserializ" not in clean_trimmed
                has_parens = "(" in clean_trimmed and (
                    "=" not in clean_trimmed or clean_trimmed.find("(") < clean_trimmed.find("=")
                )

                # Delegate / Event declarations
                if cls.DELEGATE_EVENT_RE.match(clean_trimmed):
                    skeleton_lines.extend(meta_buffer)
                    meta_buffer.clear()
                    skeleton_lines.append(line)
                    continue

                # Field declaration (ends with ';' and no method parens before '=', and no '=>')
                if not has_parens and "=>" not in clean_trimmed and opens == 0 and clean_trimmed.endswith(";"):
                    if not is_private_member or "const " in clean_trimmed:
                        skeleton_lines.extend(meta_buffer)
                        skeleton_lines.append(line)
                    meta_buffer.clear()
                    continue

                # Multi-line private field initializer (e.g. private readonly Dictionary<...> _map =\n new ...;)
                if not has_parens and "=" in clean_trimmed and opens == 0 and not clean_trimmed.endswith(";"):
                    if not is_private_member:
                        lhs = line.split("=", 1)[0].rstrip()
                        skeleton_lines.extend(meta_buffer)
                        skeleton_lines.append(f"{lhs} = ...;")
                    meta_buffer.clear()
                    in_expr_body = True
                    expr_paren_depth = clean.count("(") - clean.count(")")
                    continue

                # Auto-property on single line (e.g. public string Name { get; set; } = "";)
                if not has_parens and opens > 0 and brace_depth == prev_depth:
                    if not is_private_member:
                        skeleton_lines.extend(meta_buffer)
                        skeleton_lines.append(line)
                    meta_buffer.clear()
                    continue

                # Multi-line property or indexer (no method parens, followed by '{' or '=>')
                if not has_parens:
                    if is_private_member:
                        meta_buffer.clear()
                        if brace_depth > prev_depth:
                            in_member_body = True
                            member_body_entry_depth = prev_depth
                        elif "=>" in clean_trimmed and not clean_trimmed.endswith(";"):
                            in_expr_body = True
                            expr_paren_depth = 0
                        elif not clean_trimmed.endswith(";"):
                            # Private property with '{' on next line: enter member_sig then discard? Keep simple: skip body via dummy sig
                            in_member_sig = True
                            member_sig_lines = [line.rstrip()]
                            member_paren_depth = 0
                        continue

                    skeleton_lines.extend(meta_buffer)
                    meta_buffer.clear()
                    indent = re.match(r"^(\s*)", line).group(1)
                    if "=>" in clean_trimmed:
                        head = line.split("=>", 1)[0].rstrip()
                        skeleton_lines.append(f"{head} => ...;")
                        if not clean_trimmed.endswith(";"):
                            in_expr_body = True
                            expr_paren_depth = clean.count("(") - clean.count(")")
                    elif opens > 0:
                        head = line.split("{", 1)[0].rstrip()
                        skeleton_lines.append(f"{head} {{ ... }}")
                        if brace_depth > prev_depth:
                            in_member_body = True
                            member_body_entry_depth = prev_depth
                    else:
                        in_member_sig = True
                        member_sig_lines = [line.rstrip()]
                        member_paren_depth = 0
                    continue

                # Method or Constructor (has_parens == True)
                p_delta = clean.count("(") - clean.count(")")
                if is_private_member and not meta_buffer:
                    # Omit private helper methods unless decorated with kept attributes (e.g. [OnDeserializing])
                    meta_buffer.clear()
                    if brace_depth > prev_depth:
                        in_member_body = True
                        member_body_entry_depth = prev_depth
                    elif "=>" in clean_trimmed and not clean_trimmed.endswith(";"):
                        in_expr_body = True
                        expr_paren_depth = p_delta
                    elif opens == 0 and not clean_trimmed.endswith(";"):
                        # Wait for '{' on subsequent line(s) and skip body
                        in_member_sig = True
                        member_sig_lines = [f"{re.match(r'^(\s*)', line).group(1)}__PRIVATE_SKIP__"]
                        member_paren_depth = p_delta
                    continue

                skeleton_lines.extend(meta_buffer)
                meta_buffer.clear()

                if p_delta > 0 or (opens == 0 and not clean_trimmed.endswith(";") and "=>" not in clean_trimmed):
                    in_member_sig = True
                    member_sig_lines = [line.rstrip()]
                    member_paren_depth = p_delta
                    continue

                if "=>" in clean_trimmed:
                    head = line.split("=>", 1)[0].rstrip()
                    skeleton_lines.append(f"{head} => ...;")
                    if not clean_trimmed.endswith(";"):
                        in_expr_body = True
                        expr_paren_depth = p_delta
                elif clean_trimmed.endswith(";") and opens == 0:
                    skeleton_lines.append(line.rstrip())
                else:
                    head = line.split("{", 1)[0].rstrip() if "{" in line else line.rstrip()
                    skeleton_lines.append(f"{head} {{ ... }}")
                    if brace_depth > prev_depth:
                        in_member_body = True
                        member_body_entry_depth = prev_depth
                continue

            brace_depth += delta
            meta_buffer.clear()

        # Filter out internal __PRIVATE_SKIP__ markers produced when skipping multi-line private methods
        final_lines = [ln for ln in skeleton_lines if "__PRIVATE_SKIP__" not in ln]
        return "\n".join(final_lines).strip()


# ----------------------------------------------------------------------
# High-Level RepoSkeletonizer
# ----------------------------------------------------------------------

class RepoSkeletonizer:
    """Extracts and formats code skeletons across a project repository."""

    IGNORED_DIRS = {
        ".git", "node_modules", ".next", "dist", "build", "vendor", "target", "target-linux",
        "bin", "obj", ".vs", "TestResults", "packages",
        "__pycache__", "scratch", ".turbo", "tests"
    } | set(AGENT_ENV_DIRS)

    SUPPORTED_EXTENSIONS = {
        ".go": "go",
        ".rs": "rust",
        ".cs": "csharp",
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
        elif lang == "rust":
            return RustSkeletonizer.skeletonize(code)
        elif lang == "csharp":
            return CSharpSkeletonizer.skeletonize(code)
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
                f"### [`{rel_path}`]({Path(f_path).resolve().as_uri()})\n```{lang}\n{skel}\n```\n"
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

def _resolve_component_git_head(scope_paths: List[str], project_root: str) -> str:
    """Resolve short Git HEAD SHA for the repository enclosing `scope_paths` or `project_root`."""
    import subprocess
    candidates: List[str] = []
    for sp in scope_paths or ["."]:
        cand = sp if os.path.isabs(sp) else os.path.join(project_root, sp)
        if os.path.exists(cand):
            candidates.append(os.path.abspath(cand))
    candidates.append(os.path.abspath(project_root))

    git_root = None
    for cand in candidates:
        git_root = find_git_root(cand, boundary_root=project_root)
        if git_root:
            break
    if not git_root and os.path.exists(os.path.join(project_root, ".git")):
        git_root = os.path.abspath(project_root)
    if not git_root:
        return ""
    try:
        cp = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=git_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return cp.stdout.strip() if cp.returncode == 0 else ""
    except Exception:
        return ""


def generate_code_map(
    component_name: str,
    project_root: Optional[str] = None,
    max_lines: int = 400,
) -> Dict[str, Any]:
    """Generates a concise symbol/module index at .ngpowers/code_map/<component>.md."""
    root = os.path.abspath(project_root or get_project_root())
    safe_comp = re.sub(r"[^A-Za-z0-9._-]+", "_", (component_name or "core").strip()).strip("_") or "core"
    scope = get_component_scope(component_name, root, include_deps=False) if component_name else ["."]
    skeletonizer = RepoSkeletonizer(root)
    res = skeletonizer.skeletonize_paths(scope, max_total_lines=max_lines)
    head_sha = _resolve_component_git_head(scope, root)

    out_dir = os.path.join(root, ".ngpowers", "code_map")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{safe_comp}.md")

    header_lines = [
        f"# Code Map: `{component_name or 'core'}`",
        "",
        f"- **Files Indexed:** {res['files_count']} | **Lines:** {res['total_lines']} | **Tokens Saved:** {res['tokens_saved']}",
    ]
    if head_sha:
        header_lines.append(f"- **Git HEAD:** `{head_sha}`")
    header_lines.append("")
    body = res.get("markdown") or "_No supported source files indexed._\n"
    content = "\n".join(header_lines) + body.rstrip() + "\n"
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)

    return {
        "status": "ok",
        "component": component_name or "core",
        "output_path": out_path,
        "rel_path": os.path.relpath(out_path, root).replace("\\", "/"),
        "git_head": head_sha,
        "files_count": res["files_count"],
        "total_lines": res["total_lines"],
        "tokens_saved": res["tokens_saved"],
        "bytes": len(content.encode("utf-8")),
    }


def refresh_component_code_maps(
    components: List[str],
    project_root: Optional[str] = None,
    max_lines: int = 400,
) -> List[str]:
    """Refresh existing .ngpowers/code_map/<component>.md files without creating unrequested code maps."""
    root = os.path.abspath(project_root or get_project_root())
    map_dir = os.path.join(root, ".ngpowers", "code_map")
    if not os.path.isdir(map_dir):
        return []
    refreshed: List[str] = []
    seen = set()
    for raw_c in components or []:
        comp = str(raw_c or "").strip()
        if not comp or comp.lower() in seen:
            continue
        seen.add(comp.lower())
        safe_comp = re.sub(r"[^A-Za-z0-9._-]+", "_", comp).strip("_") or "core"
        cand_map = os.path.join(map_dir, f"{safe_comp}.md")
        if os.path.isfile(cand_map):
            res = generate_code_map(comp, project_root=root, max_lines=max_lines)
            if res.get("rel_path"):
                refreshed.append(res["rel_path"])
    return sorted(refreshed)


def main():
    parser = argparse.ArgumentParser(description="NGPowers AST Repomap & Symbol Skeletonizer")
    parser.add_argument("paths", nargs="*", default=[], help="Files or directories to skeletonize.")
    parser.add_argument("--service", help="Target component or service name to automatically scope AST skeletonization.")
    parser.add_argument("--component", help="Target component name for code-map generation.")
    parser.add_argument("--code-map", action="store_true", help="Write concise symbol index to .ngpowers/code_map/<component>.md")
    parser.add_argument("--project-root", "--dir", "--root", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--max-lines", type=int, default=800, help="Maximum line budget across all skeletons.")
    parser.add_argument("--json", action="store_true", help="Output JSON response.")
    parser.add_argument("--output", "-o", help="Optional output path to write Markdown skeleton.")

    args = parser.parse_args()

    comp_target = args.component or args.service
    if args.code_map or args.component:
        res = generate_code_map(
            comp_target or "core",
            project_root=args.project_root,
            max_lines=min(args.max_lines, 800),
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[NGPowers CodeMap] Generated {res['rel_path']} ({res['files_count']} files, {res['total_lines']} lines)")
        return

    skeletonizer = RepoSkeletonizer(project_root=args.project_root)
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
