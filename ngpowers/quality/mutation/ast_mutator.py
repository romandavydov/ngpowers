"""Python AST mutant discovery, span replacement, and inline disable markers."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from ngpowers.quality.mutation.models import Mutant

DISABLE_MARKERS = ("mutate: disable", "pragma: no mutate", "no-mutate")
DEFAULT_EXCLUDE_FUNCTIONS = frozenset({"_bootstrap_ngpowers"})
NOISY_CALL_NAMES = frozenset({"print", "debug", "info", "warning", "warn", "error", "exception", "critical"})

COMPARE_MUTATIONS = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

BOOLOP_MUTATIONS = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}

BINOP_MUTATIONS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Div,
    ast.Mod: ast.FloorDiv,
    ast.Pow: ast.Mult,
}

AUGASSIGN_MUTATIONS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}


def _line_has_disable_marker(lines: Sequence[str], lineno: int) -> bool:
    if lineno < 1 or lineno > len(lines):
        return False
    lowered = lines[lineno - 1].lower()
    return any(marker in lowered for marker in DISABLE_MARKERS)


def _range_has_disable_marker(lines: Sequence[str], start_lineno: int, end_lineno: int) -> bool:
    return any(_line_has_disable_marker(lines, ln) for ln in range(start_lineno, end_lineno + 1))


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    return (
        (isinstance(left, ast.Name) and left.id == "__name__" and isinstance(right, ast.Constant) and right.value == "__main__")
        or (isinstance(right, ast.Name) and right.id == "__name__" and isinstance(left, ast.Constant) and left.value == "__main__")
    )


def _is_noisy_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id in NOISY_CALL_NAMES:
        return True
    if isinstance(func, ast.Attribute) and func.attr in NOISY_CALL_NAMES:
        return True
    return False


def _is_string_concat(node: ast.BinOp) -> bool:
    if not isinstance(node.op, ast.Add):
        return False
    return (
        (isinstance(node.left, ast.Constant) and isinstance(node.left.value, str))
        or (isinstance(node.right, ast.Constant) and isinstance(node.right.value, str))
        or isinstance(node.left, ast.JoinedStr)
        or isinstance(node.right, ast.JoinedStr)
    )


def _is_printf_mod(node: ast.BinOp) -> bool:
    return (
        isinstance(node.op, ast.Mod)
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
    )


def _is_non_numeric_augassign(node: ast.AugAssign) -> bool:
    if not isinstance(node.op, ast.Add):
        return False
    return isinstance(node.value, (ast.JoinedStr, ast.List, ast.Tuple, ast.Set)) or (
        isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    )


def _slice_source_span(source: str, lineno: int, col: int, end_lineno: int, end_col: int) -> Tuple[int, int, str]:
    """Convert 1-based line + UTF-8 byte offsets into Python string character offsets."""
    lines = source.splitlines(keepends=True)
    if lineno < 1 or end_lineno > len(lines):
        raise ValueError(f"Span out of bounds: {lineno}:{col}-{end_lineno}:{end_col}")

    prefix_len = sum(len(lines[i]) for i in range(lineno - 1))
    start_line_bytes = lines[lineno - 1].encode("utf-8")
    start_char_in_line = len(start_line_bytes[:col].decode("utf-8"))
    start_idx = prefix_len + start_char_in_line

    end_prefix_len = sum(len(lines[i]) for i in range(end_lineno - 1))
    end_line_bytes = lines[end_lineno - 1].encode("utf-8")
    end_char_in_line = len(end_line_bytes[:end_col].decode("utf-8"))
    end_idx = end_prefix_len + end_char_in_line

    return start_idx, end_idx, source[start_idx:end_idx]


def apply_mutant_to_source(source: str, mutant: Mutant) -> str:
    """Apply a single Mutant span replacement to source code."""
    start_idx, end_idx, _ = _slice_source_span(
        source, mutant.lineno, mutant.col_offset, mutant.end_lineno, mutant.end_col_offset
    )
    return source[:start_idx] + mutant.mutated_code + source[end_idx:]


def discover_mutants(
    source: str,
    file_path: str,
    allowed_lines: Optional[Set[int]] = None,
    exclude_functions: Optional[Iterable[str]] = None,
) -> List[Mutant]:
    """Discover high-signal, syntactically valid AST mutants in Python source."""
    tree = ast.parse(source, filename=file_path)
    lines = source.splitlines()
    mutants: List[Mutant] = []
    seen_keys: Set[Tuple[int, int, int, int, str]] = set()
    excluded_funcs = set(DEFAULT_EXCLUDE_FUNCTIONS)
    if exclude_functions:
        excluded_funcs.update(str(fn).strip() for fn in exclude_functions if str(fn).strip())

    def _add(node: ast.AST, kind: str, mutated_expr: str) -> None:
        lineno = getattr(node, "lineno", None)
        end_lineno = getattr(node, "end_lineno", None)
        col = getattr(node, "col_offset", None)
        end_col = getattr(node, "end_col_offset", None)
        if None in (lineno, end_lineno, col, end_col):
            return
        if allowed_lines is not None and not any(ln in allowed_lines for ln in range(lineno, end_lineno + 1)):
            return
        if _range_has_disable_marker(lines, lineno, end_lineno):
            return

        try:
            _, _, orig = _slice_source_span(source, lineno, col, end_lineno, end_col)
        except Exception:
            return
        if orig.strip() == mutated_expr.strip():
            return

        key = (lineno, col, end_lineno, end_col, mutated_expr)
        if key in seen_keys:
            return
        seen_keys.add(key)

        digest = hashlib.sha256(f"{file_path}:{lineno}:{col}:{kind}:{mutated_expr}".encode("utf-8")).hexdigest()[:10]
        candidate = Mutant(
            mutant_id=f"{Path(file_path).stem}:{lineno}:{digest}",
            file_path=file_path,
            lineno=lineno,
            end_lineno=end_lineno,
            col_offset=col,
            end_col_offset=end_col,
            kind=kind,
            original_code=orig,
            mutated_code=mutated_expr,
        )
        # Validate syntax before accepting mutant
        try:
            mutated_src = apply_mutant_to_source(source, candidate)
            compile(mutated_src, file_path, "exec")
        except SyntaxError:
            return
        mutants.append(candidate)

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node.name in excluded_funcs:
                return
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            if node.name in excluded_funcs:
                return
            self.generic_visit(node)

        def visit_If(self, node: ast.If) -> None:
            if _is_main_guard(node):
                return
            if _line_has_disable_marker(lines, node.lineno):
                for stmt in node.body:
                    self.visit(stmt)
                for stmt in node.orelse:
                    self.visit(stmt)
                return
            self.generic_visit(node)

        def visit_While(self, node: ast.While) -> None:
            if _line_has_disable_marker(lines, node.lineno):
                for stmt in node.body:
                    self.visit(stmt)
                for stmt in node.orelse:
                    self.visit(stmt)
                return
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            if _is_noisy_call(node):
                return
            self.generic_visit(node)

        def visit_Compare(self, node: ast.Compare) -> None:
            if len(node.ops) == 1 and len(node.comparators) == 1:
                op_cls = type(node.ops[0])
                if op_cls in COMPARE_MUTATIONS:
                    mutated_node = ast.Compare(
                        left=node.left,
                        ops=[COMPARE_MUTATIONS[op_cls]()],
                        comparators=node.comparators,
                    )
                    _add(node, "compare_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_BoolOp(self, node: ast.BoolOp) -> None:
            op_cls = type(node.op)
            if op_cls in BOOLOP_MUTATIONS:
                mutated_node = ast.BoolOp(op=BOOLOP_MUTATIONS[op_cls](), values=node.values)
                _add(node, "bool_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
            if isinstance(node.op, ast.Not):
                _add(node, "negate_not", f"({ast.unparse(node.operand)})")
            elif isinstance(node.op, ast.USub):
                _add(node, "unary_usub", f"(+{ast.unparse(node.operand)})")
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            op_cls = type(node.op)
            if op_cls in BINOP_MUTATIONS and not _is_string_concat(node) and not _is_printf_mod(node):
                mutated_node = ast.BinOp(left=node.left, op=BINOP_MUTATIONS[op_cls](), right=node.right)
                _add(node, "bin_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_AugAssign(self, node: ast.AugAssign) -> None:
            op_cls = type(node.op)
            if op_cls in AUGASSIGN_MUTATIONS and not _is_non_numeric_augassign(node):
                mutated_node = ast.AugAssign(
                    target=node.target,
                    op=AUGASSIGN_MUTATIONS[op_cls](),
                    value=node.value,
                )
                _add(node, "aug_assign", ast.unparse(mutated_node))
            self.generic_visit(node)

        def visit_IfExp(self, node: ast.IfExp) -> None:
            _add(
                node,
                "ternary_swap",
                f"({ast.unparse(node.orelse)} if {ast.unparse(node.test)} else {ast.unparse(node.body)})",
            )
            self.generic_visit(node)

        def visit_Break(self, node: ast.Break) -> None:
            _add(node, "loop_control", "continue")

        def visit_Continue(self, node: ast.Continue) -> None:
            _add(node, "loop_control", "break")

        def visit_Constant(self, node: ast.Constant) -> None:
            if isinstance(node.value, bool):
                _add(node, "bool_const", "False" if node.value else "True")
            self.generic_visit(node)

    _Visitor().visit(tree)
    return mutants
