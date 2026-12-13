#!/usr/bin/env bash
# cross-check: 相手のモデルのCLIを非対話で1回呼び、応答・stderr・metaを残す。
# 使い方: ask.sh <codex|claude> --prompt-file <F> --out-dir <D> [--cwd <dir>] [--timeout <秒>] [--model <id>] [--effort <low|medium|high|xhigh>] [--codex-record <F>]
# 終了コード: 0 成功 / 124 時間切れ / 2 使い方の誤り(CROSS_CHECK_HOOK_REPLYの不正を含む) / 3 応答本文なし / 4 モデル未確認 / 5 モデル不一致(拒否・代替) / 6 応答復元不可 / それ以外はCLIの終了コード(成果物エラー・状態JSON不正・終了処理の失敗では0の場合も1)。優先順はreferences/scripts.mdの終了コードの項を参照
set -u

usage() { sed -n '3,4p' "$0" | sed 's/^# //' >&2; exit 2; }
require_value() {
  [ "$#" -ge 2 ] && [ -n "$2" ] || usage
  case "$2" in --*) usage ;; esac
}

[ $# -ge 1 ] || usage
SIDE="$1"; shift
case "$SIDE" in codex|claude) ;; *) usage ;; esac

PROMPT_FILE=""; OUT_DIR=""; CWD="$PWD"; TIMEOUT=600; MODEL=""; EFFORT="medium"; CODEX_RECORD=""
while [ $# -gt 0 ]; do
  case "$1" in
    --prompt-file|--out-dir|--cwd|--timeout|--model|--effort|--codex-record) require_value "$@" ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
  case "$1" in
    --prompt-file) PROMPT_FILE="${2:-}"; shift 2 ;;
    --out-dir) OUT_DIR="${2:-}"; shift 2 ;;
    --cwd) CWD="${2:-}"; shift 2 ;;
    --timeout) TIMEOUT="${2:-}"; shift 2 ;;
    --model) MODEL="${2:-}"; shift 2 ;;
    --effort) EFFORT="${2:-}"; shift 2 ;;
    --codex-record) CODEX_RECORD="${2:-}"; shift 2 ;;
  esac
done
[ -n "$PROMPT_FILE" ] && [ -f "$PROMPT_FILE" ] || { echo "prompt file not found: $PROMPT_FILE" >&2; exit 2; }
[ -n "$OUT_DIR" ] || usage
[ -d "$CWD" ] || { echo "cwd not found: $CWD" >&2; exit 2; }
CWD="$(CDPATH= cd -- "$CWD" && pwd -P)" || exit 2
case "$EFFORT" in low|medium|high|xhigh) ;; *) echo "effort must be low|medium|high|xhigh" >&2; exit 2 ;; esac
case "$TIMEOUT" in ''|*[!0-9]*) echo "timeout must be integer seconds" >&2; exit 2 ;; esac

mkdir -p "$OUT_DIR"
STAMP="$(date +%Y%m%dT%H%M%S)-$$"
BASE="$OUT_DIR/$SIDE-$STAMP"
OUT="$BASE.out"; ERR="$BASE.err"; META="$BASE.meta.json"; RAW="$BASE.raw.json"
: > "$OUT"; : > "$ERR"

REQUESTED_MODEL="$MODEL"
START_EPOCH=$(date +%s); START_ISO=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# プロンプトはファイルのリダイレクトでstdinに渡し、EOFを保証する。
# モデルは明示値またはCLI既定値を使い、自動で切り替えない。
if [ "$SIDE" = codex ]; then
  MODEL_ARGS=()
  [ -n "$MODEL" ] && MODEL_ARGS=(-c "model=\"$MODEL\"")
  CLI=(codex exec --skip-git-repo-check -s read-only ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"} \
      -c "model_reasoning_effort=\"$EFFORT\"" -C "$CWD" -)
  CLI_OUT="$OUT"
else
  MODEL_ARGS=()
  [ -n "$MODEL" ] && MODEL_ARGS=(--model "$MODEL")
  # 書き込み系ツールを止め、権限モードをdefaultに固定する(-pでは承認要求が拒否される)。
  CLI=(claude -p ${MODEL_ARGS[@]+"${MODEL_ARGS[@]}"} --effort "$EFFORT" --output-format stream-json --verbose \
      --permission-mode default --disallowedTools Edit Write NotebookEdit)
  CLI_OUT="$RAW"
fi
# CROSS_CHECK_HOOK_REPLYが不正な場合はCLIを起動せず、collect_meta.pyがmetaに使い方の誤り(2)を記録する。
RUNNER_ARGS=()
RECORD_ARGS=()
[ -z "$CODEX_RECORD" ] || RECORD_ARGS=(--codex-record "$CODEX_RECORD")
if [ "$SIDE" != codex ] && [ -n "$CODEX_RECORD" ]; then
  echo "--codex-record requires codex" >&2; exit 2
fi
if HOOK_ERROR="$(python3 "$(dirname "$0")/collect_meta.py" --check-hook-reply 2>&1)"; then
  RUNNER_RESULT="$(python3 "$(dirname "$0")/run_cli.py" --timeout "$TIMEOUT" --cwd "$CWD" \
    --stdin "$PROMPT_FILE" --stdout "$CLI_OUT" --stderr "$ERR" -- "${CLI[@]}" 2>> "$ERR")"
  EXIT=$?
  RUNNER_ARGS=(--runner-result "$RUNNER_RESULT")
else
  printf '%s\n' "$HOOK_ERROR" | tee -a "$ERR" >&2
  EXIT=2
fi

END_EPOCH=$(date +%s); END_ISO=$(date -u +%Y-%m-%dT%H:%M:%SZ)

python3 "$(dirname "$0")/collect_meta.py" --side "$SIDE" --model "$MODEL" --model-requested "$REQUESTED_MODEL" --effort "$EFFORT" \
  --exit-code "$EXIT" ${RUNNER_ARGS[@]+"${RUNNER_ARGS[@]}"} ${RECORD_ARGS[@]+"${RECORD_ARGS[@]}"} --timeout "$TIMEOUT" \
  --started-at "$START_ISO" --ended-at "$END_ISO" --elapsed $((END_EPOCH - START_EPOCH)) \
  --prompt-file "$PROMPT_FILE" --cwd "$CWD" --out "$OUT" --err "$ERR" --raw "$RAW" --meta "$META"
