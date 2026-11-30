"""DAX Expression Formatter for pbip-doc.

Provides robust DAX formatting conforming to common industry standards (SQLBI / DAX Formatter style):
- Delegates lexical tokenization and comment stripping to pbip_doc.dax_lexer (Single Source of Truth).
- Cleans markdown/TMDL code fences (```dax).
- Prepends canonical entity signature header ([Measure] =, 'Table'[Column] =, 'Table' =, FUNCTION Name(...) =).
- Capitalizes standard DAX keywords and built-in functions.
- Enforces proper indentation (4 spaces per nesting level) and operator/comma spacing.
"""

import re
from collections.abc import Mapping
from typing import Dict, Iterable, List, Optional

from .dax_lexer import DaxToken, tokenize_dax, strip_dax_comments

# Fixed DAX core syntax keywords and interval / enum literals (not followed by parentheses)
DAX_SYNTAX_KEYWORDS = {
    # Structural statements
    "VAR", "RETURN",
    # Logical & Membership operators
    "IN", "NOT",
    # Sort orders
    "ASC", "DESC",
    # Standard Date / Time intervals (used as bare enum arguments in DATEDIFF, etc.)
    "SECOND", "MINUTE", "HOUR", "DAY", "WEEK", "MONTH", "QUARTER", "YEAR",
    # Literals
    "TRUE", "FALSE", "BLANK",
}

_PREFIX_KEYWORD_BEFORE_BRACKET = frozenset(("VAR", "RETURN", "IN", "NOT"))


def _clean_surrounding_backticks(code: str) -> str:
    """Strips markdown code fence backticks if present."""
    code = code.strip()
    if code.startswith("```"):
        code = re.sub(r'^```[a-zA-Z]*\r?\n?', '', code)
        code = re.sub(r'\r?\n?\s*```\s*$', '', code).strip()
    return code


def _strip_existing_signature(
    expression: str,
    name: Optional[str] = None,
    table_name: Optional[str] = None,
    entity_type: str = "measure",
) -> str:
    """Strips any existing signature (e.g. `[Total Sales] =` or `Total Sales =` or `'Table'[Col] =`)
    from the beginning of the expression to avoid duplicate headers.
    """
    expr = expression.strip()
    if not name:
        return expr

    patterns = []
    clean_name = name.strip("[]'\"")

    # Measure / column assignment patterns
    patterns.append(r'^\[' + re.escape(clean_name) + r'\]\s*=')
    patterns.append(r"^'" + re.escape(clean_name) + r"'\s*=")
    patterns.append(r'^' + re.escape(clean_name) + r'\s*=')
    if table_name:
        clean_tbl = table_name.strip("[]'\"")
        patterns.append(r"^'" + re.escape(clean_tbl) + r"'\s*\[" + re.escape(clean_name) + r"\]\s*=")
        patterns.append(r'^' + re.escape(clean_tbl) + r'\s*\[' + re.escape(clean_name) + r'\]\s*=')

    if entity_type == "function":
        patterns.append(r'^(?:FUNCTION\s+)?' + re.escape(clean_name) + r'(?:\s*\([^)]*\))?\s*=>')
        patterns.append(r'^(?:FUNCTION\s+)?' + re.escape(clean_name) + r'(?:\s*\([^)]*\))?\s*=')

    for pat in patterns:
        m = re.match(pat, expr, re.IGNORECASE)
        if m:
            expr = expr[m.end():].strip()
            break

    return expr


def _format_signature(
    name: Optional[str],
    entity_type: str = "measure",
    table_name: Optional[str] = None,
    parameters_signature: Optional[str] = None,
) -> str:
    """Builds the canonical header signature for the entity.

    Examples:
    - measure: `[Total Sales] =`
    - calculated_column: `'Opportunities'[Weeks Open] =`
    - calculated_table: `'Opportunity Calendar' =`
    - function: `FUNCTION ComplexCalc = (Param: type) =>`
    """
    if not name:
        return ""

    clean_name = name.strip("[]'\"")

    if entity_type == "measure":
        return f"[{clean_name}] ="

    elif entity_type in ("column", "calculated_column"):
        if table_name:
            clean_tbl = table_name.strip("[]'\"")
            return f"'{clean_tbl}'[{clean_name}] ="
        return f"[{clean_name}] ="

    elif entity_type in ("table", "calculated_table"):
        return f"'{clean_name}' ="

    elif entity_type == "function":
        if parameters_signature:
            sig = parameters_signature.strip()
            if sig.endswith("=>"):
                return f"FUNCTION {clean_name} = {sig}"
            else:
                return f"FUNCTION {clean_name} = {sig} =>"
        return f"FUNCTION {clean_name} ="

    return f"[{clean_name}] ="


def _get_prev_meaningful_token(tokens: List[DaxToken], idx: int) -> Optional[DaxToken]:
    i = idx - 1
    while i >= 0:
        if tokens[i].kind not in ("WHITESPACE", "NEWLINE", "COMMENT"):
            return tokens[i]
        i -= 1
    return None


def _get_next_meaningful_token(tokens: List[DaxToken], idx: int) -> Optional[DaxToken]:
    i = idx + 1
    n = len(tokens)
    while i < n:
        if tokens[i].kind not in ("WHITESPACE", "NEWLINE", "COMMENT"):
            return tokens[i]
        i += 1
    return None


def _normalize_known_udfs(known_udfs: Optional[Iterable[str]]) -> Dict[str, str]:
    """Normalizes known model UDF names into a {lowercase_name: canonical_name} lookup map."""
    if not known_udfs:
        return {}
    lookup: Dict[str, str] = {}
    if isinstance(known_udfs, Mapping):
        for k, v in known_udfs.items():
            key = str(k).strip().lower()
            val = str(v).strip() if v else str(k).strip()
            if key and val:
                lookup[key] = val
    else:
        for item in known_udfs:
            if item:
                clean = str(item).strip()
                if clean:
                    lookup[clean.lower()] = clean
    return lookup


def _format_tokens(
    tokens: List[DaxToken],
    known_udfs: Optional[Iterable[str]] = None,
) -> str:
    """Processes tokens to capitalize functions/keywords, normalize spacing and indentation."""
    # Step 1: Normalize casing and detect function calls without mutating input tokens
    variables = set()
    udf_lookup = _normalize_known_udfs(known_udfs)
    normalized: List[DaxToken] = []

    for idx, tok in enumerate(tokens):
        if tok.kind == "NUMBER":
            normalized.append(tok)
            continue

        if tok.kind == "WORD":
            # Check if preceded by VAR
            prev_tok = _get_prev_meaningful_token(tokens, idx)
            if prev_tok and prev_tok.kind == "WORD" and prev_tok.value.upper() == "VAR":
                variables.add(tok.value.lower())
                normalized.append(tok)
                continue

            # Check if followed by [ -> table name
            next_tok = _get_next_meaningful_token(tokens, idx)
            if next_tok and next_tok.kind == "BRACKET":
                normalized.append(tok)
                continue

            # If it's a variable reference, preserve casing
            if tok.value.lower() in variables:
                normalized.append(tok)
                continue

            # 1. Core DAX syntax keywords and bare literals
            upper_val = tok.value.upper()
            if upper_val in DAX_SYNTAX_KEYWORDS:
                normalized.append(DaxToken(tok.kind, upper_val, tok.start, tok.end))
                continue

            # 2. Structural DAX function invocation:
            # In DAX grammar, any identifier followed by '(' is syntactically a function call.
            # Known model UDFs preserve their canonical casing; standard/unrecognized DAX functions are uppercased.
            if next_tok and next_tok.kind == "LPAREN":
                lower_val = tok.value.lower()
                if lower_val in udf_lookup:
                    normalized.append(DaxToken(tok.kind, udf_lookup[lower_val], tok.start, tok.end))
                else:
                    normalized.append(DaxToken(tok.kind, upper_val, tok.start, tok.end))
                continue

        normalized.append(tok)

    # Step 2: Build formatted output with proper indentation
    has_newlines = any(t.kind == "NEWLINE" for t in normalized)
    has_var = any(t.kind == "WORD" and t.value == "VAR" for t in normalized)
    is_multiline = has_newlines or has_var

    if not is_multiline:
        return _render_inline(normalized)
    else:
        return _render_multiline(normalized)


def _is_unary_minus(meaningful: List[DaxToken], idx: int) -> bool:
    """Returns True if meaningful[idx] is a unary '-' operator."""
    tok = meaningful[idx]
    if tok.kind != "OPERATOR" or tok.value != "-":
        return False
    if idx == 0:
        return True
    prev = meaningful[idx - 1]
    if prev.kind in ("LPAREN", "LBRACE", "COMMA", "SEMI", "OPERATOR"):
        return True
    if prev.kind == "WORD" and prev.value in _PREFIX_KEYWORD_BEFORE_BRACKET:
        return True
    return False


def _render_inline(tokens: List[DaxToken]) -> str:
    """Renders a single line of tokens with canonical DAX spacing."""
    meaningful = [
        t for t in tokens if t.kind not in ("WHITESPACE", "NEWLINE", "COMMENT")
    ]
    if not meaningful:
        return ""

    out: List[str] = []

    for idx, tok in enumerate(meaningful):
        if idx > 0:
            prev_tok = meaningful[idx - 1]
            if prev_tok.kind == "AT":
                # Keep @ prefix attached to following identifier/bracket (e.g. @Param)
                pass
            elif _is_unary_minus(meaningful, idx - 1):
                # Keep unary '-' attached to its operand (e.g. -5, -1.5, -[Measure])
                pass
            elif tok.kind in ("COMMA", "SEMI"):
                pass
            elif tok.kind == "RPAREN":
                # No space inside empty parens ()
                if prev_tok.kind != "LPAREN":
                    out.append(" ")
            elif tok.kind == "RBRACE":
                # No space inside empty braces {}
                if prev_tok.kind != "LBRACE":
                    out.append(" ")
            elif tok.kind == "LPAREN":
                # Space before ( after function name, operator, separator, or opening brace
                if prev_tok.kind in ("WORD", "TABLE", "BRACKET", "OPERATOR", "COMMA", "SEMI", "LBRACE"):
                    out.append(" ")
            elif tok.kind == "LBRACE":
                out.append(" ")
            elif tok.kind == "BRACKET":
                # No space between TABLE/WORD and [ (e.g. Sales[Amount], 'Client''s Sales'[Amount])
                if prev_tok.kind == "TABLE":
                    pass
                elif prev_tok.kind == "WORD" and prev_tok.value not in _PREFIX_KEYWORD_BEFORE_BRACKET:
                    pass
                else:
                    out.append(" ")
            elif tok.kind == "OPERATOR":
                out.append(" ")
            else:
                # WORD, NUMBER, STRING, TABLE, AT, OTHER
                out.append(" ")

        out.append(tok.value)

    return "".join(out).strip()


def _render_multiline(tokens: List[DaxToken]) -> str:
    """Renders multiline DAX with clean 4-space indentation and aligned parens."""
    lines = []
    current_line = []
    indent_level = 0
    paren_depth_stack = []

    meaningful_tokens = [t for t in tokens if t.kind not in ("WHITESPACE", "COMMENT")]
    n = len(meaningful_tokens)
    idx = 0

    while idx < n:
        tok = meaningful_tokens[idx]

        if tok.kind == "NEWLINE":
            if current_line:
                lines.append((indent_level, current_line))
                current_line = []
            idx += 1
            continue

        # Handle VAR statement start
        if tok.kind == "WORD" and tok.value == "VAR":
            if current_line:
                lines.append((indent_level, current_line))
                current_line = []
            indent_level = 0
            current_line.append(tok)
            idx += 1
            continue

        # Handle RETURN statement start
        if tok.kind == "WORD" and tok.value == "RETURN":
            if current_line:
                lines.append((indent_level, current_line))
                current_line = []
            lines.append((0, [tok]))
            indent_level = 1
            idx += 1
            continue

        # Closing parenthesis on a line
        if tok.kind == "RPAREN":
            if paren_depth_stack:
                target_indent = paren_depth_stack.pop()
                if not current_line:
                    indent_level = target_indent

        if tok.kind == "LPAREN":
            paren_depth_stack.append(indent_level)

        current_line.append(tok)
        idx += 1

    if current_line:
        lines.append((indent_level, current_line))

    # Format each line using inline renderer with depth
    rendered_lines = []
    current_indent = 0
    indent_stack = []

    for raw_indent, line_toks in lines:
        if not line_toks:
            continue

        first = line_toks[0]
        # Adjust indent for closing parenthesis at start of line
        closing_count_at_start = 0
        for t in line_toks:
            if t.kind == "RPAREN":
                closing_count_at_start += 1
            else:
                break

        if closing_count_at_start > 0:
            for _ in range(closing_count_at_start):
                if indent_stack:
                    current_indent = indent_stack.pop()
                else:
                    current_indent = max(0, current_indent - 1)

        # RETURN and VAR start at 0
        if first.kind == "WORD" and first.value in ("VAR", "RETURN"):
            line_indent = 0
        elif first.kind == "OPERATOR" and first.value in ("&&", "||"):
            # Logical operator continuations are indented 1 level extra for readability
            line_indent = current_indent + 1
        else:
            line_indent = current_indent

        line_str = _render_inline(line_toks)
        rendered_lines.append(f"{'    ' * line_indent}{line_str}")

        # If line was RETURN, next line indents
        if first.kind == "WORD" and first.value == "RETURN":
            current_indent = 1
            continue

        # If line ended with VAR ... =, next line indents if multiline
        if (
            any(t.kind == "WORD" and t.value == "VAR" for t in line_toks)
            and line_toks[-1].kind == "OPERATOR"
            and line_toks[-1].value == "="
        ):
            current_indent = 1

        # Calculate net change in parentheses
        open_parens = sum(1 for t in line_toks if t.kind == "LPAREN")
        close_parens = sum(1 for t in line_toks if t.kind == "RPAREN")
        net_parens = open_parens - close_parens

        if net_parens > 0:
            for _ in range(net_parens):
                indent_stack.append(current_indent)
                current_indent += 1

    return "\n".join(rendered_lines)


def format_dax(
    expression: str,
    name: Optional[str] = None,
    entity_type: str = "measure",
    table_name: Optional[str] = None,
    parameters_signature: Optional[str] = None,
    known_udfs: Optional[Iterable[str]] = None,
) -> str:
    """Formats a DAX expression according to standard DAX conventions.

    Parameters:
    - expression: The raw DAX formula string.
    - name: The name of the measure, column, table, or function being defined.
    - entity_type: One of 'measure', 'column'/'calculated_column', 'table'/'calculated_table', or 'function'.
    - table_name: Parent table name (required for calculated columns, optional for measures).
    - parameters_signature: Parameters signature string for user-defined functions.
    - known_udfs: Optional iterable or mapping of model User-Defined Function names whose casing is preserved.

    Returns:
    The cleanly formatted DAX expression with comment stripping, normalized casing,
    4-space indentation, and canonical entity signature header.
    """
    if not expression or not expression.strip():
        sig = _format_signature(name, entity_type, table_name, parameters_signature)
        return f"{sig}\nBLANK ()" if sig else "BLANK ()"

    code = _clean_surrounding_backticks(expression)
    code = strip_dax_comments(code)
    code = _strip_existing_signature(code, name, table_name, entity_type)

    if not code:
        sig = _format_signature(name, entity_type, table_name, parameters_signature)
        return f"{sig}\nBLANK ()" if sig else "BLANK ()"

    tokens = tokenize_dax(code, include_trivia=True, include_comments=False)
    formatted_body = _format_tokens(tokens, known_udfs=known_udfs)

    sig = _format_signature(name, entity_type, table_name, parameters_signature)
    if sig:
        return f"{sig}\n{formatted_body}"
    return formatted_body
