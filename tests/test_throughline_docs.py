"""throughlineの文書間の参照と、READMEのモード一覧がSKILL.mdと一致することを検証する。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills/throughline"
REFERENCE = re.compile(r"references/[A-Za-z0-9_-]+\.md")
MODE_ROW = re.compile(r"^\| `([a-z]+)` \|", re.MULTILINE)


def section(text: str, heading: str) -> str:
    start = text.index(f"\n{heading}\n") + len(heading) + 2
    end = text.find("\n## ", start)
    return text[start:] if end == -1 else text[start:end]


class ThroughlineDocsTests(unittest.TestCase):
    def test_reference_targets_exist(self):
        for name in ("SKILL.md", "README.md"):
            text = (SKILL_DIR / name).read_text(encoding="utf-8")
            targets = set(REFERENCE.findall(text))
            self.assertTrue(targets, name)
            for target in sorted(targets):
                with self.subTest(document=name, target=target):
                    self.assertTrue((SKILL_DIR / target).is_file())

    def test_readme_modes_appear_in_skill(self):
        readme = (SKILL_DIR / "README.md").read_text(encoding="utf-8")
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        modes = MODE_ROW.findall(section(readme, "## モード"))
        self.assertTrue(modes)
        for mode in modes:
            with self.subTest(mode=mode):
                self.assertIn(f"`{mode}`", skill)


if __name__ == "__main__":
    unittest.main()
