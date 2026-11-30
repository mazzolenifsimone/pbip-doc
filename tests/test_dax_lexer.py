"""Unit tests for pbip_doc.dax_lexer."""
import unittest

from pbip_doc.dax_lexer import (
    DaxToken,
    strip_dax_comments,
    tokenize_dax,
    unescape_dax_bracket,
    unescape_dax_table,
)


class TestDaxLexer(unittest.TestCase):

    def test_token_immutability_and_offsets(self):
        dax = "SUM(Sales[Amount])"
        tokens = tokenize_dax(dax)
        self.assertEqual(
            [(t.kind, t.value) for t in tokens],
            [
                ("WORD", "SUM"),
                ("LPAREN", "("),
                ("WORD", "Sales"),
                ("BRACKET", "[Amount]"),
                ("RPAREN", ")"),
            ],
        )
        for tok in tokens:
            self.assertEqual(dax[tok.start : tok.end], tok.value)
        with self.assertRaises(AttributeError):
            tokens[0].value = "OTHER"  # type: ignore[misc]

    def test_string_literals_with_escaped_quotes_and_comment_markers(self):
        dax = '"say ""hi"" // not comment -- still string /* keep */" + [Sales]'
        tokens = tokenize_dax(dax)
        self.assertEqual(tokens[0].kind, "STRING")
        self.assertEqual(
            tokens[0].value,
            '"say ""hi"" // not comment -- still string /* keep */"',
        )
        self.assertEqual(tokens[1].kind, "OPERATOR")
        self.assertEqual(tokens[1].value, "+")
        self.assertEqual(tokens[2].kind, "BRACKET")
        self.assertEqual(tokens[2].value, "[Sales]")

    def test_escaped_table_and_bracket_identifiers(self):
        dax = "'Client''s Sales'[Col]]1]"
        tokens = tokenize_dax(dax)
        self.assertEqual(len(tokens), 2)
        self.assertEqual(tokens[0].kind, "TABLE")
        self.assertEqual(tokens[0].value, "'Client''s Sales'")
        self.assertEqual(tokens[1].kind, "BRACKET")
        self.assertEqual(tokens[1].value, "[Col]]1]")

        self.assertEqual(unescape_dax_table(tokens[0].value), "Client's Sales")
        self.assertEqual(unescape_dax_bracket(tokens[1].value), "Col]1")

    def test_numbers_integers_decimals_leading_dot_and_scientific(self):
        dax = "42 + 3.14 + .5 + 1e5 + 2.5E-3 + 1e+2"
        tokens = tokenize_dax(dax)
        numbers = [t.value for t in tokens if t.kind == "NUMBER"]
        self.assertEqual(numbers, ["42", "3.14", ".5", "1e5", "2.5E-3", "1e+2"])

    def test_trailing_dot_not_absorbed_into_number_or_word(self):
        tokens_num = tokenize_dax("42.foo")
        self.assertEqual(
            [(t.kind, t.value) for t in tokens_num],
            [("NUMBER", "42"), ("OTHER", "."), ("WORD", "foo")],
        )
        tokens_word = tokenize_dax("FactSales.")
        self.assertEqual(
            [(t.kind, t.value) for t in tokens_word],
            [("WORD", "FactSales"), ("OTHER", ".")],
        )

    def test_dotted_function_names_and_punctuation(self):
        dax = "PERCENTILEX.INC(Sales; @Param, {1, 2}) => STDEVX.S(Sales, [X])"
        tokens = tokenize_dax(dax)
        pairs = [(t.kind, t.value) for t in tokens]
        self.assertIn(("WORD", "PERCENTILEX.INC"), pairs)
        self.assertIn(("SEMI", ";"), pairs)
        self.assertIn(("AT", "@"), pairs)
        self.assertIn(("LBRACE", "{"), pairs)
        self.assertIn(("RBRACE", "}"), pairs)
        self.assertIn(("OPERATOR", "=>"), pairs)
        self.assertIn(("WORD", "STDEVX.S"), pairs)

    def test_multi_char_and_single_char_operators(self):
        dax = "a && b || c <= d >= e <> f == g => h : i + j - k * l / m ^ n & o"
        tokens = tokenize_dax(dax)
        ops = [t.value for t in tokens if t.kind == "OPERATOR"]
        self.assertEqual(
            ops,
            ["&&", "||", "<=", ">=", "<>", "==", "=>", ":", "+", "-", "*", "/", "^", "&"],
        )

    def test_trivia_and_comments_flags(self):
        dax = "  // line1\r\nSUM(Sales[Amount])\t-- line2\n/* block\ncomment */"
        # Default: no trivia, no comments
        core = tokenize_dax(dax, include_trivia=False, include_comments=False)
        self.assertEqual(
            [(t.kind, t.value) for t in core],
            [
                ("WORD", "SUM"),
                ("LPAREN", "("),
                ("WORD", "Sales"),
                ("BRACKET", "[Amount]"),
                ("RPAREN", ")"),
            ],
        )

        # With trivia and comments: round-trip reconstructs exact source
        full = tokenize_dax(dax, include_trivia=True, include_comments=True)
        self.assertEqual("".join(t.value for t in full), dax)
        comment_vals = [t.value for t in full if t.kind == "COMMENT"]
        self.assertEqual(comment_vals, ["// line1", "-- line2", "/* block\ncomment */"])
        newline_vals = [t.value for t in full if t.kind == "NEWLINE"]
        self.assertEqual(newline_vals, ["\r\n", "\n"])

        # strip_dax_comments preserves trivia & removes comments
        stripped = strip_dax_comments(dax)
        self.assertEqual(stripped, "  \r\nSUM(Sales[Amount])\t\n")

    def test_resilience_on_unclosed_constructs_at_eof(self):
        cases = [
            ('"unclosed string', "STRING"),
            ("'unclosed table", "TABLE"),
            ("[unclosed bracket", "BRACKET"),
            ("/* unclosed block comment", "COMMENT"),
            ("// line comment at eof", "COMMENT"),
            ("-- dash comment at eof", "COMMENT"),
        ]
        for raw, expected_kind in cases:
            tokens = tokenize_dax(raw, include_trivia=True, include_comments=True)
            self.assertEqual(len(tokens), 1, msg=f"Failed for {raw!r}")
            self.assertEqual(tokens[0].kind, expected_kind)
            self.assertEqual(tokens[0].value, raw)

        # Unclosed identifiers unescape without raising
        self.assertEqual(unescape_dax_table("'Client''s"), "Client's")
        self.assertEqual(unescape_dax_bracket("[Col]]1"), "Col]1")
        self.assertEqual(unescape_dax_table("'"), "")
        self.assertEqual(unescape_dax_bracket("["), "")


if __name__ == "__main__":
    unittest.main()
