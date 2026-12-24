"""ja-polishの清書前後を比べるscripts/preserve_check.pyを検査する。"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "ja-polish" / "scripts" / "preserve_check.py"
spec = importlib.util.spec_from_file_location("preserve_check", SCRIPT)
preserve_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preserve_check)


def kinds(result, level):
    return [item["種類"] for item in result[level]]


class PreserveCheckTest(unittest.TestCase):
    def test_same_text_passes(self):
        text = "上限は30件です。超えた場合は `retry_count` を確認してください。"
        self.assertEqual(preserve_check.check(text, text), {"失敗": [], "警告": []})

    def test_polished_text_keeping_meaning_passes(self):
        before = "ちょっと遅いかなと思っています。直して頂けると助かります。"
        after = "やや遅いのではないかと考えています。修正していただけると助かります。"
        self.assertEqual(preserve_check.check(before, after), {"失敗": [], "警告": []})

    def test_changed_number_fails(self):
        result = preserve_check.check("上限は30件です。", "上限は300件です。")
        self.assertEqual(kinds(result, "失敗"), ["数値の消失", "数値の追加"])

    def test_fullwidth_number_is_same_number(self):
        result = preserve_check.check("上限は３０件です。", "上限は30件です。")
        self.assertEqual(result["失敗"], [])

    def test_removed_url_and_identifier_fail(self):
        before = "手順は https://example.com/a を参照し、max_retries を変更します。"
        after = "手順を参照し、設定を変更します。"
        self.assertEqual(kinds(preserve_check.check(before, after), "失敗"),
                         ["URLの消失", "識別子の消失"])

    def test_added_identifier_fails(self):
        result = preserve_check.check("設定を変更します。", "設定timeoutを変更します。")
        self.assertEqual(kinds(result, "失敗"), ["識別子の追加"])

    def test_lost_hedge_warns(self):
        result = preserve_check.check("原因は設定にあるかもしれません。", "原因は設定にあります。")
        self.assertEqual(result["失敗"], [])
        self.assertIn("推量の語の消失", kinds(result, "警告"))

    def test_lost_obligation_and_condition_warn(self):
        before = "失敗した場合は、管理者に連絡する必要があります。"
        after = "失敗したら管理者に連絡します。"
        found = kinds(preserve_check.check(before, after), "警告")
        self.assertIn("義務の語の消失", found)
        self.assertNotIn("条件の語の消失", found)

    def test_deleted_sentence_warns(self):
        before = "移行は完了しました。残りは権限の確認だけです。"
        after = "移行は完了しました。"
        self.assertEqual(kinds(preserve_check.check(before, after), "警告"), ["対応する文なし"])

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cases = {"same": ("上限は30件です。", "上限は30件です。", 0),
                     "warn": ("遅いかもしれません。", "遅いです。", 1),
                     "fail": ("上限は30件です。", "上限は31件です。", 2)}
            for name, (before, after, code) in cases.items():
                (root / f"{name}-b.md").write_text(before, encoding="utf-8")
                (root / f"{name}-a.md").write_text(after, encoding="utf-8")
                done = subprocess.run([sys.executable, str(SCRIPT), "--before", str(root / f"{name}-b.md"),
                                       "--after", str(root / f"{name}-a.md")], capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
            missing = subprocess.run([sys.executable, str(SCRIPT), "--before", str(root / "none.md"),
                                      "--after", str(root / "same-a.md")], capture_output=True, text=True)
            self.assertEqual(missing.returncode, 3)


if __name__ == "__main__":
    unittest.main()
