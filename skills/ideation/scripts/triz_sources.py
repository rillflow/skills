#!/usr/bin/env python3
"""公開された古典TRIZ資料を、呼び出し側が指定したcacheへ取得して読む。

repositoryにはmetadataとこのprogramだけを置く。source本文は指定された
cacheにだけ取得し、repositoryへ自動保存しない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import socket
import ssl
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = ROOT / "references" / "triz-catalog.json"
SOURCE_INDEX_PATH = ROOT / "references" / "source-index.json"
MATRIZ_PER_PAGE = 100
MATRIZ_REST_URL = "https://wiki.matriz.org/wp-json/wp/v2/docs?per_page=100&page={}"
# 公開wikiの文書数は変わりうる。pageは尽きるまで読むが、応答の異常で
# 取得が止まらなくならないよう上限を置く。
MATRIZ_MAX_PAGES = 20
# 1応答の上限。page上限と掛け合わせても読み込み量が決まるよう、応答ごとに制限する。
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
# 40原理・76標準は、それぞれ1文書の本文に全項目が見出しとして並んでいる。
# 「Inventive principle」(6023)と「Standard inventive solutions (SIS)」(8094)である。
# source-index.jsonはこの役割を持たないため、ここで1か所に定める。
SECTION_SOURCE_DOCUMENTS = {"principles": "6023", "standards": "8094"}
ARIZ_URL = "https://www.altshuller.ru/triz/ariz85v-{}.asp"
MANIFEST_NAME = "manifest.json"
USER_AGENT = "ideation-triz-source-cache/1.0 (+https://wiki.matriz.org/)"
CACHE_ENVIRONMENT_NAME = "IDEATION_TRIZ_CACHE"


def default_cache(environment: dict[str, str] | None = None) -> Path:
    """cacheの既定位置。再起動で消える場所を使わず、環境変数で上書きできる。"""
    source = os.environ if environment is None else environment
    configured = source.get(CACHE_ENVIRONMENT_NAME)
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".cache" / "ideation" / "triz-sources"


DEFAULT_CACHE = default_cache()


class CacheStateError(RuntimeError):
    """要求されたcacheがない、未完了、または改変されている。"""


class SourceFetchError(RuntimeError):
    """原典の取得に失敗した。categoryで原因を分類し、hintで次の手を示す。"""

    def __init__(self, category: str, url: str, detail: str, hint: str) -> None:
        super().__init__(f"[{category}] {url}: {detail}\n  次の手: {hint}")
        self.category = category
        self.url = url
        self.detail = detail
        self.hint = hint


CURL_HINT = "curlで同じURLを直接読む (例: curl -sS -A 'ideation' <url>)。読めた範囲と読めなかった範囲を記録する"
TLS_CERT_HINT = (
    "Pythonの証明書storeが無い。次のいずれかで再実行する: "
    "(1) SSL_CERT_FILE=$(python3 -m certifi) を付ける (pip install certifi)、"
    "(2) macOSのpython.org版なら /Applications/Python 3.x/Install Certificates.command を実行、"
    "(3) OSの証明書を使うpython3 (homebrew等) に切り替える。それでも駄目なら " + CURL_HINT
)


def classify_fetch_error(url: str, error: Exception) -> SourceFetchError:
    """urlopenの例外を、証明書・TLS・HTTP・網の4分類へ落とす。"""
    reason = getattr(error, "reason", error)
    text = f"{type(error).__name__}: {error}"
    if isinstance(error, HTTPError):
        return SourceFetchError("http", url, f"HTTP {error.code}", "URLと公開状態を確認し、変わっていればsource-index.jsonを更新する")
    if isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(error, (socket.timeout, TimeoutError)) or "timed out" in text:
        return SourceFetchError("timeout", url, text, "一時的なことが多い (altshuller.ruのTLS handshakeで実測)。同じcommandを再実行する。続くなら " + CURL_HINT)
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in text:
        return SourceFetchError("tls-certificate", url, text, TLS_CERT_HINT)
    if isinstance(reason, ssl.SSLError) or "SSL" in text or "TLS" in text:
        return SourceFetchError("tls-handshake", url, text, "proxyや古いTLS設定が原因のことが多い。" + CURL_HINT)
    if isinstance(reason, (socket.gaierror, ConnectionError)) or isinstance(error, ConnectionError):
        return SourceFetchError("network", url, text, "DNS・proxy・sandboxの外向き通信を確認する。復旧しなければ " + CURL_HINT)
    return SourceFetchError("unknown", url, text, CURL_HINT)


class SourceFormatError(RuntimeError):
    """公開sourceに想定した文書境界がない。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as temporary:
        json.dump(value, temporary, ensure_ascii=False, indent=2, sort_keys=True)
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def write_bytes(path: Path, value: bytes) -> None:
    """取得responseを変換せず、hashを再計算できる形で保存する。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as temporary:
        temporary.write(value)
        temporary_path = Path(temporary.name)
    temporary_path.replace(path)


def load_catalog() -> dict[str, list[str]]:
    catalog = read_json(CATALOG_PATH)
    required = {"schema_version", "principles", "standards", "ariz", "tools"}
    if set(catalog) != required or catalog["schema_version"] != 1:
        raise SourceFormatError("triz-catalog.jsonのschemaに対応していません")
    if (
        len(catalog["principles"]) != 40
        or len(set(catalog["principles"])) != 40
        or catalog["principles"] != [str(number) for number in range(1, 41)]
    ):
        raise SourceFormatError("principlesはID 1から40を一意に含む必要があります")
    if len(catalog["standards"]) != 76 or len(set(catalog["standards"])) != 76:
        raise SourceFormatError("standardsは76個の一意なIDを含む必要があります")
    if catalog["ariz"] != [str(number) for number in range(1, 10)]:
        raise SourceFormatError("arizはID 1から9を含む必要があります")
    return catalog


def load_source_index() -> dict[str, Any]:
    """期待する文書集合の正本。件数とIDはこのfileから取り、programに固定しない。"""
    index = read_json(SOURCE_INDEX_PATH)
    documents = index.get("documents", [])
    count = index.get("document_count")
    if index.get("schema_version") != 1 or not isinstance(count, int) or len(documents) != count:
        raise SourceFormatError("source-index.jsonのdocument_countとdocumentsの件数が一致しません")
    ids = [str(document["id"]) for document in documents]
    if len(set(ids)) != count:
        raise SourceFormatError("source-index.jsonに重複document IDがあります")
    missing_sources = sorted(set(SECTION_SOURCE_DOCUMENTS.values()) - set(ids))
    if missing_sources:
        raise SourceFormatError(f"source-index.jsonに原理・標準の文書がありません: {missing_sources}")
    return index


def document_id_order(identifier: str) -> tuple[int, str]:
    return (len(identifier), identifier)


def indexed_document_ids(source_index: dict[str, Any]) -> list[str]:
    return [str(document["id"]) for document in source_index["documents"]]


def matriz_page_source_ids(manifest: dict[str, Any]) -> list[str]:
    """manifestに記録されたMATRIZ pageのsource IDを、page番号順に返す。"""
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        return []
    return [
        str(source.get("id")) for source in sources
        if isinstance(source, dict) and str(source.get("id", "")).startswith("matriz-docs-")
    ]


def http_get(url: str) -> tuple[bytes, dict[str, str]]:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html"})
    last_error: SourceFetchError | None = None
    for attempt in range(2):  # timeoutだけ1回再試行する。証明書・HTTP・接続拒否は再試行しない。
        try:
            with urlopen(request, timeout=30) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
                headers = {name.lower(): value for name, value in response.headers.items()}
        except OSError as error:  # URLErrorとssl.SSLErrorもここで捕まる。
            last_error = classify_fetch_error(url, error)
            if last_error.category != "timeout" or attempt == 1:
                raise last_error from error
            continue
        if len(body) > MAX_RESPONSE_BYTES:
            raise SourceFetchError(
                "response-too-large", url, f"応答が上限{MAX_RESPONSE_BYTES} bytesを超えました",
                "URLが想定した文書を返しているか確認する。正しい応答なら上限MAX_RESPONSE_BYTESを見直す",
            )
        return body, headers
    raise last_error  # pragma: no cover


def charset_from_headers(headers: dict[str, str], fallback: str) -> str:
    content_type = headers.get("content-type", "")
    matched = re.search(r"charset=([A-Za-z0-9._-]+)", content_type, flags=re.I)
    return matched.group(1) if matched else fallback


class TextExtractor(HTMLParser):
    """Converts source HTML to readable markdown without executing or retaining UI code."""

    block_tags = {
        "address", "article", "blockquote", "dd", "div", "dl", "dt", "figcaption",
        "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "li",
        "main", "ol", "p", "pre", "section", "ul",
    }

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.parts: list[str] = []
        self.ignored_depth = 0
        self.links: list[str] = []
        self.table_cell_count: list[int] = []

    def add(self, text: str) -> None:
        self.parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = dict(attrs)
        if tag in {"script", "style", "noscript", "template"}:
            self.ignored_depth += 1
            return
        if self.ignored_depth:
            return
        if tag in {"br", "hr"}:
            self.add("\n")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.add("\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.add("\n- ")
        elif tag in self.block_tags:
            self.add("\n")
        elif tag == "a":
            href = attributes.get("href")
            if href:
                self.add("[")
                self.links.append(urljoin(self.base_url, href))
        elif tag == "img":
            source = attributes.get("src")
            if source:
                alt = attributes.get("alt", "")
                self.add(f"![{alt}]({urljoin(self.base_url, source)})")
        elif tag == "tr":
            self.table_cell_count.append(0)
            self.add("\n| ")
        elif tag in {"td", "th"} and self.table_cell_count:
            count = self.table_cell_count[-1]
            if count:
                self.add(" | ")
            self.table_cell_count[-1] += 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "template"}:
            if self.ignored_depth:
                self.ignored_depth -= 1
            return
        if self.ignored_depth:
            return
        if tag == "a" and self.links:
            self.add(f"]({self.links.pop()})")
        elif tag == "tr" and self.table_cell_count:
            self.add(" |\n")
            self.table_cell_count.pop()
        elif tag in self.block_tags:
            self.add("\n")

    def handle_data(self, data: str) -> None:
        if not self.ignored_depth:
            self.add(data)

    def text(self) -> str:
        lines: list[str] = []
        for line in "".join(self.parts).replace("\r", "").split("\n"):
            compact = re.sub(r"[\t \u00a0]+", " ", line).strip()
            if compact or (lines and lines[-1]):
                lines.append(compact)
        return "\n".join(lines).strip() + "\n"


def html_to_text(html: str, base_url: str) -> str:
    extractor = TextExtractor(base_url)
    extractor.feed(html)
    extractor.close()
    return extractor.text()


def altshuller_content_fragment(html: str) -> str:
    start_marker = "<!--begin container_2-->"
    end_marker = "<!--end container_2-->"
    start = html.find(start_marker)
    end = html.find(end_marker, start + len(start_marker))
    if start < 0 or end < 0:
        raise SourceFormatError("ARIZ pageに文書本文containerがありません")
    return html[start + len(start_marker):end]


def extract_sections(text: str, pattern: re.Pattern[str]) -> dict[str, dict[str, str]]:
    matches = list(pattern.finditer(text))
    sections: dict[str, dict[str, str]] = {}
    for position, match in enumerate(matches):
        identifier = match.group("id")
        if identifier in sections:
            raise SourceFormatError(f"原典の見出しIDが重複しています: {identifier}")
        title = match.group("title").strip()
        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        sections[identifier] = {"title": title, "content": text[match.start():end].strip() + "\n"}
    return sections


PRINCIPLE_HEADING = re.compile(
    r"(?m)^(?:#+\s+)?Principle\s+(?P<id>[1-9]|[1-3][0-9]|40)\.\s*(?P<title>.+)$"
)
STANDARD_HEADING = re.compile(
    r"(?m)^(?:#+\s+)?(?P<id>[1-5]\.[1-5]\.[0-9]+)\.(?![0-9])\s*(?P<title>.+)$"
)


def assert_catalog_sections(
    catalog: dict[str, list[str]], sections: dict[str, dict[str, str]], group: str
) -> None:
    expected = set(catalog[group])
    actual = set(sections)
    if actual != expected:
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        raise SourceFormatError(
            f"{group}のheading境界が一致しません。missing={missing}, unexpected={unexpected}"
        )


def document_record(document: dict[str, Any], fetched_at: str) -> dict[str, Any]:
    content = document.get("content", {}).get("rendered")
    if not isinstance(content, str):
        raise SourceFormatError(f"MATRIZ document {document.get('id')}にrendered contentがありません")
    source_url = str(document.get("link", ""))
    if not source_url:
        raise SourceFormatError(f"MATRIZ document {document.get('id')}にsource URLがありません")
    title = str(document.get("title", {}).get("rendered", "")).strip()
    if not title:
        raise SourceFormatError(f"MATRIZ document {document.get('id')}にtitleがありません")
    return {
        "id": str(document["id"]),
        "title": title,
        "url": source_url,
        "parent": None if document.get("parent") is None else str(document.get("parent")),
        "modified": document.get("modified"),
        "fetched_at": fetched_at,
        # REST原文はcache/raw/に残す。readは整形済み本文だけを返すため、
        # source pageのscript/styleをTRIZ文書として読ませない。
        "content": html_to_text(content, source_url),
    }


FetchFunction = Callable[[str], tuple[bytes, dict[str, str]]]


def cache_path(cache: Path, group: str, identifier: str) -> Path:
    return cache / group / f"{identifier}.json"


def remove_legacy_artifacts(
    cache: Path, catalog: dict[str, list[str]], source_index: dict[str, Any]
) -> None:
    """明示的なrefresh時だけ、version 1が残した既知の派生fileと、期待集合外の派生fileを除く。

    期待集合外のfileが残るとartifact hashの照合が毎回失敗し、refreshしても回復しない。
    削除はcache直下の各folderの中に限り、symlinkのfolderはたどらない。
    """
    for identifier in catalog["ariz"]:
        legacy_path = cache / "raw" / f"ariz85v-{identifier}.html.json"
        if legacy_path.exists():
            legacy_path.unlink()
    expected = {
        "documents": set(indexed_document_ids(source_index)),
        "principles": set(catalog["principles"]),
        "standards": set(catalog["standards"]),
        "ariz": set(catalog["ariz"]),
    }
    for group, identifiers in expected.items():
        directory = cache / group
        if directory.is_symlink() or not directory.is_dir():
            continue
        for path in directory.iterdir():
            if path.suffix == ".json" and path.stem not in identifiers and not path.is_dir():
                path.unlink()  # symlinkはlink自体を削除し、参照先には触れない。


def expected_artifact_paths(
    catalog: dict[str, list[str]], source_index: dict[str, Any], page_count: int
) -> set[str]:
    """complete cacheに必ず存在する、manifest以外の全fileを返す。"""
    paths = {f"raw/matriz-docs-{page}.json" for page in range(1, page_count + 1)}
    paths.update(f"documents/{document['id']}.json" for document in source_index["documents"])
    paths.update(f"principles/{identifier}.json" for identifier in catalog["principles"])
    paths.update(f"standards/{identifier}.json" for identifier in catalog["standards"])
    paths.update(f"raw/ariz85v-{identifier}.html" for identifier in catalog["ariz"])
    paths.update(f"ariz/{identifier}.json" for identifier in catalog["ariz"])
    return paths


def artifact_hashes(cache: Path, expected_paths: set[str]) -> dict[str, str]:
    """保存済みfileのexact bytesをhashする。normalized textではない。"""
    actual_paths = {
        path.relative_to(cache).as_posix()
        for path in cache.rglob("*")
        if path.is_file() and path.name != MANIFEST_NAME
    }
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        unexpected = sorted(actual_paths - expected_paths)
        raise CacheStateError(
            f"cache file集合が一致しません。missing={missing}, unexpected={unexpected}"
        )
    return {
        relative_path: sha256((cache / relative_path).read_bytes())
        for relative_path in sorted(expected_paths)
    }


def verify_complete_cache(
    cache: Path, manifest: dict[str, Any], catalog: dict[str, list[str]], source_index: dict[str, Any]
) -> None:
    """manifest、bundle fingerprint、保存file集合、各exact-byte hashを相互検証する。"""
    if manifest.get("schema_version") != 2 or manifest.get("complete") is not True:
        raise CacheStateError("cacheは完全なschema version 2のmanifestではありません")
    expected_counts = {
        "document_count": source_index["document_count"],
        "principle_count": 40,
        "standard_count": 76,
        "ariz_part_count": 9,
    }
    if any(manifest.get(key) != value for key, value in expected_counts.items()):
        raise CacheStateError("manifestの件数がcatalog/source indexと一致しません")
    if manifest.get("catalog_sha256") != sha256(CATALOG_PATH.read_bytes()):
        raise CacheStateError("triz-catalog.jsonのfingerprintがcacheと一致しません")
    if manifest.get("source_index_sha256") != sha256(SOURCE_INDEX_PATH.read_bytes()):
        raise CacheStateError("source-index.jsonのfingerprintがcacheと一致しません")

    # page数は取得時の公開wikiで決まるため、manifestの記録から復元する。
    # 旧版のcacheはpage 1・2の2件を記録しており、同じ規則で検証できる。
    page_ids = matriz_page_source_ids(manifest)
    page_count = len(page_ids)
    if not 1 <= page_count <= MATRIZ_MAX_PAGES or page_ids != [
        f"matriz-docs-{page}" for page in range(1, page_count + 1)
    ]:
        raise CacheStateError("manifestのMATRIZ page記録が1からの連番ではありません")
    # 索引にない公開文書の記録。旧版のmanifestにはfieldがなく、空として扱う。
    extra_ids = manifest.get("extra_document_ids", [])
    if (
        not isinstance(extra_ids, list)
        or not all(isinstance(identifier, str) for identifier in extra_ids)
        or len(set(extra_ids)) != len(extra_ids)
        or set(extra_ids) & set(indexed_document_ids(source_index))
        or manifest.get("extra_document_count", len(extra_ids)) != len(extra_ids)
    ):
        raise CacheStateError("manifestの索引外文書の記録が不正です")

    expected_paths = expected_artifact_paths(catalog, source_index, page_count)
    actual_hashes = artifact_hashes(cache, expected_paths)
    recorded_hashes = manifest.get("artifact_sha256")
    if not isinstance(recorded_hashes, dict) or recorded_hashes != actual_hashes:
        raise CacheStateError("cache artifactのSHA-256がmanifestと一致しません")

    sources = manifest.get("sources")
    if not isinstance(sources, list) or len(sources) != page_count + len(catalog["ariz"]):
        raise CacheStateError("manifestのsource record数が一致しません")
    expected_source_urls = {
        **{f"matriz-docs-{page}": MATRIZ_REST_URL.format(page) for page in range(1, page_count + 1)},
        **{f"ariz85v-{identifier}": ARIZ_URL.format(identifier) for identifier in catalog["ariz"]},
    }
    if {source.get("id") for source in sources} != set(expected_source_urls):
        raise CacheStateError("manifestのsource ID集合が一致しません")
    remote_document_count = 0
    for source in sources:
        source_id = source.get("id")
        raw_path = source.get("raw_path")
        if source_id not in expected_source_urls or source.get("url") != expected_source_urls[source_id]:
            raise CacheStateError("manifestのsource IDまたはURLが一致しません")
        if not isinstance(raw_path, str) or raw_path not in expected_paths:
            raise CacheStateError("manifestのraw_pathがcache file集合と一致しません")
        if source.get("sha256") != actual_hashes[raw_path]:
            raise CacheStateError("保存したresponse bytesのSHA-256がmanifestと一致しません")
        if source_id.startswith("matriz-docs-"):
            page_document_count = source.get("document_count")
            if not isinstance(page_document_count, int) or not 0 < page_document_count <= MATRIZ_PER_PAGE:
                raise CacheStateError("manifestのMATRIZ page document countが不正です")
            remote_document_count += page_document_count
    if remote_document_count != source_index["document_count"] + len(extra_ids):
        raise CacheStateError("MATRIZ pageの文書数が索引の文書数と索引外文書数の和と一致しません")


def fetch_cache(cache: Path, refresh: bool, fetcher: FetchFunction = http_get) -> dict[str, Any]:
    catalog = load_catalog()
    source_index = load_source_index()
    manifest_path = cache / MANIFEST_NAME
    if manifest_path.exists() and not refresh:
        manifest = read_json(manifest_path)
        verify_complete_cache(cache, manifest, catalog, source_index)
        return manifest

    cache.mkdir(parents=True, exist_ok=True)
    if refresh:
        remove_legacy_artifacts(cache, catalog, source_index)
    manifest: dict[str, Any] = {
        "schema_version": 2,
        "complete": False,
        "started_at": utc_now(),
        "catalog_sha256": sha256(CATALOG_PATH.read_bytes()),
        "source_index_sha256": sha256(SOURCE_INDEX_PATH.read_bytes()),
        "sources": [],
        "missing": [],
    }
    write_json(manifest_path, manifest)

    try:
        fetched_at = utc_now()
        remote_documents: list[dict[str, Any]] = []
        page_count = 0
        total_pages: str | None = None
        for page in range(1, MATRIZ_MAX_PAGES + 2):
            if page > MATRIZ_MAX_PAGES:
                raise SourceFormatError(
                    f"MATRIZ RESTが{MATRIZ_MAX_PAGES} pageを超えました。応答の形式を確認してください"
                )
            url = MATRIZ_REST_URL.format(page)
            body, headers = fetcher(url)
            payload = json.loads(body.decode(charset_from_headers(headers, "utf-8")))
            if not isinstance(payload, list):
                raise SourceFormatError(f"MATRIZ REST page {page} is not a JSON list")
            if not payload:
                break  # 前のpageがちょうど満杯で、total pages headerがない場合。
            if len(payload) > MATRIZ_PER_PAGE:
                # readの検証はpageあたりMATRIZ_PER_PAGE件までを要求する。ここで止めないと、
                # 取得は成功するのにreadが毎回失敗するcacheが残る。
                raise SourceFormatError(
                    f"MATRIZ REST page {page}の文書数が{len(payload)}件で、上限{MATRIZ_PER_PAGE}件を超えています"
                )
            for document in payload:
                identifier = document.get("id") if isinstance(document, dict) else None
                if isinstance(identifier, bool) or not isinstance(identifier, (int, str)) or identifier == "":
                    raise SourceFormatError(
                        f"MATRIZ REST page {page}にdocument IDのない要素があります: {str(document)[:200]}"
                    )
            raw_path = f"raw/matriz-docs-{page}.json"
            write_bytes(cache / raw_path, body)
            remote_documents.extend(payload)
            page_count = page
            total_pages = headers.get("x-wp-totalpages")
            manifest["sources"].append({
                "id": f"matriz-docs-{page}", "url": url, "fetched_at": fetched_at,
                "raw_path": raw_path, "sha256": sha256(body), "document_count": len(payload),
                "total_pages_header": total_pages,
            })
            # WordPressはtotal pagesをheaderで返す。headerがなければ満杯でないpageを最後とみなす。
            if total_pages is not None and total_pages.strip().isdigit():
                if page >= int(total_pages):
                    break
            elif len(payload) < MATRIZ_PER_PAGE:
                break

        # 前回より公開wikiのpageが減った場合、古いpageのrawを残すとfile集合が一致しない。
        for stale in (cache / "raw").glob("matriz-docs-*.json"):
            suffix = stale.stem.removeprefix("matriz-docs-")
            if suffix.isdigit() and int(suffix) > page_count:
                stale.unlink()

        indexed_ids = indexed_document_ids(source_index)
        remote_ids = [str(document.get("id")) for document in remote_documents]
        duplicated = sorted({identifier for identifier in remote_ids if remote_ids.count(identifier) > 1})
        if duplicated:
            raise SourceFormatError(f"MATRIZ REST結果にdocument IDの重複があります: {duplicated}")
        missing_ids = sorted(set(indexed_ids) - set(remote_ids), key=document_id_order)
        if missing_ids:
            # 索引の文書が欠けたcacheは不完全なので、完了扱いにしない。
            raise SourceFormatError(
                f"MATRIZ RESTに索引の文書がありません({len(missing_ids)}件): {missing_ids}。"
                f"読んだpage数={page_count}, x-wp-totalpages={total_pages!r}"
            )
        extra_ids = sorted(set(remote_ids) - set(indexed_ids), key=document_id_order)
        if extra_ids:
            # 公開wikiに文書が増えただけでは取得を止めない。索引の文書だけを保存し、差を記録する。
            print(
                f"警告: MATRIZ RESTに索引にない文書が{len(extra_ids)}件あります。"
                f"保存せずmanifestに記録します: {extra_ids}",
                file=sys.stderr,
            )

        indexed = set(indexed_ids)
        records = {
            str(document["id"]): document_record(document, fetched_at)
            for document in remote_documents if str(document["id"]) in indexed
        }
        for identifier, record in records.items():
            write_json(cache_path(cache, "documents", identifier), record)

        principles_source = SECTION_SOURCE_DOCUMENTS["principles"]
        standards_source = SECTION_SOURCE_DOCUMENTS["standards"]
        principle_sections = extract_sections(records[principles_source]["content"], PRINCIPLE_HEADING)
        standard_sections = extract_sections(records[standards_source]["content"], STANDARD_HEADING)
        assert_catalog_sections(catalog, principle_sections, "principles")
        assert_catalog_sections(catalog, standard_sections, "standards")
        for group, sections, source_id in (
            ("principles", principle_sections, principles_source),
            ("standards", standard_sections, standards_source),
        ):
            for identifier, section in sections.items():
                write_json(cache_path(cache, group, identifier), {
                    "id": identifier, "title": section["title"], "url": records[source_id]["url"],
                    "source_document_id": source_id, "fetched_at": fetched_at,
                    "content": section["content"],
                })

        for identifier in catalog["ariz"]:
            url = ARIZ_URL.format(identifier)
            body, headers = fetcher(url)
            encoding = charset_from_headers(headers, "windows-1251")
            html = body.decode(encoding, errors="replace")
            fragment = altshuller_content_fragment(html)
            text = html_to_text(fragment, url)
            if not re.search(rf"(?im)^#+\s+ЧАСТЬ\s+{identifier}\.\s+", text):
                raise SourceFormatError(f"ARIZ part {identifier}のheadingがありません")
            raw_path = f"raw/ariz85v-{identifier}.html"
            write_bytes(cache / raw_path, body)
            write_json(cache_path(cache, "ariz", identifier), {
                "id": identifier, "title": f"ARIZ-85V Part {identifier}", "url": url,
                "fetched_at": fetched_at, "content": text,
            })
            manifest["sources"].append({
                "id": f"ariz85v-{identifier}", "url": url, "fetched_at": fetched_at,
                "raw_path": raw_path, "sha256": sha256(body), "content_container": "container_2",
            })

        manifest["artifact_sha256"] = artifact_hashes(
            cache, expected_artifact_paths(catalog, source_index, page_count)
        )
        manifest.update({
            "complete": True,
            "completed_at": utc_now(),
            "document_count": len(records),
            "extra_document_ids": extra_ids,
            "extra_document_count": len(extra_ids),
            "principle_count": len(principle_sections),
            "standard_count": len(standard_sections),
            "ariz_part_count": len(catalog["ariz"]),
            "missing": [],
        })
        # readと同じ検証を、書いたcacheに通す。規則が二重にならず、
        # 通らなければcompleteのmanifestを書かない。
        verify_complete_cache(cache, json.loads(json.dumps(manifest)), catalog, source_index)
        write_json(manifest_path, manifest)
        return manifest
    except Exception as error:
        manifest["complete"] = False
        manifest["failed_at"] = utc_now()
        manifest["error"] = f"{type(error).__name__}: {error}"
        if isinstance(error, SourceFetchError):
            manifest["error_category"] = error.category
            manifest["error_url"] = error.url
            manifest["error_hint"] = error.hint
        manifest["missing"] = ["documents", "principles", "standards", "ariz"]
        write_json(manifest_path, manifest)
        raise


def load_complete_manifest(cache: Path) -> dict[str, Any]:
    manifest_path = cache / MANIFEST_NAME
    if not manifest_path.exists():
        raise CacheStateError(f"cacheがありません。実行してください: {fetch_command_hint(cache)}")
    manifest = read_json(manifest_path)
    try:
        verify_complete_cache(cache, manifest, load_catalog(), load_source_index())
    except CacheStateError as error:
        raise CacheStateError(
            f"cacheは未完了または改変されています。再取得してください: "
            f"{fetch_command_hint(cache)} --refresh ({error})"
        ) from error
    return manifest


def fetch_command_hint(cache: Path) -> str:
    return f"python3 {shlex.quote(str(Path(__file__).resolve()))} fetch --cache {shlex.quote(str(cache))}"


def add_cache_argument(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--cache", type=Path, default=DEFAULT_CACHE,
        help=f"cacheの保存先。既定は環境変数{CACHE_ENVIRONMENT_NAME}、無ければ {DEFAULT_CACHE}",
    )


EXIT_USAGE = 64  # 引数の誤り。2(cache・形式エラー)と区別する。


class UsageArgumentParser(argparse.ArgumentParser):
    """引数の誤りを終了コード64で返す。--helpは従来どおり0で終了する。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = UsageArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_parser = commands.add_parser("fetch", help="指定したcacheにsourceを取得する")
    add_cache_argument(fetch_parser)
    fetch_parser.add_argument("--refresh", action="store_true")
    read_parser = commands.add_parser("read", help="cacheしたsource全体または1件を読む")
    add_cache_argument(read_parser)
    read_parser.add_argument("--group", required=True, choices=("principles", "standards", "ariz", "documents"))
    read_parser.add_argument("--id")
    search_parser = commands.add_parser("search", help="cacheしたsourceのtitleと本文を検索する")
    add_cache_argument(search_parser)
    search_parser.add_argument("query")
    return parser


def natural_id(identifier: str) -> tuple[int, ...]:
    return tuple(int(part) for part in identifier.split("."))


def read_group(cache: Path, group: str, identifier: str | None) -> Any:
    load_complete_manifest(cache)
    if group not in {"principles", "standards", "ariz", "documents"}:
        raise CacheStateError(f"不明なgroupです: {group}")
    directory = cache / group
    if identifier is not None:
        path = cache_path(cache, group, identifier)
        if not path.exists():
            raise CacheStateError(f"cacheに{group}のid={identifier}がありません")
        return read_json(path)
    paths = sorted(directory.glob("*.json"), key=lambda path: natural_id(path.stem))
    return [read_json(path) for path in paths]


def iter_search_records(cache: Path) -> Iterable[tuple[str, str, dict[str, Any]]]:
    for group in ("documents", "ariz"):
        for path in (cache / group).glob("*.json"):
            record = read_json(path)
            yield group, path.stem, record


def search_cache(cache: Path, query: str) -> list[dict[str, str]]:
    load_complete_manifest(cache)
    needle = query.casefold()
    matches: list[dict[str, str]] = []
    for group, identifier, record in iter_search_records(cache):
        title = str(record.get("title", ""))
        body = str(record.get("content", ""))
        haystack = f"{title}\n{body}"
        position = haystack.casefold().find(needle)
        if position < 0:
            continue
        start = max(0, position - 160)
        end = min(len(haystack), position + len(query) + 240)
        snippet = re.sub(r"\s+", " ", haystack[start:end]).strip()
        matches.append({
            "group": group, "id": identifier, "title": title,
            "url": str(record.get("url", "")), "snippet": snippet,
        })
    return sorted(matches, key=lambda item: (item["group"], natural_id(item["id"])))


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.command == "fetch":
            result = fetch_cache(arguments.cache, arguments.refresh)
        elif arguments.command == "read":
            result = read_group(arguments.cache, arguments.group, arguments.id)
        else:
            result = search_cache(arguments.cache, arguments.query)
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    except SourceFetchError as error:  # 取得失敗はincomplete manifestを残した上で分類を表示する。
        print(f"取得エラー {error}", file=sys.stderr)
        return 3
    except (CacheStateError, SourceFormatError, OSError, ValueError) as error:  # JSONDecodeErrorを含む。
        print(f"エラー: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # network失敗でもincomplete manifestを残す。
        print(f"エラー: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
