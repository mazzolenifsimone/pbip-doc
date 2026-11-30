"""
Parser and Markdown Renderer for Power Query (M) Inline Tables (#table).
Extracts column schemas, data types, and row data from #table(...) definitions
using the Power Query M AST parser (m_parser.py), and formats them into clean,
valid GitHub Flavored Markdown tables.
100% Python Standard Library implementation.
"""

from typing import Dict, List, Optional, Any
from .m_parser import (
    parse_m,
    MNode,
    MLetExpr,
    MSectionDocument,
    MInvocationExpr,
    MItemAccessExpr,
    MFieldAccessExpr,
    MRecordExpr,
    MListExpr,
    MIdentifier,
    MLiteral,
    MFunctionExpr,
    MEachExpr,
    MIfExpr,
    MTryExpr,
    MMetadataExpr,
    MBinaryExpr,
    MUnaryExpr,
    MTypeExpr,
    MUnresolvedExpr,
)


class MInlineTable:
    """Represents a parsed Power Query M inline table (#table)."""

    def __init__(
        self,
        columns: List[str],
        column_types: Optional[Dict[str, str]] = None,
        rows: Optional[List[List[Any]]] = None,
        raw_snippet: str = "",
    ):
        self.columns = columns
        self.column_types = column_types or {}
        self.rows = rows or []
        self.raw_snippet = raw_snippet

    @property
    def column_count(self) -> int:
        return len(self.columns)

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "columns": self.columns,
            "column_types": self.column_types,
            "rows": self.rows,
            "column_count": self.column_count,
            "row_count": self.row_count,
            "raw_snippet": self.raw_snippet,
        }

    def to_markdown_table(self, max_rows: int = 50) -> str:
        """
        Renders the inline table as a GitHub Flavored Markdown table.
        Escapes pipes and sanitizes newlines to avoid table corruption.
        """
        if not self.columns:
            return "*(No columns defined for this inline table)*"

        def _clean_cell(val: Any) -> str:
            if val is None:
                return "*null*"
            s = str(val).replace("|", "\\|")
            s = " ".join(s.splitlines())
            return s if s else "*empty*"

        headers = []
        for col in self.columns:
            col_type = self.column_types.get(col)
            clean_col = str(col).replace("|", "\\|")
            if col_type:
                headers.append(f"`{clean_col}` <br><sub>*{col_type}*</sub>")
            else:
                headers.append(f"`{clean_col}`")

        lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join([":---"] * len(self.columns)) + " |",
        ]

        if not self.rows:
            lines.append("| " + " | ".join(["*(no rows)*"] * len(self.columns)) + " |")
            return "\n".join(lines)

        display_rows = self.rows[:max_rows]
        for row in display_rows:
            row_cells = []
            for idx in range(len(self.columns)):
                cell_val = row[idx] if idx < len(row) else None
                row_cells.append(_clean_cell(cell_val))
            lines.append("| " + " | ".join(row_cells) + " |")

        if len(self.rows) > max_rows:
            lines.append("")
            lines.append(f"*Showing first {max_rows} of {len(self.rows)} rows.*")

        return "\n".join(lines)


def parse_m_inline_table(m_code: str) -> Optional[MInlineTable]:
    """
    Parses `#table(...)` expressions in Power Query M code via AST (`m_parser.py`).
    Returns an MInlineTable object or None if no valid #table definition is found.
    """
    if not m_code or "#table" not in m_code:
        return None

    try:
        ast = parse_m(m_code)
    except Exception:
        return None

    table_node = _find_table_invocation(ast)
    if table_node is None or not table_node.arguments:
        return None

    raw_snippet = _ast_node_to_m_str(table_node)

    # Argument 1: Columns & Types (either `type table [...]` or `{"Col1", "Col2", ...}`)
    arg1 = table_node.arguments[0]
    columns: List[str] = []
    column_types: Dict[str, str] = {}

    if isinstance(arg1, MTypeExpr) and isinstance(arg1.details, MRecordExpr):
        for raw_cname, val_node in arg1.details.fields:
            c_name = _clean_identifier(raw_cname)
            if not c_name:
                continue
            columns.append(c_name)
            if isinstance(val_node, MLiteral) and val_node.literal_type == "null" and val_node.raw == "":
                c_type = ""
            else:
                c_type = _ast_node_to_m_str(val_node).strip()
            if c_type:
                column_types[c_name] = c_type
    elif isinstance(arg1, MListExpr):
        for item in arg1.items:
            if isinstance(item, MLiteral) and item.literal_type == "string":
                c_name = str(item.value)
            elif isinstance(item, MIdentifier):
                c_name = item.name
            else:
                c_name = _clean_identifier(_ast_node_to_m_str(item))
            if c_name:
                columns.append(c_name)

    # Argument 2: Rows (list of lists: { {r1c1, r1c2}, {r2c1, r2c2} })
    rows: List[List[Any]] = []
    if len(table_node.arguments) > 1:
        arg2 = table_node.arguments[1]
        if isinstance(arg2, MListExpr):
            for row_node in arg2.items:
                if isinstance(row_node, MListExpr):
                    rows.append([_ast_cell_value(cell) for cell in row_node.items])

    if not columns and not rows:
        return None

    return MInlineTable(
        columns=columns,
        column_types=column_types,
        rows=rows,
        raw_snippet=raw_snippet,
    )


def _find_table_invocation(node: Optional[MNode]) -> Optional[MInvocationExpr]:
    """Recursively locates the first `#table(...)` MInvocationExpr in an M AST."""
    if node is None:
        return None

    if isinstance(node, MInvocationExpr):
        if (
            isinstance(node.function, MLiteral)
            and node.function.literal_type == "intrinsic"
            and str(node.function.value).lower() == "#table"
        ):
            return node
        found = _find_table_invocation(node.function)
        if found:
            return found
        for arg in node.arguments:
            found = _find_table_invocation(arg)
            if found:
                return found
        return None

    if isinstance(node, MLetExpr):
        for step in node.steps:
            found = _find_table_invocation(step.value)
            if found:
                return found
        return _find_table_invocation(node.in_expr)

    if isinstance(node, MSectionDocument):
        for member in node.members:
            found = _find_table_invocation(member.expression)
            if found:
                return found
        return None

    if isinstance(node, MItemAccessExpr):
        return _find_table_invocation(node.target) or _find_table_invocation(node.item)

    if isinstance(node, MFieldAccessExpr):
        return _find_table_invocation(node.target)

    if isinstance(node, MRecordExpr):
        for _, val in node.fields:
            found = _find_table_invocation(val)
            if found:
                return found
        return None

    if isinstance(node, MListExpr):
        for item in node.items:
            found = _find_table_invocation(item)
            if found:
                return found
        return None

    if isinstance(node, MEachExpr):
        return _find_table_invocation(node.body)

    if isinstance(node, MFunctionExpr):
        return _find_table_invocation(node.body)

    if isinstance(node, MIfExpr):
        return (
            _find_table_invocation(node.condition)
            or _find_table_invocation(node.then_branch)
            or _find_table_invocation(node.else_branch)
        )

    if isinstance(node, MTryExpr):
        return _find_table_invocation(node.try_branch) or _find_table_invocation(node.otherwise_branch)

    if isinstance(node, MBinaryExpr):
        return _find_table_invocation(node.left) or _find_table_invocation(node.right)

    if isinstance(node, MUnaryExpr):
        return _find_table_invocation(node.operand)

    if isinstance(node, MMetadataExpr):
        return _find_table_invocation(node.expr) or _find_table_invocation(node.metadata)

    return None


def _clean_identifier(name: str) -> str:
    """Cleans Power Query identifier (e.g. #\"Col Name\", 'Col Name', or \"Col Name\")."""
    s = name.strip()
    if s.startswith('#"') and s.endswith('"') and len(s) >= 3:
        return s[2:-1].replace('""', '"')
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        return s[1:-1].replace('""', '"')
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1]
    return s


def _ast_node_to_m_str(node: Optional[MNode]) -> str:
    """Renders an M AST node back to clean M source text."""
    if node is None:
        return ""
    if isinstance(node, MLiteral):
        return str(node.raw if node.raw != "" else node.value)
    if isinstance(node, MIdentifier):
        return f'#"{node.name}"' if node.is_quoted else node.name
    if isinstance(node, MFieldAccessExpr):
        tgt = f"{_ast_node_to_m_str(node.target)}." if node.target else ""
        return f"{tgt}[{node.field_name}]"
    if isinstance(node, MItemAccessExpr):
        return f"{_ast_node_to_m_str(node.target)}{{{_ast_node_to_m_str(node.item)}}}"
    if isinstance(node, MRecordExpr):
        items = [f"{k} = {_ast_node_to_m_str(v)}" for k, v in node.fields]
        return f"[{', '.join(items)}]"
    if isinstance(node, MListExpr):
        items = [_ast_node_to_m_str(x) for x in node.items]
        return f"{{{', '.join(items)}}}"
    if isinstance(node, MInvocationExpr):
        fn_str = _ast_node_to_m_str(node.function)
        args_str = ", ".join(_ast_node_to_m_str(a) for a in node.arguments)
        return f"{fn_str}({args_str})"
    if isinstance(node, MBinaryExpr):
        return f"{_ast_node_to_m_str(node.left)} {node.operator} {_ast_node_to_m_str(node.right)}"
    if isinstance(node, MUnaryExpr):
        return f"{node.operator}{_ast_node_to_m_str(node.operand)}"
    if isinstance(node, MTypeExpr):
        prefix = "type " if getattr(node, "has_type_keyword", True) else ""
        base = f"{prefix}{node.type_name}".strip()
        if node.details is not None:
            return f"{base} {_ast_node_to_m_str(node.details)}"
        return base
    if isinstance(node, MUnresolvedExpr):
        return node.raw
    return str(node)


def _ast_cell_value(node: Optional[MNode]) -> Any:
    """Extracts a display/table cell value from an M AST expression node."""
    if node is None:
        return None

    if isinstance(node, MLiteral):
        if node.literal_type == "null":
            return None
        if node.literal_type == "boolean":
            return "true" if node.value else "false"
        if node.literal_type == "string":
            return node.value
        if node.literal_type == "number":
            return node.raw if node.raw != "" else str(node.value)
        return node.raw if node.raw != "" else str(node.value)

    if isinstance(node, MUnaryExpr) and node.operator in ("-", "+"):
        if isinstance(node.operand, MLiteral) and node.operand.literal_type == "number":
            num_raw = node.operand.raw if node.operand.raw != "" else str(node.operand.value)
            return num_raw if node.operator == "+" else f"-{num_raw}"

    if isinstance(node, MInvocationExpr) and isinstance(node.function, MLiteral):
        if node.function.literal_type == "intrinsic":
            fn_low = str(node.function.value).lower()
            args = node.arguments
            if fn_low == "#date" and len(args) == 3:
                if all(isinstance(a, MLiteral) and a.literal_type == "number" and isinstance(a.value, int) for a in args):
                    y, m, d = (int(a.value) for a in args)
                    return f"{y:04d}-{m:02d}-{d:02d}"
            elif fn_low == "#datetime" and len(args) == 6:
                if all(isinstance(a, MLiteral) and a.literal_type == "number" and isinstance(a.value, (int, float)) for a in args):
                    y, m, d, hh, mm = (int(a.value) for a in args[:5])
                    ss = int(args[5].value)
                    return f"{y:04d}-{m:02d}-{d:02d} {hh:02d}:{mm:02d}:{ss:02d}"

    return _ast_node_to_m_str(node)
