import unittest
from pathlib import Path
from text_expander.models import Snippet
from text_expander.packs import (
    get_builtin_packs_dir,
    list_available_packs,
    load_pack_snippets,
    merge_pack_snippets,
)


class TestExpansionPacks(unittest.TestCase):
    def test_list_builtin_packs(self):
        packs = list_available_packs()
        pack_ids = {p.pack_id for p in packs}
        expected_ids = {"ai_prompts", "developer", "artist", "support", "sysadmin", "productivity"}
        self.assertTrue(expected_ids.issubset(pack_ids), f"Missing pack IDs. Found: {pack_ids}")

    def test_load_ai_prompts_pack(self):
        builtin_dir = get_builtin_packs_dir()
        ai_pack_file = builtin_dir / "ai_prompts.json"
        self.assertTrue(ai_pack_file.exists())

        snippets = load_pack_snippets(ai_pack_file)
        self.assertGreaterEqual(len(snippets), 10)
        keywords = {s.keyword for s in snippets}
        self.assertIn(":airole", keywords)
        self.assertIn(":aixplain", keywords)
        self.assertIn(":airefactor", keywords)

    def test_platform_filtering(self):
        builtin_dir = get_builtin_packs_dir()
        dev_pack_file = builtin_dir / "developer.json"

        # Load for linux
        linux_snippets = load_pack_snippets(dev_pack_file, target_platform="linux")
        linux_keywords = {s.keyword for s in linux_snippets}
        self.assertIn(":shebang", linux_keywords)
        self.assertNotIn(":pshead", linux_keywords)

        # Load for windows
        win_snippets = load_pack_snippets(dev_pack_file, target_platform="win32")
        win_keywords = {s.keyword for s in win_snippets}
        self.assertIn(":pshead", win_keywords)
        self.assertNotIn(":shebang", win_keywords)

        # Load for all
        all_snippets = load_pack_snippets(dev_pack_file, target_platform="all")
        all_keywords = {s.keyword for s in all_snippets}
        self.assertIn(":shebang", all_keywords)
        self.assertIn(":pshead", all_keywords)

    def test_merge_snippets_deduplication(self):
        existing = [
            Snippet(label="My Custom Commit", trigger_type="keyword", keyword=":gcm", expansion_text="custom commit")
        ]
        builtin_dir = get_builtin_packs_dir()
        dev_pack_file = builtin_dir / "developer.json"
        new_snippets = load_pack_snippets(dev_pack_file, target_platform="all")

        merged, added_count = merge_pack_snippets(existing, new_snippets)
        self.assertEqual(len(merged), len(existing) + len(new_snippets) - 1)
        self.assertEqual(merged[0].expansion_text, "custom commit")

    def test_merge_snippets_deduplication_normalized_hotkeys(self):
        existing = [
            Snippet(label="Terminal", trigger_type="hotkey", hotkey="ctrl+alt+t", expansion_text="terminal 1")
        ]
        new_snippets = [
            Snippet(label="Open Terminal", trigger_type="hotkey", hotkey="Control + Alt + T", expansion_text="terminal 2")
        ]
        merged, added_count = merge_pack_snippets(existing, new_snippets)
        self.assertEqual(added_count, 0)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].expansion_text, "terminal 1")

    def test_pack_snippets_carry_provenance_and_round_trip(self):
        snippets = load_pack_snippets(get_builtin_packs_dir() / "developer.json", target_platform="all")
        self.assertTrue(all(s.pack_id == "developer" for s in snippets))
        restored = Snippet.from_dict(snippets[0].to_dict())
        self.assertEqual(restored.pack_id, "developer")
        self.assertEqual(Snippet.from_dict({"label": "mine", "expansion_text": "x"}).pack_id, "")

    def test_load_pack_snippets_coerces_non_strings_and_preserves_word_boundary(self):
        import json
        import tempfile

        payload = {
            "pack_id": "custom",
            "snippets": [
                {
                    "platform": None,
                    "label": 123,
                    "keyword": 456,
                    "trigger_type": "bogus",
                    "expansion_text": 789,
                    "word_boundary": True,
                    "enabled": False,
                }
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(payload, handle)
            path = Path(handle.name)
        try:
            snippets = load_pack_snippets(path, target_platform="all")
        finally:
            if path.exists():
                path.unlink()

        self.assertEqual(len(snippets), 1)
        self.assertEqual(snippets[0].label, "123")
        self.assertEqual(snippets[0].keyword, "456")
        self.assertEqual(snippets[0].expansion_text, "789")
        self.assertEqual(snippets[0].trigger_type, "keyword")
        self.assertTrue(snippets[0].word_boundary)
        self.assertFalse(snippets[0].enabled)


if __name__ == "__main__":
    unittest.main()
