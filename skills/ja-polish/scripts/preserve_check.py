#!/usr/bin/env python3
"""清書の前後を比べ、写すべき語の消失・追加と、推量・義務・否定・条件の語の消失を報告する。

終了コードは、問題なし0、警告だけ1、失敗あり2、入力を読めない3である。
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

URL = re.compile(r"https?://[^\s<>\"'）)」』】]+")
CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[./:-][A-Za-z0-9_]+)*")
SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]?")
MATCH_RATIO = 0.5

MODALITY = {
    "推量": ("かもしれ", "だろう", "でしょう", "と思", "と考え", "可能性", "おそれ", "見込み",
           "よう", "らしい", "はず", "みたい", "かな", "ではないか", "とみられ"),
    "義務": ("べき", "なければなら", "なくてはなら", "必要があ", "必須", "てはなら", "禁止",
           "ください", "こと。"),
    "否定": ("ない", "ません", "ぬ。", "せず", "不可", "なし"),
    "条件": ("場合", "とき", "時は", "なら", "れば", "限り", "たら", "以外"),
}


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def tokens(text: str) -> Counter:
    found: Counter = Counter()
    rest = text
    for kind, pattern in (("コード", CODE), ("URL", URL)):
        for value in pattern.findall(rest):
            found[(kind, value)] += 1
        rest = pattern.sub(" ", rest)
    for value in NUMBER.findall(rest):
        found[("数値", value)] += 1
    for value in IDENT.findall(NUMBER.sub(" ", rest)):
        if len(value) >= 2:
            found[("識別子", value)] += 1
    return found


def sentences(text: str) -> list:
    return [s.strip() for s in SENTENCE.findall(text) if s.strip()]


def classes(sentence: str) -> set:
    return {name for name, words in MODALITY.items() if any(w in sentence for w in words)}


def pair(before: list, after: list) -> list:
    """原文の文ごとに、最も近い完成文の文を返す。近い文がなければNone。"""
    result = []
    for source in before:
        best, score = None, 0.0
        for target in after:
            ratio = difflib.SequenceMatcher(None, source, target).ratio()
            if ratio > score:
                best, score = target, ratio
        result.append((source, best if score >= MATCH_RATIO else None))
    return result


def check(before: str, after: str) -> dict:
    before, after = normalize(before), normalize(after)
    failures, warnings = [], []
    old, new = tokens(before), tokens(after)
    for (kind, value), count in sorted(old.items()):
        if new[(kind, value)] == 0:
            failures.append({"種類": kind + "の消失", "語": value})
        elif new[(kind, value)] < count:
            warnings.append({"種類": kind + "の回数の減少", "語": value,
                             "原文": count, "完成文": new[(kind, value)]})
    for (kind, value), count in sorted(new.items()):
        if old[(kind, value)] == 0:
            failures.append({"種類": kind + "の追加", "語": value})
    for source, target in pair(sentences(before), sentences(after)):
        if target is None:
            warnings.append({"種類": "対応する文なし", "原文の文": source})
            continue
        lost = classes(source) - classes(target)
        for name in sorted(lost):
            warnings.append({"種類": name + "の語の消失", "原文の文": source, "完成文の文": target})
    return {"失敗": failures, "警告": warnings}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True, help="原文のファイル")
    parser.add_argument("--after", type=Path, required=True, help="完成文のファイル")
    parser.add_argument("--json", action="store_true", help="結果をJSONで出力する")
    args = parser.parse_args(argv)
    try:
        before = args.before.read_text(encoding="utf-8")
        after = args.after.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"入力を読めません: {exc}", file=sys.stderr)
        return 3
    result = check(before, after)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for level in ("失敗", "警告"):
            for item in result[level]:
                detail = "、".join(f"{k}={v}" for k, v in item.items() if k != "種類")
                print(f"{level}: {item['種類']}（{detail}）")
        print(f"失敗{len(result['失敗'])}件、警告{len(result['警告'])}件")
    return 2 if result["失敗"] else (1 if result["警告"] else 0)


if __name__ == "__main__":
    sys.exit(main())
