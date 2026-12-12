"""ideationスキルの道具IDが、カタログ・道具の全体像・分析手順の間で一致することを検査する。"""

import json
import re
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills" / "ideation"
REFERENCES = SKILL_ROOT / "references"
TABLE_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|")
MARKDOWN_LINK = re.compile(r"\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$")


def heading_anchor(title: str) -> str:
    """GitHubの見出しanchorと同じ規則で、記号を除き空白をハイフンにする。"""
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", title.strip().lower()))


def anchors(path: Path) -> set[str]:
    in_code = False
    result: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            in_code = not in_code
            continue
        matched = None if in_code else HEADING.match(line)
        if matched:
            result.add(heading_anchor(matched.group(1)))
    return result


def id_table_rows(path: Path) -> list[str]:
    """見出し行の先頭列が`ID`である表から、先頭列の値を出現順に返す。"""
    identifiers: list[str] = []
    in_id_table = False
    for line in path.read_text(encoding="utf-8").splitlines():
        matched = TABLE_ROW.match(line)
        if matched is None:
            in_id_table = False
            continue
        cell = matched.group(1)
        if cell == "ID":
            in_id_table = True
        elif in_id_table and not set(cell) <= {"-", ":"}:
            identifiers.append(cell)
    return identifiers


class IdeationToolIdTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads((REFERENCES / "triz-catalog.json").read_text(encoding="utf-8"))
        cls.catalog_tools = catalog["tools"]
        cls.map_tools = id_table_rows(REFERENCES / "triz-map.md")
        cls.analysis_tools = id_table_rows(REFERENCES / "analysis.md")

    def test_tables_are_found(self):
        self.assertTrue(self.map_tools)
        self.assertTrue(self.analysis_tools)

    def test_ids_are_not_duplicated(self):
        for name, identifiers in (
            ("triz-catalog.json", self.catalog_tools),
            ("triz-map.md", self.map_tools),
            ("analysis.md", self.analysis_tools),
        ):
            with self.subTest(source=name):
                self.assertEqual(len(identifiers), len(set(identifiers)))

    def test_map_lists_exactly_the_catalog_tools(self):
        self.assertEqual(set(self.catalog_tools), set(self.map_tools))

    def test_analysis_uses_only_catalog_tools(self):
        self.assertLessEqual(set(self.analysis_tools), set(self.catalog_tools))

    def test_analysis_uses_the_eleven_tools_it_declares(self):
        self.assertEqual(11, len(self.analysis_tools))


class IdeationLinkTest(unittest.TestCase):
    def test_relative_markdown_links_resolve_to_files_and_headings(self):
        broken = []
        for document in sorted(SKILL_ROOT.rglob("*.md")):
            for target in MARKDOWN_LINK.findall(document.read_text(encoding="utf-8")):
                if re.match(r"^[a-z]+:", target):
                    continue
                path_part, _, anchor = target.partition("#")
                resolved = (document.parent / path_part).resolve() if path_part else document
                if not resolved.exists():
                    broken.append(f"{document.relative_to(SKILL_ROOT)}: {target}")
                elif anchor and resolved.suffix == ".md" and anchor not in anchors(resolved):
                    broken.append(f"{document.relative_to(SKILL_ROOT)}: {target} (anchor)")
        self.assertEqual([], broken)


if __name__ == "__main__":
    unittest.main()
