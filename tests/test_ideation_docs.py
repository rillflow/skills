"""ideationスキルの道具IDが、カタログ・道具の全体像・分析手順の間で一致することを検査する。"""

import json
import re
import unittest
from pathlib import Path


REFERENCES = Path(__file__).resolve().parents[1] / "skills" / "ideation" / "references"
TABLE_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|")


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


if __name__ == "__main__":
    unittest.main()
