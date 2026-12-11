#!/usr/bin/env python3
"""スキルの利用回数と結果の採否を、会話の内容を含めずにローカルへ記録する。

記録は既定で無効である。環境変数SKILL_USAGE_LOGに絶対パスを設定するか、
既定の記録先`${XDG_STATE_HOME:-~/.local/state}/skill-usage/`を利用者が作成した
ときだけ有効になる。このスクリプトは既定のフォルダを作成しない。

このファイルはideation・cross-check・throughlineの`scripts/`に同じ内容で置く。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

EXIT_USAGE = 64  # 引数の誤り。記録の失敗はスキルを止めないため0を返す。
DISABLED_MESSAGE = "usage-log: disabled"
SKILLS = ("ideation", "cross-check", "throughline")
TRIGGERS = ("user", "agent")
RESULTS = ("adopted", "modified", "rejected", "ignored")
TOKEN = re.compile(r"[a-z0-9_-]{1,32}")
RECORD_ID = re.compile(r"[0-9a-f]{12}")
EXIT_CODE = re.compile(r"-?[0-9]{1,6}")
MAX_EXIT_CODES = 64
DISABLED_VALUES = ("off", "0", "false", "no")


class UsageArgumentParser(argparse.ArgumentParser):
    """引数の誤りを終了コード64で返す。--helpは従来どおり0で終了する。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def token(value: str) -> str:
    if not TOKEN.fullmatch(value):
        raise argparse.ArgumentTypeError("[a-z0-9_-]{1,32} のみ指定できます")
    return value


def count(value: str) -> int:
    if not value.isascii() or not value.isdigit() or len(value) > 9:
        raise argparse.ArgumentTypeError("0以上の整数を指定してください")
    return int(value)


def record_id(value: str) -> str:
    if not RECORD_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("recordが出力した12桁の16進数を指定してください")
    return value


def exit_codes(value: str) -> List[int]:
    parts = value.split(",")
    if len(parts) > MAX_EXIT_CODES or not all(EXIT_CODE.fullmatch(part) for part in parts):
        raise argparse.ArgumentTypeError("整数をカンマ区切りで指定してください（例: --exit-codes=0,-15）")
    return [int(part) for part in parts]


def build_parser() -> argparse.ArgumentParser:
    parser = UsageArgumentParser(description="スキルの利用と結果の採否を、内容を含めずに記録します。")
    commands = parser.add_subparsers(dest="command", metavar="{record,outcome,summary}")
    commands.required = True

    record = commands.add_parser("record", help="呼び出しを1行記録し、idを出力する")
    record.add_argument("--skill", required=True, choices=SKILLS)
    record.add_argument("--mode", required=True, type=token)
    record.add_argument("--trigger", required=True, choices=TRIGGERS)
    record.add_argument("--candidates", type=count)
    record.add_argument("--status", type=token)
    record.add_argument("--calls", type=count)
    record.add_argument("--rounds", type=count)
    record.add_argument("--exit-codes", type=exit_codes)

    outcome = commands.add_parser("outcome", help="recordのidに結果の採否を追記する")
    outcome.add_argument("--id", required=True, type=record_id)
    outcome.add_argument("--result", required=True, choices=RESULTS)

    commands.add_parser("summary", help="スキルとモード別の集計を表示する")
    return parser


def log_path() -> Optional[Path]:
    """記録先を返す。無効ならNoneを返す。フォルダは作成しない。"""
    override = os.environ.get("SKILL_USAGE_LOG", "").strip()
    if override.lower() in DISABLED_VALUES:
        return None
    if override:
        expanded = os.path.expanduser(override)
        # 相対パスは実行時の現在のフォルダに依存するため、記録先として使わない。
        return Path(expanded) if os.path.isabs(expanded) else None
    state = os.environ.get("XDG_STATE_HOME", "")
    base = Path(state) if os.path.isabs(state) else Path.home() / ".local" / "state"
    directory = base / "skill-usage"
    if not directory.is_dir():
        return None
    return directory / "calls.jsonl"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_tool() -> Optional[str]:
    if os.environ.get("CODEX_THREAD_ID"):
        return "codex"
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude"
    return None


def append(path: Path, entry: Dict[str, object]) -> None:
    """1行を1回のwriteで追記する。O_APPENDにより並行実行でも行が混ざらない。"""
    data = (json.dumps(entry, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
    descriptor = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        try:
            # 既存のファイルも記録のたびに0600にする。変更できなくても記録は続ける。
            os.fchmod(descriptor, 0o600)
        except OSError:
            pass
        written = os.write(descriptor, data)
        if written != len(data):
            raise OSError("short write")
    finally:
        os.close(descriptor)


def record(path: Path, args: argparse.Namespace) -> None:
    identifier = secrets.token_hex(6)
    entry: Dict[str, object] = {
        "event": "call",
        "id": identifier,
        "ts": now(),
        "skill": args.skill,
        "mode": args.mode,
        "trigger": args.trigger,
        "tool": detect_tool(),
        "session": (os.environ.get("CODEX_THREAD_ID") or os.environ.get("CLAUDE_SESSION_ID")
                    or os.environ.get("CLAUDE_CODE_SESSION_ID") or None),
    }
    for field in ("candidates", "status", "calls", "rounds", "exit_codes"):
        value = getattr(args, field)
        if value is not None:
            entry[field] = value
    append(path, entry)
    print(identifier)


def outcome(path: Path, args: argparse.Namespace) -> None:
    append(path, {"event": "outcome", "id": args.id, "ts": now(), "result": args.result})


def summary(path: Path) -> None:
    calls: Dict[str, tuple] = {}
    latest: Dict[str, str] = {}
    malformed = 0
    if path.exists():
        with path.open(encoding="utf-8", errors="replace") as source:
            for line in source:
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    malformed += 1
                    continue
                if not isinstance(entry, dict):
                    malformed += 1
                    continue
                event = entry.get("event")
                identifier = entry.get("id")
                if not isinstance(identifier, str) or not RECORD_ID.fullmatch(identifier):
                    malformed += 1
                elif (
                    event == "call"
                    and entry.get("skill") in SKILLS
                    and entry.get("trigger") in TRIGGERS
                    and isinstance(entry.get("mode"), str)
                    and TOKEN.fullmatch(entry["mode"])
                ):
                    calls[identifier] = (entry["skill"], entry["mode"], entry["trigger"])
                elif event == "outcome" and entry.get("result") in RESULTS:
                    latest[identifier] = entry["result"]
                else:
                    malformed += 1

    rows: Dict[tuple, Dict[str, int]] = {}
    for identifier, (skill, mode, trigger) in calls.items():
        row = rows.setdefault((skill, mode), {})
        row["calls"] = row.get("calls", 0) + 1
        row[trigger] = row.get(trigger, 0) + 1
        result = latest.get(identifier, "no_outcome")
        row[result] = row.get(result, 0) + 1
    orphan = sum(1 for identifier in latest if identifier not in calls)

    columns = ["skill", "mode", "calls", "user", "agent", *RESULTS, "no_outcome"]
    table = [columns]
    for (skill, mode), row in sorted(rows.items()):
        table.append([skill, mode] + [str(row.get(name, 0)) for name in columns[2:]])
    widths = [max(len(line[index]) for line in table) for index in range(len(columns))]
    for line in table:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())
    print(f"outcomes without call: {orphan}")
    print(f"malformed lines: {malformed}")


def main(argv: Optional[List[str]] = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    help_requested = "-h" in arguments or "--help" in arguments
    try:
        path = log_path()
    except Exception as error:  # noqa: BLE001 - 記録の失敗でスキルを止めない
        if not help_requested:
            print(f"usage-log: error {type(error).__name__}", file=sys.stderr)
            return 0
        path = None
    # 無効のときは引数を検証せずに終える。--helpだけは無効でも表示する。
    if path is None and not help_requested:
        print(DISABLED_MESSAGE)
        return 0
    args = build_parser().parse_args(arguments)
    if path is None:
        print(DISABLED_MESSAGE)
        return 0
    try:
        if args.command == "record":
            record(path, args)
        elif args.command == "outcome":
            outcome(path, args)
        else:
            summary(path)
    except Exception as error:  # noqa: BLE001 - 記録の失敗でスキルを止めない
        print(f"usage-log: error {type(error).__name__}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
