#!/usr/bin/env python3
"""ask.shの実行結果から応答本文とmetaを確定する。

CodexはCLI出力と明示された個別記録、Claudeはstream-json出力から、
実際に使われたモデルとeffortを読み取る。終了コードはask.shの規約に従う。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import warnings
import sys

from claude_events import read_claude
from pathlib import Path

# 点検の返答の定型句。環境変数CROSS_CHECK_HOOK_REPLYが未設定または空なら、検出と復元を行わない。
MAX_HOOK_REPLY_CHARS = 400
CLAUDE_ERROR_KEYS = (
    "error_kind", "error_status", "error_origin", "is_api_error_message",
    "rate_limit_info", "rate_limit_events", "rate_limit_events_safe", "error_details",
    "is_error", "valid", "schema_errors", "error_params_empty", "error_params")
REJECT = re.compile(
    r"unrecognized_model|issue with the selected model|model is not supported"
    r"|Model metadata for `[^`]+` not found"
)


def read_text(path: str, limit: int | None = None) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read() if limit is None else f.read(limit)
    except OSError:
        return ""


def explicit_codex_record(path: str, session_id: str | None) -> tuple[str, str, str]:
    source = Path(path).expanduser()
    if not session_id or source.is_symlink() or not source.is_file():
        raise ValueError("explicit record unavailable")
    identities = []
    raw = source.read_bytes()
    text = raw.decode("utf-8")
    for line in text.splitlines():
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError("invalid record")
        payload = value.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValueError("invalid record payload")
        if value.get("type") == "turn_context" and any(payload.get(key) is not None and not isinstance(payload[key], str) for key in ("model", "effort")):
            raise ValueError("invalid model metadata")
        if value.get("type") == "session_meta":
            identities.append((value.get("payload") or {}).get("id"))
    if not identities or any(value != session_id for value in identities):
        raise ValueError("record session mismatch")
    return str(source), text, hashlib.sha256(raw).hexdigest()


def read_rollout(path: str, text: str | None = None) -> tuple[str | None, str | None, list[str]]:
    model = effort = None
    messages: list[str] = []
    text = Path(path).read_text(encoding="utf-8") if text is None else text
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        payload = rec.get("payload") or {}
        channel, phase = payload.get("channel"), payload.get("phase")
        final = ((channel == "final" and phase in (None, "final_answer"))
                 or (channel is None and phase == "final_answer"))
        if (rec.get("type") == "response_item" and payload.get("type") == "message"
                and payload.get("role") == "assistant" and final):
            text = "".join(
                c.get("text", "") for c in payload.get("content", [])
                if isinstance(c, dict) and c.get("type") == "output_text"
            ).strip()
            if text:
                messages.append(text)
        if rec.get("type") == "turn_context":
            model = payload.get("model") or model
            effort = payload.get("effort") or effort
    return model, effort, messages


def add_note(meta: dict, note: str) -> None:
    meta["note"] = f"{meta['note']}; {note}" if meta["note"] else note


def collect_codex(meta: dict, out: str, errtxt: str, hook_reply: str, record_file: str | None = None) -> None:
    header_model = re.search(r"^model:\s*(\S+)", errtxt, re.M)
    session = re.search(r"^session id:\s*(\S+)", errtxt, re.M)
    if session:
        meta["session_id"] = session.group(1)
        rollout = None
        if record_file:
            try:
                rollout, record_text, meta["record_sha256"] = explicit_codex_record(record_file, session.group(1))
                model, effort, messages = read_rollout(rollout, record_text)
            except (OSError, ValueError, TypeError, AttributeError, UnicodeError):
                rollout = None
                meta["record_error"] = "explicit_record_unverified"
        if rollout:
            meta["rollout_file"] = rollout
            if effort:
                meta["effort"] = effort
                meta["effort_source"] = "rollout turn_context.payload.effort"
            if model:
                meta["model_observed"] = model
                meta["model_observed_source"] = "rollout turn_context.payload.model"
                if header_model and header_model.group(1) != model:
                    add_note(meta, f"stderr header model={header_model.group(1)} differs from rollout")
            replace_hook_reply(meta, out, messages, hook_reply)
    if record_file and not session:
        meta["record_error"] = "session_id_unobserved"
    if meta["model_observed"] is None and header_model:
        meta["model_observed"] = header_model.group(1)
        meta["model_observed_source"] = "stderr header"
    if meta["effort"] is None:
        r = re.search(r"^reasoning effort:\s*(\S+)", errtxt, re.M)
        if r:
            meta["effort"] = r.group(1)
            meta["effort_source"] = "stderr header reasoning effort"


def hook_reply_error(hook_reply: str) -> str | None:
    """CROSS_CHECK_HOOK_REPLYの値を検証する。不正な正規表現と空文字列に一致する値は設定の誤りとする。"""
    if not hook_reply:
        return None
    try:
        pattern = re.compile(hook_reply)
        # 判定は値を包んだ式で行う。先頭のインラインフラグなど、包むと不正になる値もここで止める。
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            re.compile(hook_reply_regex(hook_reply))
    except (re.error, Warning) as ex:
        return f"CROSS_CHECK_HOOK_REPLY is not a valid regular expression: {ex}"
    if pattern.fullmatch(""):
        return "CROSS_CHECK_HOOK_REPLY matches the empty string"
    return None


def hook_reply_regex(hook_reply: str) -> str:
    """定型句と句読点の繰り返しに一致する式。検証と判定で同じ式を使う。"""
    return rf"(?:(?:{hook_reply})[\s。.!！?？]*)+"


def is_hook_reply(text: str, hook_reply: str) -> bool:
    """点検の定型句と句読点だけで構成された短い応答を判定する。定型句が空なら常にFalse。"""
    return bool(hook_reply and text and len(text) < MAX_HOOK_REPLY_CHARS
                and re.fullmatch(hook_reply_regex(hook_reply), text))


def replace_hook_reply(meta: dict, out: str, messages: list[str], hook_reply: str) -> None:
    """最後のfinalが点検の返答と一致する場合だけ、直前のfinalを復元する。"""
    last = read_text(out).strip()
    if not is_hook_reply(last, hook_reply) or not messages or messages[-1] != last:
        return
    bodies = [m for m in messages[:-1] if not is_hook_reply(m, hook_reply)]
    if not bodies:
        return
    os.replace(out, out + ".hook")
    with open(out, "w", encoding="utf-8") as f:
        f.write(bodies[-1] + "\n")
    add_note(meta, "last message was a hook check reply; .out holds the preceding final response, original in .out.hook")


def collect_claude(meta: dict, out: str, raw: str, timed_out: bool, hook_reply: str) -> int | None:
    meta["raw"] = raw
    parsed = read_claude(raw)
    if not parsed["valid"]:
        meta["claude_error"] = {k: parsed[k] for k in CLAUDE_ERROR_KEYS}
        if not timed_out:
            add_note(meta, "claude output has no valid terminal result: " + ", ".join(parsed["schema_errors"]))
        return None
    if not parsed["is_error"] and is_hook_reply(parsed["body"].strip(), hook_reply):
        recovered = read_claude(meta["err"])
        if (recovered["valid"] and not recovered["mixed_sessions"] and not parsed["mixed_sessions"]
                and not recovered["is_error"] and recovered["body"].strip()
                and not is_hook_reply(recovered["body"].strip(), hook_reply)
                and recovered["session_id"] and recovered["session_id"] == parsed["session_id"]
                and recovered["models"] and recovered["models"] == parsed["models"]):
            parsed = recovered
            add_note(meta, "hook reply replaced by an attested terminal result from structured stderr; raw sources preserved")
    sid = parsed["session_id"]
    meta["session_id"] = sid
    meta["claude_error"] = {k: parsed[k] for k in CLAUDE_ERROR_KEYS}
    if parsed["models"]:
        meta["model_observed"] = ",".join(parsed["models"])
        meta["model_observed_source"] = "claude terminal result modelUsage"
    with open(out, "w", encoding="utf-8") as f:
        f.write(parsed["body"])
    if parsed["is_error"]:
        add_note(meta, f"claude reported is_error=true subtype={parsed['subtype']}")
        return 1
    return None


def collect(args: argparse.Namespace) -> tuple[dict, int]:
    exit_code = args.exit_code
    hook_error = hook_reply_error(args.hook_reply)
    hook_reply = "" if hook_error else args.hook_reply
    timed_out = args.timed_out
    runner_note = None
    runner = None
    runner_state = "not_provided"
    if args.runner_result is not None:
        try:
            result = json.loads(args.runner_result)
            if (not isinstance(result, dict) or type(result.get("exit_code")) is not int
                    or result["exit_code"] != exit_code or not 0 <= exit_code <= 255
                    or type(result.get("timeout")) is not bool
                    or (result["timeout"] and exit_code != 124)
                    or (result.get("cancel_signal") is not None and
                        (type(result["cancel_signal"]) is not int or result["cancel_signal"] not in (2, 15)
                         or (not result["timeout"] and exit_code != 128 + result["cancel_signal"])))
                    or (result.get("launch_error") is not None and
                        (not isinstance(result["launch_error"], str) or exit_code == 0))):
                raise ValueError("inconsistent exit_code, timeout or launch_error")
            runner = result
            runner_state = "valid"
            timed_out = result["timeout"]
            if result.get("launch_error"):
                runner_note = "launch_error: " + result["launch_error"]
            if result.get("cancel_signal"):
                runner_note = (runner_note + "; " if runner_note else "") + f"cancelled by signal {result['cancel_signal']}"
        except (ValueError, TypeError) as ex:
            runner_note = f"invalid runner result (helper exit {exit_code}): {ex}"
            exit_code = exit_code or 1
            timed_out = None
            runner_state = "invalid"
    meta = {
        "side": args.side,
        "model_requested": (args.model if args.model_requested is None else args.model_requested) or None,
        "model_primary": args.model or None,
        "model_observed": None,
        "model_observed_source": None,
        "model_mismatch": None,
        "effort_requested": args.effort,
        "effort": None,
        "effort_source": None,
        "effort_mismatch": None,
        "session_id": None,
        "exit_code": exit_code,
        "timeout": timed_out,
        "timeout_sec": args.timeout,
        "started_at": args.started_at,
        "ended_at": args.ended_at,
        "elapsed_sec": args.elapsed,
        "prompt_file": os.path.abspath(args.prompt_file),
        "cwd": args.cwd,
        "out": args.out,
        "err": args.err,
        "status": None,
        "note": runner_note,
        "runner_result_raw": args.runner_result,
        "runner_state": runner_state,
        "cleanup_complete": runner.get("group_cleanup_complete") if runner else None,
        "process_reaped": runner.get("process_reaped") if runner else None,
        "cleanup_errors": runner.get("cleanup_errors", []) if runner else [],
        "execution": {k: runner.get(k) for k in ("pid", "pgid", "euid", "runner_pid", "runtime", "executable")} if runner else None,
        "attempts": runner.get("attempts", []) if runner else [],
        "model_attempted": args.model or None,
        "approved_fallback": False,
        "fallback_reason": None,
        "artifact_errors": runner.get("artifact_errors", []) if runner else [],
        "cli_returncode": runner.get("cli_returncode") if runner else None,
    }
    if hook_error:
        add_note(meta, hook_error)
    errtxt = read_text(args.err)
    if args.side == "codex":
        collect_codex(meta, args.out, errtxt, hook_reply, args.codex_record)
    else:
        forced = collect_claude(meta, args.out, args.raw, timed_out, hook_reply)
        if forced is not None and exit_code == 0:
            exit_code = forced

    body = read_text(args.out)
    output_unverified = is_hook_reply(body.strip(), hook_reply)
    if output_unverified:
        add_note(meta, "hook check reply could not be matched to a preceding final response; original .out preserved")
    requested, observed = meta["model_attempted"], meta["model_observed"]
    if requested and observed:
        meta["model_mismatch"] = requested not in observed.split(",")
    reject = REJECT.search(errtxt + "\n" + body[:2000])
    if reject and exit_code != 0:
        meta["model_mismatch"] = True
        add_note(meta, "model rejected: " + reject.group(0))
    if meta["effort"] is not None:
        meta["effort_mismatch"] = meta["effort"] != meta["effort_requested"]

    if hook_error:
        meta["status"], exit_code = "usage_error", 2
    elif timed_out:
        meta["status"], exit_code = "timeout", 124
    elif meta["artifact_errors"]:
        meta["status"] = "error"
        exit_code = exit_code or 1
    elif runner_state == "invalid":
        meta["status"] = "error"
    elif runner and (runner.get("cleanup_errors") or (runner.get("pid") is not None and runner.get("process_reaped") is False)
                     or runner.get("group_cleanup_complete") is False):
        meta["status"] = "cleanup_error"
        exit_code = exit_code or 1
    elif meta["model_mismatch"] is True:
        meta["status"], exit_code = "model_mismatch", 5
    elif exit_code != 0:
        meta["status"] = "error"
    elif meta.get("record_error"):
        meta["status"], exit_code = "record_unverified", 2
    elif not body.strip():
        meta["status"], exit_code = "empty_output", 3
    elif observed is None:
        meta["status"], exit_code = "model_unverified", 4
    elif output_unverified:
        meta["status"], exit_code = "output_unverified", 6
    else:
        meta["status"] = "ok"
    meta["exit_code"] = exit_code
    return meta, exit_code


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--side", choices=["codex", "claude"], required=True)
    p.add_argument("--model", default="")
    p.add_argument("--codex-record", help="このCodex呼出に対応する許可済みの個別記録。自動探索しない")
    p.add_argument("--model-requested", default=None)
    p.add_argument("--effort", required=True)
    p.add_argument("--exit-code", type=int, required=True)
    p.add_argument("--timed-out", action="store_true")
    p.add_argument("--runner-result")
    p.add_argument("--timeout", type=int, required=True)
    p.add_argument("--started-at", required=True)
    p.add_argument("--ended-at", required=True)
    p.add_argument("--elapsed", type=int, required=True)
    p.add_argument("--prompt-file", required=True)
    p.add_argument("--cwd", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--err", required=True)
    p.add_argument("--raw", required=True)
    p.add_argument("--meta", required=True)
    p.add_argument("--hook-reply", default=os.environ.get("CROSS_CHECK_HOOK_REPLY", ""))
    args = p.parse_args(argv)
    if args.codex_record and args.side != "codex":
        p.error("--codex-record requires codex")
    return args


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--check-hook-reply"]:
        # ask.shがCLIを起動する前に、CROSS_CHECK_HOOK_REPLYの設定の誤りを検出する。
        error = hook_reply_error(os.environ.get("CROSS_CHECK_HOOK_REPLY", ""))
        if error:
            print(error, file=sys.stderr)
            return 2
        return 0
    args = parse(argv)
    meta, code = collect(args)
    with open(args.meta, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(args.meta)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
