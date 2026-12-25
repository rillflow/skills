#!/usr/bin/env python3
"""清書の前後を比べ、数値・識別子・URL・コードの消失と追加を報告する。

文の意味は調べない。終了コードは、問題なし0、警告だけ1、失敗あり2、引数か入力を読めない3である。
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

URL = re.compile(r"https?://(?:(?!https?://)[A-Za-z0-9\-._~:/?#@!$&'*+,;=%])+")
CODE = re.compile(r"```.*?```|^[ \t]*~~~.*?^[ \t]*~~~|(`+)[^\n]+?\1(?!`)", re.S | re.M)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[./-][A-Za-z0-9_]+)*")
NUMBER = re.compile(r"(?:(?<![\d時分秒年月日度人件個回%])-)?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)*")
GROUPED = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?")
CIRCLED = re.compile(r"[\u2460-\u2473]")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", CIRCLED.sub(r" \g<0> ", text)).replace("\u2212", "-")


def tokens(text: str) -> Counter:
    """コードは原文の字のまま、ほかは全角と半角の違いをそろえて数える。"""
    found: Counter = Counter()
    for match in CODE.finditer(text):
        found[("コード", match.group(0))] += 1
    rest = normalize(CODE.sub(" ", text))
    for value in URL.findall(rest):
        found[("URL", value.rstrip(".,;:!?*'"))] += 1
    rest = URL.sub(" ", rest)
    for value in IDENT.findall(rest):
        found[("識別子", value)] += 1
    for value in NUMBER.findall(IDENT.sub(" ", rest)):
        if GROUPED.fullmatch(value):
            value = value.replace(",", "")
        found[("数値", value)] += 1
    return found


def check(before: str, after: str) -> dict:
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
    return {"失敗": failures, "警告": warnings}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(3, f"引数を読めません: {message}\n")


def main(argv=None) -> int:
    parser = Parser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True, help="原文のファイル")
    parser.add_argument("--after", type=Path, required=True, help="完成文のファイル")
    args = parser.parse_args(argv)
    try:
        before = args.before.read_text(encoding="utf-8")
        after = args.after.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"入力を読めません: {exc}", file=sys.stderr)
        return 3
    result = check(before, after)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for level in ("失敗", "警告"):
        for item in result[level]:
            detail = "、".join(f"{k}={v}" for k, v in item.items() if k != "種類")
            print(f"{level}: {item['種類']}（{detail}）")
    print(f"失敗{len(result['失敗'])}件、警告{len(result['警告'])}件")
    return 2 if result["失敗"] else (1 if result["警告"] else 0)


if __name__ == "__main__":
    sys.exit(main())
