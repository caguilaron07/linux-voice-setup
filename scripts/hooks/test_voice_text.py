"""Tests for voice_text.toSpeech. Run: python3 -m unittest discover -s scripts/hooks"""

import unittest

from voice_text import detailsSuffix, toSpeech


class ToSpeechTest(unittest.TestCase):
    def test_returns_empty_for_empty_input(self):
        self.assertEqual(toSpeech(""), "")
        self.assertEqual(toSpeech("   \n"), "")

    def test_keeps_a_short_plain_reply_unchanged(self):
        self.assertEqual(toSpeech("Done. The tests pass."), "Done. The tests pass.")

    def test_drops_fenced_code_and_flags_details(self):
        reply = "I fixed it.\n\n```ts\nconst a = 1;\n```\n"
        self.assertEqual(toSpeech(reply), f"I fixed it. {detailsSuffix}")

    def test_unterminated_fence_is_dropped(self):
        self.assertEqual(toSpeech("Here:\n```py\nprint(1)"), f"Here: {detailsSuffix}")

    def test_drops_tables_and_diffs(self):
        reply = "Summary below.\n| a | b |\n|---|---|\n| 1 | 2 |\n--- a/x\n+++ b/x\n@@ -1 +1 @@"
        self.assertEqual(toSpeech(reply), f"Summary below. {detailsSuffix}")

    def test_reduces_paths_to_base_names(self):
        reply = "I edited src/net/useWebRTCSession.ts and `/Users/me/repo/README.md`."
        self.assertEqual(toSpeech(reply), "I edited useWebRTCSession.ts and README.md.")

    def test_keeps_short_inline_identifiers(self):
        self.assertEqual(toSpeech("Call `parseDuration` first."), "Call parseDuration first.")

    def test_drops_long_inline_snippets(self):
        reply = "Run `npm run build && npm test -- --watch=false` now."
        self.assertEqual(toSpeech(reply), "Run now.")

    def test_replaces_urls_and_keeps_link_text(self):
        reply = "See [the docs](https://example.com/x) or https://example.com/y."
        self.assertEqual(toSpeech(reply), f"See the docs or a link. {detailsSuffix}")

    def test_limits_to_three_sentences(self):
        reply = "One. Two. Three. Four. Five."
        self.assertEqual(toSpeech(reply), f"One. Two. Three. {detailsSuffix}")

    def test_limits_length(self):
        reply = "word " * 200
        spoken = toSpeech(reply, maxChars=60)
        self.assertTrue(spoken.endswith(detailsSuffix))
        self.assertLessEqual(len(spoken), 60 + len(detailsSuffix) + 2)

    def test_strips_markdown_markers_and_bullets(self):
        reply = "## Result\n- **Fixed** the bug\n- Added a test"
        self.assertEqual(toSpeech(reply), "Result. Fixed the bug. Added a test.")

    def test_code_only_reply_says_details_on_screen(self):
        self.assertEqual(toSpeech("```\nls\n```"), detailsSuffix)


if __name__ == "__main__":
    unittest.main()
