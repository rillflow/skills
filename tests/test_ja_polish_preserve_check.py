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

    def test_number_after_unit_change_fails(self):
        for before, after in [("期限は12月24日です。", "期限は12月25日です。"),
                              ("再送は1日3回です。", "再送は1日5回です。"),
                              ("4月は-5%でした。", "4月は5%でした。")]:
            self.assertEqual(kinds(preserve_check.check(before, after), "失敗"),
                             ["数値の消失", "数値の追加"], before)

    def test_changed_code_and_decimal_fail(self):
        result = preserve_check.check("`a=1` を設定します。", "`a=2` を設定します。")
        self.assertEqual(kinds(result, "失敗"), ["コードの消失", "コードの追加"])
        result = preserve_check.check("設定例\n```\na=1\nb=2\n```\n", "設定例\n```\na=1\nb=3\n```\n")
        self.assertEqual(kinds(result, "失敗"), ["コードの消失", "コードの追加"])
        result = preserve_check.check("倍率は1.5です。", "倍率は15です。")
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

    def test_url_followed_by_japanese_is_same_url(self):
        result = preserve_check.check("詳細はhttps://example.com/a。", "詳細はhttps://example.com/aです。")
        self.assertEqual(result, {"失敗": [], "警告": []})

    def test_one_letter_identifier_change_fails(self):
        result = preserve_check.check("A案を採用します。", "B案を採用します。")
        self.assertEqual(kinds(result, "失敗"), ["識別子の消失", "識別子の追加"])

    def test_separator_change_keeps_numbers(self):
        for before, after in [("期限は2026-12-24です。", "期限は2026/12/24です。"),
                              ("2,3日中に返信します。", "2、3日中に返信します。"),
                              ("作業は10時-12時に行います。", "作業は10時から12時に行います。"),
                              ("GPT-4とGPT-5を比較しました。", "GPT-4およびGPT-5を比較しました。"),
                              ("費用は1,000円です。", "費用は1000円です。"),
                              ("差は\u22125%です。", "差は-5%です。"),
                              ("①②を確認します。", "①と②を確認します。")]:
            self.assertEqual(preserve_check.check(before, after)["失敗"], [], before)

    def test_meaning_change_without_tokens_is_not_reported(self):
        result = preserve_check.check("設定を変更してはならない。", "設定を変更しなければならない。")
        self.assertEqual(result, {"失敗": [], "警告": []})

    def test_fewer_occurrences_warns(self):
        result = preserve_check.check("上限は30件、下限も30件です。", "上限と下限は30件です。")
        self.assertEqual(result["失敗"], [])
        self.assertEqual(kinds(result, "警告"), ["数値の回数の減少"])

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cases = {"same": ("上限は30件です。", "上限は30件です。", 0),
                     "warn": ("上限は30件、下限も30件です。", "上限と下限は30件です。", 1),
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
            no_after = subprocess.run([sys.executable, str(SCRIPT), "--before", str(root / "same-b.md")],
                                      capture_output=True, text=True)
            self.assertEqual(no_after.returncode, 3)
            (root / "sjis.md").write_bytes("上限は30件です。".encode("cp932"))
            unreadable = subprocess.run([sys.executable, str(SCRIPT), "--before", str(root / "sjis.md"),
                                         "--after", str(root / "same-a.md")], capture_output=True, text=True)
            self.assertEqual(unreadable.returncode, 3)

    def test_tilde_fence_only_at_line_start(self):
        result = preserve_check.check("1. 設定\n   ~~~\n   a > 1\n   ~~~\n", "1. 設定\n   ~~~\n   a < 1\n   ~~~\n")
        self.assertEqual(kinds(result, "失敗"), ["コードの消失", "コードの追加"])
        result = preserve_check.check("了解です~~~ 明日やりますね~~~", "了解です~~~ 明日対応しますね~~~")
        self.assertEqual(result["失敗"], [])


if __name__ == "__main__":
    unittest.main()
