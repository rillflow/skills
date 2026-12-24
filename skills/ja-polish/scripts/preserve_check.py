#!/usr/bin/env python3
"""清書の前後を比べ、写すべき語の消失・追加と、推量・義務・禁止・否定・条件の語の消失・追加を報告する。

終了コードは、問題なし0、警告だけ1、失敗あり2、引数か入力を読めない3である。
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

URL = re.compile(r"https?://(?:(?!https?://)[A-Za-z0-9\-._~:/?#@!$&'*+,;=%])+")
CODE = re.compile(r"```.*?```|~~~.*?~~~|(`+)[^\n]+?\1(?!`)", re.S)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[./-][A-Za-z0-9_]+)*")
NUMBER = re.compile(r"(?:(?<![\d時分秒年月日度人件個回%])-)?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)*")
GROUPED = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?")
CIRCLED = re.compile(r"[\u2460-\u2473]")
UNIT_RANGE = re.compile(
    r"(?<=\d)([かヶ]?[\u4e00-\u9fffァ-ヶー]{1,4}(?<![比増減])|時ごろ|つ| ?(?:°C|[KMGT]i?B)|[A-Za-z]{1,4}"
    r"|[^\W\d_]{1,4}\([月火水木金土日祝]+\)|\([月火水木金土日祝]+\))-(?=\d)")
NAME_RANGE = re.compile(r"(?<![A-Za-z0-9_./-])([A-Za-z]+)(\d+)-(?=\1\d+(?![A-Za-z0-9_./-]))")
DOT_DATE = re.compile(r"(?<![A-Za-z0-9_.])(\d{4})\.(\d{1,2})\.(\d{1,2})(?![\d.])")
SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]?")
MATCH_RATIO = 0.5

NOT_GUESS = r"(?:では|じゃ)ない(?:か(?!ら|も|ぎり|、(?!と))|でしょうか)"
DUTY = re.compile(r"べき(?![等乗るれり])|(?:なければ|なくては|ないと|ねば)(?:なら|なり|いけ)|必要があ|必須|ください")
BAN = re.compile(r"(?<!なく)[てで]は(?:なら|なり(?!す)|いけ)|禁止")
DUTY_FORM = re.compile(r"(?:なければ|なくては|ないと|ねば|[てで]は)(?:なら|なり|いけ)(?:ない|ません|ず|ぬ)?")
GUESS = re.compile(
    r"かもしれ|だろう|でしょう|と思(?!想|い込)|(?<!もっ)と考え(?!方)|(?<!実現)(?<!利用)(?<!追跡)可能性"
    r"|おそれ(?![い入])|見込み(?!客|顧客)|(?<!どの)よう(?:だ|です|である|に思|に見え)"
    r"|(?<!ば)(?<!もっとも)(?<!めず)(?<!日本語)らしい|(?<=日本語)らしい(?![\u4e00-\u9fff])"
    r"|はず(?![すしさせそれみむっら]|いぶん|かし)|(?<![てで込進読試頼組休積挟望踏編包])みたい|" + NOT_GUESS + r"|とみられ")
GUESS_FORM = re.compile(r"かもしれ(?:ない|ません)|" + NOT_GUESS)
NOT_NEGATIVE = re.compile(
    r"(?<!減)少な[いくか]|危な|もたら|必ず|(?<![\u4e00-\u9fffこさた])まず|(?<![改空実履破欠毀])[行損]ない|おこない|ともない(?=ま)"
    r"|なし(?=ま[すしせ]|て|た)|と[はも]?[み見]なし(?=、)|なら(?=な[いかくけ]|ず|びに|れ[るたてま])"
    r"|[当あ]たら(?=な|ず)|限り(?=ませ)|(?<![\u4e00-\u9fffァ-ヶー])(?:できる|可能な)限り|(?<=日)時は|ときどき")
NEGATIVE = re.compile(r"ない|なかっ|なく|なけれ|ません|せず|ずに|ず、|ぬ。|不可(?!欠|避|逆|分)|なし")
CONDITION = re.compile(r"場合|とき|時は|なら|れば|限り|たら|以外")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", CIRCLED.sub(r" \g<0> ", text)).replace("\u2212", "-")
    return DOT_DATE.sub(r"\1/\2/\3", text)


def tokens(text: str) -> Counter:
    """コードは原文の字のまま、ほかは全角と半角の違いをそろえて数える。"""
    found: Counter = Counter()
    for match in CODE.finditer(text):
        found[("コード", match.group(0))] += 1
    rest = normalize(CODE.sub(" ", text))
    rest = NAME_RANGE.sub(r"\1\2 ", UNIT_RANGE.sub(r"\1 ", rest))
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


def sentences(text: str) -> list:
    return [s.strip() for s in SENTENCE.findall(text) if s.strip()]


def classes(sentence: str) -> dict:
    """文にある推量の語の有無と、義務・禁止・否定・条件の語の数を返す。"""
    duty, ban = len(DUTY.findall(sentence)), len(BAN.findall(sentence))
    rest = DUTY_FORM.sub("", sentence)
    guess = bool(GUESS.search(rest))
    rest = NOT_NEGATIVE.sub("", GUESS_FORM.sub("", rest))
    return {"推量": int(guess), "義務": duty, "禁止": ban,
            "否定": len(NEGATIVE.findall(rest)), "条件": len(CONDITION.findall(rest))}


def pair(before: list, after: list) -> list:
    """原文の文ごとに、最も近い完成文の文を返す。近い文がなければNone。

    完成文の文は一度だけ使う。同じ文どうしを先に組にし、残りを原文の順に組にする。
    """
    free = list(range(len(after)))
    chosen = {}
    for index, source in enumerate(before):
        same = next((i for i in free if after[i] == source), None)
        if same is not None:
            chosen[index] = same
            free.remove(same)
    for index, source in enumerate(before):
        if index in chosen:
            continue
        best, score = None, 0.0
        for i in free:
            ratio = difflib.SequenceMatcher(None, source, after[i]).ratio()
            if ratio > score:
                best, score = i, ratio
        if best is not None and score >= MATCH_RATIO:
            chosen[index] = best
            free.remove(best)
    return [(source, after[chosen[i]] if i in chosen else None) for i, source in enumerate(before)]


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
    before, after = normalize(CODE.sub(" ", before)), normalize(CODE.sub(" ", after))
    for source, target in pair(sentences(before), sentences(after)):
        if target is None:
            warnings.append({"種類": "対応する文なし", "原文の文": source})
            continue
        was, now = classes(source), classes(target)
        for name in sorted(was):
            if now[name] < was[name]:
                change = "の語の消失"
            elif now[name] > was[name]:
                change = "の語の追加"
            else:
                continue
            warnings.append({"種類": name + change, "原文の文": source, "完成文の文": target})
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
