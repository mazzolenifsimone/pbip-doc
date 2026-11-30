"""DAX (Data Analysis Expressions) Lexical Analyzer.

Single Source of Truth lexer for DAX formulas in pbip-doc.
100% Python Standard Library implementation (Python >= 3.8), zero external
runtime dependencies, stateless, and decoupled from the semantic model.

Provides:
- DaxToken: lightweight immutable token representation (kind, value, start, end)
- tokenize_dax(): single-pass O(N) character scanner
- unescape_dax_table(): unescapes single-quoted table identifiers ('Client''s Sales')
- unescape_dax_bracket(): unescapes bracketed identifiers ([Col]]1])
- strip_dax_comments(): strips //, --, and /* ... */ comments using the lexer
"""

from typing import List


_MULTI_CHAR_OPERATORS = frozenset(("&&", "||", "<=", ">=", "<>", "==", "=>"))
_SINGLE_CHAR_OPERATORS = frozenset(("=", "<", ">", "+", "-", "*", "/", "^", "&", ":"))
_PUNCTUATION_KINDS = {
    "(": "LPAREN",
    ")": "RPAREN",
    "{": "LBRACE",
    "}": "RBRACE",
    ",": "COMMA",
    ";": "SEMI",
    "@": "AT",
}


class DaxToken:
    """Lightweight immutable lexical token produced by tokenize_dax()."""

    __slots__ = ("kind", "value", "start", "end")

    def __init__(self, kind: str, value: str, start: int = 0, end: int = 0) -> None:
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("DaxToken is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("DaxToken is immutable")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, DaxToken):
            return NotImplemented
        return (
            self.kind == other.kind
            and self.value == other.value
            and self.start == other.start
            and self.end == other.end
        )

    def __hash__(self) -> int:
        return hash((self.kind, self.value, self.start, self.end))

    def __repr__(self) -> str:
        return f"DaxToken({self.kind!r}, {self.value!r}, {self.start}, {self.end})"


def tokenize_dax(
    dax: str,
    include_trivia: bool = False,
    include_comments: bool = False,
) -> List[DaxToken]:
    """Tokenizes a DAX expression in a single O(N) pass.

    Safe on malformed or unclosed constructs (strings, identifiers, block comments)
    reaching EOF without ever entering an infinite loop.

    Token kinds:
    - NEWLINE: \\r\\n, \\n, \\r (emitted when include_trivia=True)
    - WHITESPACE: run of ' ' and '\\t' (emitted when include_trivia=True)
    - COMMENT: //..., --..., /* ... */ (emitted when include_comments=True)
    - STRING: "..." with "" escape
    - TABLE: '...' with '' escape
    - BRACKET: [...] with ]] escape
    - NUMBER: integers, decimals (42, 3.14, .5), scientific notation (1e5, 2.5E-3)
    - WORD: identifiers / keywords / dotted function names (SUMX, PERCENTILEX.INC)
    - LPAREN, RPAREN, LBRACE, RBRACE, COMMA, SEMI, AT
    - OPERATOR: multi-char (&&, ||, <=, >=, <>, ==, =>) and single-char (=, <, >, +, -, *, /, ^, &, :)
    - OTHER: any remaining single character
    """
    if not dax:
        return []

    tokens: List[DaxToken] = []
    i = 0
    n = len(dax)

    while i < n:
        ch = dax[i]

        # 1. Newlines (\r\n, \n, \r)
        if ch == "\r" or ch == "\n":
            start = i
            if ch == "\r" and i + 1 < n and dax[i + 1] == "\n":
                i += 2
            else:
                i += 1
            if include_trivia:
                tokens.append(DaxToken("NEWLINE", dax[start:i], start, i))
            continue

        # 2. Horizontal whitespace (' ', '\t')
        if ch == " " or ch == "\t":
            start = i
            i += 1
            while i < n and (dax[i] == " " or dax[i] == "\t"):
                i += 1
            if include_trivia:
                tokens.append(DaxToken("WHITESPACE", dax[start:i], start, i))
            continue

        # 3. Comments: //, --, /* ... */
        if ch == "/" and i + 1 < n:
            nxt = dax[i + 1]
            if nxt == "/":
                start = i
                i += 2
                while i < n and dax[i] != "\r" and dax[i] != "\n":
                    i += 1
                if include_comments:
                    tokens.append(DaxToken("COMMENT", dax[start:i], start, i))
                continue
            if nxt == "*":
                start = i
                i += 2
                while i < n:
                    if dax[i] == "*" and i + 1 < n and dax[i + 1] == "/":
                        i += 2
                        break
                    i += 1
                if include_comments:
                    tokens.append(DaxToken("COMMENT", dax[start:i], start, i))
                continue

        if ch == "-" and i + 1 < n and dax[i + 1] == "-":
            start = i
            i += 2
            while i < n and dax[i] != "\r" and dax[i] != "\n":
                i += 1
            if include_comments:
                tokens.append(DaxToken("COMMENT", dax[start:i], start, i))
            continue

        # 4. Double-quoted string literal "..." with "" escape
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if dax[i] == '"':
                    if i + 1 < n and dax[i + 1] == '"':
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
            tokens.append(DaxToken("STRING", dax[start:i], start, i))
            continue

        # 5. Single-quoted table identifier '...' with '' escape
        if ch == "'":
            start = i
            i += 1
            while i < n:
                if dax[i] == "'":
                    if i + 1 < n and dax[i + 1] == "'":
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
            tokens.append(DaxToken("TABLE", dax[start:i], start, i))
            continue

        # 6. Bracketed identifier [...] with ]] escape
        if ch == "[":
            start = i
            i += 1
            while i < n:
                if dax[i] == "]":
                    if i + 1 < n and dax[i + 1] == "]":
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
            tokens.append(DaxToken("BRACKET", dax[start:i], start, i))
            continue

        # 7. Numeric literal (42, 3.14, .5, 1e5, 2.5E-3)
        if ch.isdigit() or (ch == "." and i + 1 < n and dax[i + 1].isdigit()):
            start = i
            if ch == ".":
                i += 1
                while i < n and dax[i].isdigit():
                    i += 1
            else:
                i += 1
                while i < n and dax[i].isdigit():
                    i += 1
                if i < n and dax[i] == "." and i + 1 < n and dax[i + 1].isdigit():
                    i += 1
                    while i < n and dax[i].isdigit():
                        i += 1

            # Optional scientific notation exponent (e/E followed by optional +/- and digits)
            if i < n and (dax[i] == "e" or dax[i] == "E"):
                exp_pos = i + 1
                if exp_pos < n and (dax[exp_pos] == "+" or dax[exp_pos] == "-"):
                    exp_pos += 1
                if exp_pos < n and dax[exp_pos].isdigit():
                    i = exp_pos + 1
                    while i < n and dax[i].isdigit():
                        i += 1

            tokens.append(DaxToken("NUMBER", dax[start:i], start, i))
            continue

        # 8. Identifier / keyword / dotted function name (SUMX, PERCENTILEX.INC)
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n:
                c = dax[i]
                if c.isalnum() or c == "_":
                    i += 1
                elif c == "." and i + 1 < n and (dax[i + 1].isalnum() or dax[i + 1] == "_"):
                    i += 1
                else:
                    break
            tokens.append(DaxToken("WORD", dax[start:i], start, i))
            continue

        # 9. Structural punctuation
        punct_kind = _PUNCTUATION_KINDS.get(ch)
        if punct_kind is not None:
            tokens.append(DaxToken(punct_kind, ch, i, i + 1))
            i += 1
            continue

        # 10. Operators (multi-char checked before single-char)
        if i + 1 < n and dax[i : i + 2] in _MULTI_CHAR_OPERATORS:
            tokens.append(DaxToken("OPERATOR", dax[i : i + 2], i, i + 2))
            i += 2
            continue

        if ch in _SINGLE_CHAR_OPERATORS:
            tokens.append(DaxToken("OPERATOR", ch, i, i + 1))
            i += 1
            continue

        # 11. Any other single character
        tokens.append(DaxToken("OTHER", ch, i, i + 1))
        i += 1

    return tokens


def unescape_dax_table(raw: str) -> str:
    """Removes outer single quotes from a DAX table literal and unescapes '' -> '."""
    if not raw:
        return ""
    if raw.startswith("'"):
        inner = raw[1:-1] if (len(raw) >= 2 and raw.endswith("'")) else raw[1:]
        return inner.replace("''", "'")
    return raw.replace("''", "'")


def unescape_dax_bracket(raw: str) -> str:
    """Removes outer square brackets from a DAX bracketed identifier and unescapes ]] -> ]."""
    if not raw:
        return ""
    if raw.startswith("["):
        inner = raw[1:-1] if (len(raw) >= 2 and raw.endswith("]")) else raw[1:]
        return inner.replace("]]", "]")
    return raw.replace("]]", "]")


def strip_dax_comments(dax: str) -> str:
    """Strips line comments (//, --) and block comments (/* ... */) from DAX code.

    Preserves text inside string literals ("..."), bracketed identifiers ([...]),
    and single-quoted table names ('...'), as well as original whitespace and newlines.
    """
    if not dax:
        return ""
    return "".join(
        t.value for t in tokenize_dax(dax, include_trivia=True, include_comments=False)
    )
