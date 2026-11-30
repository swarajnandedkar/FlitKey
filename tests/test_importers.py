from __future__ import annotations

import json
import unittest
from pathlib import Path

from text_expander.importers import (
    import_snippets_from_file,
    parse_autohotkey,
    parse_csv_tsv,
    parse_espanso_yaml,
    parse_json_snippets,
)


class ImportersTests(unittest.TestCase):
    def test_parse_espanso_yaml_single_and_multiple_triggers(self):
        sample = """
matches:
  - trigger: ":esp"
    replace: "Espanso test"
    label: "Espanso Label"
  - triggers: [":d1", ":d2"]
    replace: "Multi trigger text"
"""
        snippets = parse_espanso_yaml(sample)
        self.assertEqual(len(snippets), 3)
        self.assertEqual(snippets[0].keyword, ":esp")
        self.assertEqual(snippets[0].expansion_text, "Espanso test")
        self.assertEqual(snippets[0].label, "Espanso Label")
        self.assertEqual(snippets[1].keyword, ":d1")
        self.assertEqual(snippets[2].keyword, ":d2")

    def test_parse_autohotkey_hotstrings_and_hotkeys(self):
        sample = """
:*:btw::by the way
::email::test@example.com
^!a::Send, Hello World
"""
        snippets = parse_autohotkey(sample)
        self.assertEqual(len(snippets), 3)
        self.assertEqual(snippets[0].trigger_type, "keyword")
        self.assertEqual(snippets[0].keyword, "btw")
        self.assertEqual(snippets[0].expansion_text, "by the way")

        self.assertEqual(snippets[1].keyword, "email")
        self.assertEqual(snippets[1].expansion_text, "test@example.com")

        self.assertEqual(snippets[2].trigger_type, "hotkey")
        self.assertEqual(snippets[2].hotkey, "Ctrl+Alt+A")
        self.assertEqual(snippets[2].expansion_text, "Hello World")

    def test_parse_csv_tsv(self):
        sample = """Label,Trigger,Expansion
Greeting,:hello,Hello World!
Signature,:sig,Best regards, FlitKey Team
"""
        snippets = parse_csv_tsv(sample)
        self.assertEqual(len(snippets), 2)
        self.assertEqual(snippets[0].label, "Greeting")
        self.assertEqual(snippets[0].keyword, ":hello")
        self.assertEqual(snippets[0].expansion_text, "Hello World!")

    def test_parse_json_snippets(self):
        sample = """{
  "snippets": [
    {"label": "Test JSON", "keyword": ":jtest", "expansion_text": "JSON Output"}
  ]
}"""
        snippets = parse_json_snippets(sample)
        self.assertEqual(len(snippets), 1)
        self.assertEqual(snippets[0].label, "Test JSON")
        self.assertEqual(snippets[0].keyword, ":jtest")
        self.assertEqual(snippets[0].expansion_text, "JSON Output")

    def test_import_limits_file_size(self):
        import tempfile
        from text_expander.importers import MAX_IMPORT_FILE_SIZE

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("x" * (MAX_IMPORT_FILE_SIZE + 10))
            f_path = Path(f.name)

        try:
            with self.assertRaises(ValueError):
                import_snippets_from_file(f_path)
        finally:
            if f_path.exists():
                f_path.unlink()

    def test_import_limits_snippet_count_and_clamping(self):
        from text_expander.importers import (
            MAX_EXPANSION_LENGTH,
            MAX_KEYWORD_LENGTH,
            MAX_LABEL_LENGTH,
            MAX_SNIPPET_COUNT,
            sanitize_snippet,
        )
        from text_expander.models import Snippet

        oversized_snippet = Snippet(
            label="A" * (MAX_LABEL_LENGTH + 50),
            keyword="B" * (MAX_KEYWORD_LENGTH + 50),
            expansion_text="C" * (MAX_EXPANSION_LENGTH + 50),
        )
        sanitized = sanitize_snippet(oversized_snippet)
        self.assertEqual(len(sanitized.label), MAX_LABEL_LENGTH)
        self.assertEqual(len(sanitized.keyword), MAX_KEYWORD_LENGTH)
        self.assertEqual(len(sanitized.expansion_text), MAX_EXPANSION_LENGTH)

        # JSON with more than MAX_SNIPPET_COUNT
        items = [{"label": f"item{i}", "keyword": f":k{i}", "expansion_text": f"text{i}"} for i in range(1200)]
        sample = json.dumps({"snippets": items})
        snippets = parse_json_snippets(sample)
        self.assertLessEqual(len(snippets), MAX_SNIPPET_COUNT)

    def test_parse_espanso_yaml_errors_coercion_and_fallback_blocks(self):
        import builtins
        from unittest.mock import patch

        # Invalid YAML should not raise YAMLError
        invalid_yaml = "matches:\n  - trigger: \":ok\"\n    replace: [unclosed"
        self.assertIsInstance(parse_espanso_yaml(invalid_yaml), list)

        # Non-string fields coerced safely under PyYAML
        coerced_yaml = """
matches:
  - trigger: 123
    replace: 456
    label: 789
"""
        coerced = parse_espanso_yaml(coerced_yaml)
        self.assertEqual(len(coerced), 1)
        self.assertEqual(coerced[0].keyword, "123")
        self.assertEqual(coerced[0].expansion_text, "456")
        self.assertEqual(coerced[0].label, "789")

        # Fallback parser without PyYAML: multiline replace: |, vars: skipping, multiline triggers:
        complex_yaml = """
matches:
  - triggers:
      - ":a"
      - ":b"
    replace: |
      Line one
      Line two
  - trigger: ":date"
    replace: "Today {{d}}"
    vars:
      - name: d
        type: date
        params:
          format: "%Y-%m-%d"
  - trigger: ":after"
    replace: "Done"
"""
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "yaml":
                raise ImportError("no yaml")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=fake_import):
            fallback = parse_espanso_yaml(complex_yaml)

        self.assertEqual(len(fallback), 4)
        self.assertEqual([s.keyword for s in fallback], [":a", ":b", ":date", ":after"])
        self.assertEqual(fallback[0].expansion_text, "Line one\nLine two")
        self.assertEqual(fallback[2].expansion_text, "Today {{d}}")
        self.assertEqual(fallback[3].expansion_text, "Done")

    def test_parse_autohotkey_prefixes_plus_key_and_normalization(self):
        sample = """
<^>!a::Send, LeftRight
$*~^Return::Send, Submitted
^+::Send, PlusKey
^++::Send, ShiftPlusKey
"""
        snippets = parse_autohotkey(sample)
        self.assertEqual(len(snippets), 4)
        self.assertEqual(snippets[0].hotkey, "Ctrl+Alt+A")
        self.assertEqual(snippets[1].hotkey, "Ctrl+Enter")
        self.assertEqual(snippets[2].hotkey, "Ctrl++")
        self.assertEqual(snippets[3].hotkey, "Ctrl+Shift++")

    def test_parse_json_snippets_optional_label_validation_and_flags(self):
        sample = json.dumps(
            {
                "snippets": [
                    {
                        "keyword": ":wb",
                        "expansion_text": "word boundary",
                        "enabled": False,
                        "word_boundary": True,
                        "trigger_type": "invalid_type",
                    },
                    {
                        "hotkey": "Ctrl+Alt+K",
                        "trigger_type": "hotkey",
                        "expansion_text": "hk",
                        "word_boundary": True,
                    },
                ]
            }
        )
        snippets = parse_json_snippets(sample)
        self.assertEqual(len(snippets), 2)
        self.assertEqual(snippets[0].label, "Import: :wb")
        self.assertEqual(snippets[0].trigger_type, "keyword")
        self.assertFalse(snippets[0].enabled)
        self.assertTrue(snippets[0].word_boundary)

        self.assertEqual(snippets[1].label, "Import: Ctrl+Alt+K")
        self.assertEqual(snippets[1].trigger_type, "hotkey")
        self.assertFalse(snippets[1].word_boundary)


if __name__ == "__main__":
    unittest.main()
