import contextlib
import importlib.util
import io
import json
import socket
import ssl
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse


class _FakeResponse:
    """urlopenのcontext manager契約だけを満たす応答。"""

    def __init__(self, body: bytes, headers: dict):
        self._body = body
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size: int = -1) -> bytes:
        return self._body if size < 0 else self._body[:size]


SCRIPT = Path(__file__).parents[1] / "skills" / "ideation" / "scripts" / "triz_sources.py"
SPEC = importlib.util.spec_from_file_location("triz_sources", SCRIPT)
triz_sources = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(triz_sources)


class TrizSourcesTest(unittest.TestCase):
    def test_html_extraction_keeps_links_images_and_tables_but_not_script_or_style(self):
        text = triz_sources.html_to_text(
            "<h2>Heading</h2><p>Read <a href='/source'>source</a>.</p>"
            "<img alt='diagram' src='images/a.png'><table><tr><th>A</th><td>B</td></tr></table>"
            "<script>ignore_me()</script><style>.hidden { display: none }</style>",
            "https://example.test/base/page/",
        )
        self.assertIn("## Heading", text)
        self.assertIn("[source](https://example.test/source)", text)
        self.assertIn("![diagram](https://example.test/base/page/images/a.png)", text)
        self.assertIn("| A | B |", text)
        self.assertNotIn("ignore_me", text)
        self.assertNotIn("display: none", text)

    def test_catalog_section_patterns_keep_all_expected_ids_and_nested_511_variants(self):
        catalog = triz_sources.load_catalog()
        principles_text = "\n".join(
            f"#### Principle {identifier}. Fixture {identifier}\nCondition {identifier}"
            for identifier in catalog["principles"]
        )
        standards_text = "\n".join(
            f"#### {identifier}. Fixture {identifier}\nCondition {identifier}"
            for identifier in catalog["standards"]
        )
        standards_text = standards_text.replace(
            "#### 5.1.2.",
            "##### 5.1.1.1. Nested condition\nNested body\n#### 5.1.2.",
        )
        principles = triz_sources.extract_sections(principles_text, triz_sources.PRINCIPLE_HEADING)
        standards = triz_sources.extract_sections(standards_text, triz_sources.STANDARD_HEADING)
        triz_sources.assert_catalog_sections(catalog, principles, "principles")
        triz_sources.assert_catalog_sections(catalog, standards, "standards")
        self.assertIn("Nested condition", standards["5.1.1"]["content"])
        self.assertNotIn("5.1.1.1", standards)

    def test_fetch_with_complete_fixture_and_incomplete_manifest_rejection(self):
        catalog = triz_sources.load_catalog()
        source_index = triz_sources.load_source_index()
        documents = []
        for indexed in source_index["documents"]:
            identifier = str(indexed["id"])
            content = "<h2>Fixture document</h2><p>ordinary body</p>"
            if identifier == "6023":
                content = "".join(
                    f"<h4>Principle {number}. Fixture {number}</h4><p>Condition {number}</p>"
                    for number in catalog["principles"]
                )
            if identifier == "8094":
                content = "".join(
                    f"<h4>{number}. Fixture {number}</h4><p>Condition {number}</p>"
                    for number in catalog["standards"]
                ).replace(
                    "<h4>5.1.2.",
                    "<h5>5.1.1.1. Nested condition</h5><p>Nested body</p><h4>5.1.2.",
                )
            documents.append({
                "id": int(identifier), "link": indexed["url"], "parent": int(indexed["parent"] or 0),
                "modified": indexed["modified"], "title": {"rendered": indexed["title"]},
                "content": {"rendered": content},
            })

        calls = []

        def fixture_fetch(url):
            calls.append(url)
            parsed = urlparse(url)
            if "wp-json" in url:
                page = int(parse_qs(parsed.query)["page"][0])
                selected = documents[:100] if page == 1 else documents[100:]
                return json.dumps(selected).encode(), {"content-type": "application/json; charset=utf-8", "x-wp-totalpages": "2"}
            part = int(parsed.path.rsplit("-", 1)[1].removesuffix(".asp"))
            html = (
                "prefix site UI<!--begin container_2-->"
                f"<h3>ЧАСТЬ {part}. Fixture</h3><p>ARIZ body {part}</p>"
                "<table><tr><td>field</td><td>resource</td></tr></table>"
                "<a href='/related'>related</a><img alt='diagram' src='/diagram.png'>"
                "<script>site_ui()</script><!--end container_2-->footer site UI"
            )
            return html.encode("cp1251"), {"content-type": "text/html; charset=windows-1251"}

        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            manifest = triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)
            self.assertTrue(manifest["complete"])
            self.assertEqual(103, manifest["document_count"])
            self.assertEqual(40, manifest["principle_count"])
            self.assertEqual(76, manifest["standard_count"])
            self.assertEqual(9, manifest["ariz_part_count"])
            self.assertEqual(40, len(triz_sources.read_group(cache, "principles", None)))
            self.assertEqual(76, len(triz_sources.read_group(cache, "standards", None)))
            self.assertEqual(9, len(triz_sources.read_group(cache, "ariz", None)))
            document = triz_sources.read_group(cache, "documents", "6023")
            self.assertIn("content", document)
            self.assertNotIn("content_html", document)
            standard = triz_sources.read_group(cache, "standards", "5.1.1")
            self.assertIn("Nested condition", standard["content"])
            ariz = triz_sources.read_group(cache, "ariz", "1")
            self.assertIn("![diagram](https://www.altshuller.ru/diagram.png)", ariz["content"])
            self.assertIn("| field | resource |", ariz["content"])
            self.assertNotIn("site_ui", ariz["content"])
            call_count = len(calls)
            triz_sources.fetch_cache(cache, refresh=False, fetcher=lambda _: self.fail("complete cache must not refetch"))
            self.assertEqual(call_count, len(calls))
            results = triz_sources.search_cache(cache, "Nested body")
            self.assertEqual("documents", results[0]["group"])

            # 既知のversion 1派生fileは、明示的なrefreshでだけ取り除く。
            triz_sources.write_json(cache / "raw" / "ariz85v-1.html.json", {"legacy": True})
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)
            self.assertFalse((cache / "raw" / "ariz85v-1.html.json").exists())

            # 欠損entryではreadもfetch再利用も拒否する。
            (cache / "principles" / "40.json").unlink()
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.read_group(cache, "principles", None)
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.fetch_cache(cache, refresh=False, fetcher=fixture_fetch)
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)

            # JSONとして読めても内容変更は以前のartifact hashで通さない。
            changed = cache / "standards" / "1.1.1.json"
            changed.write_bytes(changed.read_bytes() + b" ")
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.read_group(cache, "standards", "1.1.1")
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.fetch_cache(cache, refresh=False, fetcher=fixture_fetch)
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)

            # 改変したmanifestのcount、ID、hashは再利用しない。
            manifest = triz_sources.read_json(cache / "manifest.json")
            manifest["document_count"] = 102
            triz_sources.write_json(cache / "manifest.json", manifest)
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.read_group(cache, "principles", "1")
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.fetch_cache(cache, refresh=False, fetcher=fixture_fetch)
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)

            manifest = triz_sources.read_json(cache / "manifest.json")
            manifest["sources"][0]["id"] = "matriz-docs-tampered"
            triz_sources.write_json(cache / "manifest.json", manifest)
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.read_group(cache, "documents", "6023")
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)

            manifest = triz_sources.read_json(cache / "manifest.json")
            manifest["artifact_sha256"]["documents/6023.json"] = "0" * 64
            triz_sources.write_json(cache / "manifest.json", manifest)
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.search_cache(cache, "Fixture")
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.fetch_cache(cache, refresh=False, fetcher=fixture_fetch)

            # refresh失敗後は以前のartifactも再利用しない。
            def failed_fetch(_):
                raise OSError("controlled fetch failure")

            with self.assertRaises(OSError):
                triz_sources.fetch_cache(cache, refresh=True, fetcher=failed_fetch)
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.read_group(cache, "principles", "1")

    def test_fetch_rejects_duplicate_source_headings_and_marks_cache_incomplete(self):
        catalog = triz_sources.load_catalog()
        source_index = triz_sources.load_source_index()
        for group, document_id, heading_prefix in (
            ("principles", "6023", "Principle "),
            ("standards", "8094", ""),
        ):
            with self.subTest(group=group), tempfile.TemporaryDirectory() as temporary:
                documents = []
                for indexed in source_index["documents"]:
                    identifier = str(indexed["id"])
                    content = "<p>Fixture body</p>"
                    for source_group, source_id, prefix in (
                        ("principles", "6023", "Principle "),
                        ("standards", "8094", ""),
                    ):
                        if identifier == source_id:
                            content = "".join(
                                f"<h4>{prefix}{number}. Fixture</h4><p>Condition {number}</p>"
                                for number in catalog[source_group]
                            )
                    if identifier == document_id:
                        duplicate_id = catalog[group][0]
                        content += (
                            f"<h4>{heading_prefix}{duplicate_id}. Duplicate</h4>"
                            "<p>Different condition must not replace the first section.</p>"
                        )
                    documents.append({
                        "id": indexed["id"], "link": indexed["url"],
                        "title": {"rendered": indexed["title"]},
                        "content": {"rendered": content},
                    })

                def fixture_fetch(url):
                    if "wp-json" in url:
                        page = int(parse_qs(urlparse(url).query)["page"][0])
                        selected = documents[:100] if page == 1 else documents[100:]
                        return json.dumps(selected).encode(), {"content-type": "application/json"}
                    part = url.rsplit("-", 1)[1].removesuffix(".asp")
                    html = (
                        "<!--begin container_2-->"
                        f"<h3>ЧАСТЬ {part}. Fixture</h3><p>ARIZ body</p>"
                        "<!--end container_2-->"
                    )
                    return html.encode("cp1251"), {"content-type": "text/html; charset=windows-1251"}

                cache = Path(temporary) / "cache"
                with self.assertRaisesRegex(triz_sources.SourceFormatError, duplicate_id.replace(".", r"\.")):
                    triz_sources.fetch_cache(cache, refresh=True, fetcher=fixture_fetch)
                manifest = triz_sources.read_json(cache / "manifest.json")
                self.assertFalse(manifest["complete"])
                self.assertIn("SourceFormatError", manifest["error"])
                self.assertIn("重複", manifest["error"])
                self.assertIn(duplicate_id, manifest["error"])
                with self.assertRaises(triz_sources.CacheStateError):
                    triz_sources.read_group(cache, group, duplicate_id)


def _fixture_documents(extra_ids=(), drop_ids=()):
    """索引の全文書と、指定した索引外文書を持つMATRIZ REST応答の文書。"""
    catalog = triz_sources.load_catalog()
    source_index = triz_sources.load_source_index()
    sources = triz_sources.SECTION_SOURCE_DOCUMENTS
    documents = []
    for indexed in source_index["documents"]:
        identifier = str(indexed["id"])
        if identifier in drop_ids:
            continue
        content = "<p>Fixture body</p>"
        if identifier == sources["principles"]:
            content = "".join(
                f"<h4>Principle {number}. Fixture</h4><p>Condition {number}</p>"
                for number in catalog["principles"]
            )
        if identifier == sources["standards"]:
            content = "".join(
                f"<h4>{number}. Fixture</h4><p>Condition {number}</p>"
                for number in catalog["standards"]
            )
        documents.append({
            "id": int(identifier), "link": indexed["url"],
            "title": {"rendered": indexed["title"]}, "content": {"rendered": content},
        })
    for identifier in extra_ids:
        documents.append({
            "id": int(identifier), "link": f"https://wiki.matriz.org/docs/extra-{identifier}/",
            "title": {"rendered": f"Extra {identifier}"}, "content": {"rendered": "<p>Extra</p>"},
        })
    return documents


def _fixture_fetcher(documents, per_page=100, total_pages_header=True, calls=None):
    """per_pageごとにpageへ分け、WordPress RESTと同じくtotal pagesをheaderで返す。"""
    pages = [documents[start:start + per_page] for start in range(0, len(documents), per_page)]

    def fetch(url):
        if calls is not None:
            calls.append(url)
        if "wp-json" in url:
            page = int(parse_qs(urlparse(url).query)["page"][0])
            selected = pages[page - 1] if page <= len(pages) else []
            headers = {"content-type": "application/json; charset=utf-8"}
            if total_pages_header:
                headers["x-wp-totalpages"] = str(len(pages))
            return json.dumps(selected).encode(), headers
        part = url.rsplit("-", 1)[1].removesuffix(".asp")
        html = f"<!--begin container_2--><h3>ЧАСТЬ {part}. Fixture</h3><p>ARIZ</p><!--end container_2-->"
        return html.encode("cp1251"), {"content-type": "text/html; charset=windows-1251"}

    return fetch


class RemoteDocumentSetTest(unittest.TestCase):
    """公開wikiの文書数が索引と異なる場合の取得結果。"""

    def fetch(self, fetcher):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cache = Path(temporary.name) / "cache"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            manifest = triz_sources.fetch_cache(cache, refresh=True, fetcher=fetcher)
        return cache, manifest, stderr.getvalue()

    def test_exact_match_stores_every_indexed_document_without_warning(self):
        indexed_count = triz_sources.load_source_index()["document_count"]
        cache, manifest, stderr = self.fetch(_fixture_fetcher(_fixture_documents()))
        self.assertTrue(manifest["complete"])
        self.assertEqual(indexed_count, manifest["document_count"])
        self.assertEqual([], manifest["extra_document_ids"])
        self.assertEqual(0, manifest["extra_document_count"])
        self.assertEqual("", stderr)
        self.assertEqual(indexed_count, len(triz_sources.read_group(cache, "documents", None)))

    def test_remote_extra_document_warns_and_is_recorded_but_not_stored(self):
        indexed_count = triz_sources.load_source_index()["document_count"]
        cache, manifest, stderr = self.fetch(_fixture_fetcher(_fixture_documents(extra_ids=("990001",))))
        self.assertTrue(manifest["complete"])
        self.assertEqual(indexed_count, manifest["document_count"])
        self.assertEqual(["990001"], manifest["extra_document_ids"])
        self.assertEqual(1, manifest["extra_document_count"])
        self.assertIn("警告", stderr)
        self.assertIn("990001", stderr)
        self.assertFalse((cache / "documents" / "990001.json").exists())
        self.assertEqual(indexed_count, len(triz_sources.read_group(cache, "documents", None)))

        # 記録した索引外文書を改変したmanifestは再利用しない。
        manifest["extra_document_ids"] = []
        triz_sources.write_json(cache / "manifest.json", manifest)
        with self.assertRaises(triz_sources.CacheStateError):
            triz_sources.read_group(cache, "documents", None)

    def test_remote_missing_indexed_document_fails_and_names_the_ids(self):
        missing = str(triz_sources.load_source_index()["documents"][1]["id"])
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cache = Path(temporary.name) / "cache"
        fetcher = _fixture_fetcher(_fixture_documents(drop_ids=(missing,)))
        with self.assertRaisesRegex(triz_sources.SourceFormatError, missing):
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fetcher)
        manifest = triz_sources.read_json(cache / "manifest.json")
        self.assertFalse(manifest["complete"])
        self.assertIn(missing, manifest["error"])
        with self.assertRaises(triz_sources.CacheStateError):
            triz_sources.read_group(cache, "documents", None)

    def test_pagination_follows_three_pages_with_and_without_total_pages_header(self):
        indexed_count = triz_sources.load_source_index()["document_count"]
        for header in (True, False):
            with self.subTest(total_pages_header=header):
                calls = []
                # 索引外文書を足し、per_page=50で3 pageに分ける。最後のpageは満杯でない。
                documents = _fixture_documents(extra_ids=tuple(str(990000 + n) for n in range(10)))
                self.assertEqual(3, -(-len(documents) // 50))
                fetcher = _fixture_fetcher(documents, per_page=50, total_pages_header=header, calls=calls)
                with unittest.mock.patch.object(triz_sources, "MATRIZ_PER_PAGE", 50):
                    cache, manifest, _ = self.fetch(fetcher)
                    triz_sources.read_group(cache, "documents", None)
                page_sources = [s for s in manifest["sources"] if s["id"].startswith("matriz-docs-")]
                self.assertEqual(["matriz-docs-1", "matriz-docs-2", "matriz-docs-3"], [s["id"] for s in page_sources])
                self.assertEqual(3, sum("wp-json" in url for url in calls))
                self.assertEqual(indexed_count + 10, sum(s["document_count"] for s in page_sources))
                self.assertTrue((cache / "raw" / "matriz-docs-3.json").exists())

    def test_full_last_page_without_header_stops_at_empty_page(self):
        calls = []
        documents = _fixture_documents()
        per_page = len(documents)  # 1 pageが満杯で終わり、headerもない。
        fetcher = _fixture_fetcher(documents, per_page=per_page, total_pages_header=False, calls=calls)
        with unittest.mock.patch.object(triz_sources, "MATRIZ_PER_PAGE", per_page):
            cache, manifest, _ = self.fetch(fetcher)
            triz_sources.read_group(cache, "documents", None)
        self.assertEqual(2, sum("wp-json" in url for url in calls))
        self.assertFalse((cache / "raw" / "matriz-docs-2.json").exists())

    def test_endless_pages_stop_at_the_page_limit(self):
        def endless(url):
            if "wp-json" in url:
                page = int(parse_qs(urlparse(url).query)["page"][0])
                return json.dumps([{"id": 900000 + page}]).encode(), {"x-wp-totalpages": "1000"}
            raise AssertionError("ARIZ must not be fetched")

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with unittest.mock.patch.object(triz_sources, "MATRIZ_MAX_PAGES", 3):
            with self.assertRaisesRegex(triz_sources.SourceFormatError, "3 page"):
                triz_sources.fetch_cache(Path(temporary.name) / "cache", refresh=True, fetcher=endless)

    def test_refresh_with_fewer_pages_removes_stale_page_files(self):
        documents = _fixture_documents(extra_ids=tuple(str(990000 + n) for n in range(10)))
        cache, _, _ = self.fetch(_fixture_fetcher(documents, per_page=50))
        self.assertTrue((cache / "raw" / "matriz-docs-3.json").exists())
        with contextlib.redirect_stderr(io.StringIO()):
            triz_sources.fetch_cache(cache, refresh=True, fetcher=_fixture_fetcher(documents))
        self.assertFalse((cache / "raw" / "matriz-docs-3.json").exists())
        triz_sources.read_group(cache, "documents", None)

    def test_page_with_more_documents_than_per_page_fails_without_complete_manifest(self):
        # 1 pageに103件を返すremote。取得を成功させるとreadが毎回失敗するため、取得で止める。
        documents = _fixture_documents()
        self.assertGreater(len(documents), triz_sources.MATRIZ_PER_PAGE)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cache = Path(temporary.name) / "cache"
        fetcher = _fixture_fetcher(documents, per_page=len(documents))
        with self.assertRaisesRegex(triz_sources.SourceFormatError, "上限100件"):
            triz_sources.fetch_cache(cache, refresh=True, fetcher=fetcher)
        self.assertFalse(triz_sources.read_json(cache / "manifest.json")["complete"])

    def test_fetch_runs_the_read_verification_before_marking_complete(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cache = Path(temporary.name) / "cache"

        def rejecting_verification(*_):
            raise triz_sources.CacheStateError("verification rejected")

        with unittest.mock.patch.object(triz_sources, "verify_complete_cache", rejecting_verification):
            with self.assertRaisesRegex(triz_sources.CacheStateError, "verification rejected"):
                triz_sources.fetch_cache(cache, refresh=True, fetcher=_fixture_fetcher(_fixture_documents()))
        manifest = triz_sources.read_json(cache / "manifest.json")
        self.assertFalse(manifest["complete"])
        self.assertIn("verification rejected", manifest["error"])

    def test_remote_element_without_id_is_a_format_error(self):
        for broken in ({"title": {"rendered": "no id"}}, "not a dict", {"id": None}):
            with self.subTest(element=broken):
                documents = _fixture_documents() + [broken]
                temporary = tempfile.TemporaryDirectory()
                self.addCleanup(temporary.cleanup)
                cache = Path(temporary.name) / "cache"
                with self.assertRaisesRegex(triz_sources.SourceFormatError, "document IDのない要素"):
                    triz_sources.fetch_cache(cache, refresh=True, fetcher=_fixture_fetcher(documents))
                self.assertFalse(triz_sources.read_json(cache / "manifest.json")["complete"])

    def test_short_total_pages_header_is_named_in_the_missing_documents_error(self):
        documents = _fixture_documents()
        for header in ("0", "1"):
            with self.subTest(header=header):
                fixture = _fixture_fetcher(documents, per_page=50)

                def understated(url, fixture=fixture, header=header):
                    body, headers = fixture(url)
                    if "wp-json" in url:
                        headers["x-wp-totalpages"] = header
                    return body, headers

                temporary = tempfile.TemporaryDirectory()
                self.addCleanup(temporary.cleanup)
                with unittest.mock.patch.object(triz_sources, "MATRIZ_PER_PAGE", 50):
                    with self.assertRaises(triz_sources.SourceFormatError) as raised:
                        triz_sources.fetch_cache(
                            Path(temporary.name) / "cache", refresh=True, fetcher=understated
                        )
                message = str(raised.exception)
                self.assertIn("索引の文書がありません", message)
                self.assertIn("読んだpage数=1", message)
                self.assertIn(f"x-wp-totalpages='{header}'", message)

    def test_refresh_removes_stale_derived_files_without_following_symlinks(self):
        cache, _, _ = self.fetch(_fixture_fetcher(_fixture_documents()))
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        outside_file = Path(outside.name) / "keep.json"
        outside_file.write_text("{}")
        stale_files = [cache / group / "999999.json" for group in ("documents", "principles", "standards", "ariz")]
        for stale in stale_files:
            stale.write_text("{}")
        (cache / "documents" / "linked.json").symlink_to(outside_file)
        with self.assertRaises(triz_sources.CacheStateError):
            triz_sources.read_group(cache, "documents", None)

        with contextlib.redirect_stderr(io.StringIO()):
            triz_sources.fetch_cache(cache, refresh=True, fetcher=_fixture_fetcher(_fixture_documents()))
        for stale in stale_files:
            self.assertFalse(stale.exists(), stale)
        self.assertFalse((cache / "documents" / "linked.json").is_symlink())
        self.assertTrue(outside_file.exists())
        triz_sources.read_group(cache, "documents", None)

        # symlinkのfolderはたどらず、参照先のfileを消さない。
        linked_directory = Path(outside.name) / "ariz"
        linked_directory.mkdir()
        (linked_directory / "999999.json").write_text("{}")
        for path in (cache / "ariz").iterdir():
            path.unlink()
        (cache / "ariz").rmdir()
        (cache / "ariz").symlink_to(linked_directory, target_is_directory=True)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(triz_sources.CacheStateError):
                triz_sources.fetch_cache(cache, refresh=True, fetcher=_fixture_fetcher(_fixture_documents()))
        self.assertTrue((linked_directory / "999999.json").exists())

    def test_manifest_written_before_extra_fields_existed_still_validates(self):
        # 旧版のmanifestは2 page(100件・3件)を記録し、索引外文書のfieldを持たない。
        cache, manifest, _ = self.fetch(_fixture_fetcher(_fixture_documents()))
        self.assertEqual([100, 3], [s["document_count"] for s in manifest["sources"] if s["id"].startswith("matriz-docs-")])
        del manifest["extra_document_ids"]
        del manifest["extra_document_count"]
        triz_sources.write_json(cache / "manifest.json", manifest)
        self.assertEqual(40, len(triz_sources.read_group(cache, "principles", None)))
        triz_sources.fetch_cache(cache, refresh=False, fetcher=lambda _: self.fail("complete cache must not refetch"))


class FetchErrorClassificationTest(unittest.TestCase):
    def classify(self, error):
        return triz_sources.classify_fetch_error("https://example.test/doc", error)

    def test_certificate_tls_http_timeout_and_connection_failures_get_separate_categories(self):
        certificate_error = ssl.SSLCertVerificationError(1, "certificate verify failed")
        self.assertEqual("tls-certificate", self.classify(URLError(certificate_error)).category)
        self.assertEqual("tls-handshake", self.classify(URLError(ssl.SSLError("record layer failure"))).category)
        self.assertEqual("timeout", self.classify(URLError(socket.timeout("handshake operation timed out"))).category)
        self.assertEqual("network", self.classify(URLError(ConnectionRefusedError(61, "Connection refused"))).category)
        self.assertEqual("network", self.classify(URLError(socket.gaierror(8, "nodename nor servname provided"))).category)
        http_error = HTTPError("https://example.test/doc", 404, "Not Found", {}, None)
        self.assertEqual("http", self.classify(http_error).category)

    def test_failure_records_category_and_next_step_in_manifest(self):
        def failing_fetch(url):
            raise triz_sources.classify_fetch_error(url, URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")))

        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            with self.assertRaises(triz_sources.SourceFetchError):
                triz_sources.fetch_cache(cache, refresh=True, fetcher=failing_fetch)
            manifest = triz_sources.read_json(cache / "manifest.json")
            self.assertFalse(manifest["complete"])
            self.assertEqual("tls-certificate", manifest["error_category"])
            self.assertIn("SSL_CERT_FILE", manifest["error_hint"])

    def test_timeout_retries_once_and_other_failures_do_not_retry(self):
        attempts = []

        def timeout_then_success(request, timeout):
            attempts.append(request.full_url)
            if len(attempts) == 1:
                raise URLError(socket.timeout("handshake operation timed out"))
            return _FakeResponse(b"body", {"Content-Type": "text/html"})

        with unittest.mock.patch.object(triz_sources, "urlopen", timeout_then_success):
            body, headers = triz_sources.http_get("https://example.test/doc")
        self.assertEqual(b"body", body)
        self.assertEqual("text/html", headers["content-type"])
        self.assertEqual(2, len(attempts))

        refused = []

        def always_refused(request, timeout):
            refused.append(request.full_url)
            raise URLError(ConnectionRefusedError(61, "Connection refused"))

        with unittest.mock.patch.object(triz_sources, "urlopen", always_refused):
            with self.assertRaises(triz_sources.SourceFetchError):
                triz_sources.http_get("https://example.test/doc")
        self.assertEqual(1, len(refused))

    def test_response_over_the_size_limit_is_rejected(self):
        def oversized(request, timeout):
            return _FakeResponse(b"x" * 11, {"Content-Type": "application/json"})

        with unittest.mock.patch.object(triz_sources, "MAX_RESPONSE_BYTES", 10):
            with unittest.mock.patch.object(triz_sources, "urlopen", oversized):
                with self.assertRaises(triz_sources.SourceFetchError) as raised:
                    triz_sources.http_get("https://example.test/doc")
                self.assertEqual("response-too-large", raised.exception.category)
                self.assertIn("10 bytes", str(raised.exception))
                with unittest.mock.patch.object(
                    triz_sources, "urlopen",
                    lambda request, timeout: _FakeResponse(b"x" * 10, {}),
                ):
                    self.assertEqual(b"x" * 10, triz_sources.http_get("https://example.test/doc")[0])
        self.assertEqual(20 * 1024 * 1024, triz_sources.MAX_RESPONSE_BYTES)


class DefaultCacheTest(unittest.TestCase):
    def test_cache_argument_is_optional_and_environment_overrides_the_default(self):
        self.assertEqual(
            Path.home() / ".cache" / "ideation" / "triz-sources",
            triz_sources.default_cache({}),
        )
        self.assertEqual(
            Path("/var/tmp/ideation"),
            triz_sources.default_cache({"IDEATION_TRIZ_CACHE": "/var/tmp/ideation"}),
        )
        parser = triz_sources.build_parser()
        self.assertEqual(triz_sources.DEFAULT_CACHE, parser.parse_args(["fetch"]).cache)
        self.assertEqual(
            Path("/var/tmp/explicit"),
            parser.parse_args(["read", "--group", "principles", "--cache", "/var/tmp/explicit"]).cache,
        )



class CommandLineTest(unittest.TestCase):
    def test_usage_errors_exit_64_and_help_exits_zero(self):
        for arguments, expected in (([], 64), (["read"], 64), (["read", "--group", "bad"], 64), (["--help"], 0), (["read", "--help"], 0)):
            with self.subTest(arguments=arguments):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        triz_sources.main(arguments)
                self.assertEqual(expected, raised.exception.code)

    def test_missing_cache_exits_2_and_hint_uses_the_resolved_script_path(self):
        with tempfile.TemporaryDirectory() as directory:
            stderr = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                code = triz_sources.main(["read", "--group", "principles", "--cache", str(Path(directory) / "missing")])
        self.assertEqual(2, code)
        self.assertIn(str(SCRIPT.resolve()), stderr.getvalue())

if __name__ == "__main__":
    unittest.main()
