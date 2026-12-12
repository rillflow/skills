# 利用記録

このスキルが何回使われたか、誰が起動したか、推奨が採用されたかを、会話の内容を読まずに数えるための記録である。既定では無効である。[SKILL.md](../SKILL.md)の利用記録節から参照する。相対パスはスキルのディレクトリを基準とする。

記録は利用者の端末のファイルに追記するだけで、どこにも送信しない。[usage_log.py](../scripts/usage_log.py)はPython 3.9以降の標準ライブラリだけで動く。ideation・throughlineスキルにも同じスクリプトがあり、複数を入れた場合は同じ記録先に書く。

## 記録する項目

`record`は呼び出し1回につき1行、`outcome`は結果1件につき1行を追記する。既存の行は書き換えない。

| 項目 | 行 | 内容 |
|---|---|---|
| `event` | 両方 | `call`または`outcome` |
| `id` | 両方 | `record`が生成した12桁の16進数 |
| `ts` | 両方 | 記録したUTC時刻（ISO 8601） |
| `skill` | call | `cross-check` |
| `mode` | call | `full` |
| `trigger` | call | 利用者が依頼した場合は`user`、呼び出し元が自分の判断で使った場合は`agent` |
| `tool` | call | 環境変数`CODEX_THREAD_ID`があれば`codex`、`CLAUDECODE`か`CLAUDE_CODE_ENTRYPOINT`があれば`claude`、どれもなければ`null` |
| `session` | call | 環境変数`CODEX_THREAD_ID`・`CLAUDE_SESSION_ID`・`CLAUDE_CODE_SESSION_ID`のうち、この順で最初にある値。どれもなければ`null` |
| `status` | call | 報告1行目が`完了`なら`completed`、`未完了`なら`incomplete`、`未実行`なら`not_run` |
| `calls` | call | `scripts/ask.sh`を起動した回数 |
| `rounds` | call | 手順3で交換したラウンド数 |
| `exit_codes` | call | 各`ask.sh`の終了コードを起動順に並べた配列。`ask.sh`を起動しなかった場合は`--exit-codes`を省く |
| `result` | outcome | 下の表の4値 |

問い、主張、会話の内容を入れる項目はない。`--mode`と`--status`は`[a-z0-9_-]{1,32}`、数値は0以上の整数、終了コードは整数に限る。終了コードは`--exit-codes=-15,0`のように`=`でつないで渡す。空白で区切ると、`-`で始まる値を引数解析が別のオプションと見なして拒否する。これ以外の値を渡すと、何も書かずに終了コード64で終わる。

## 結果の定義

| 値 | 判定 |
|---|---|
| `adopted` | 推奨どおりに進めた |
| `modified` | 推奨を変更して進めた |
| `rejected` | 利用者が推奨を明示的に断った |
| `ignored` | 推奨を使わずに会話が次へ進んだ |

`outcome`は1回の`record`につき一度だけ実行する。同じidに複数の`outcome`があれば、集計では最後の行を使う。

## 有効にする・無効にする

記録先は次の順に決まる。

1. 環境変数`SKILL_USAGE_LOG`に絶対パスを設定すると、そのファイルに記録する。`~`は展開する。値の前後の空白を除き、大文字と小文字を区別せずに`off`・`0`・`false`・`no`のいずれかなら無効である。相対パスも無効として扱い、現在のフォルダにファイルを作成しない。
2. 未設定なら`${XDG_STATE_HOME:-~/.local/state}/skill-usage/calls.jsonl`に記録する。ただし、このフォルダが存在する場合だけである。スクリプトはフォルダを作成しない。

```bash
mkdir -p ~/.local/state/skill-usage   # 有効にする
export SKILL_USAGE_LOG=off            # このシェルで無効にする
```

常に無効に戻すには、`skill-usage`フォルダを削除する。

無効のときは引数を検証せず、`usage-log: disabled`の1行を出力して終了コード0で終わる。書き込みに失敗した場合も終了コード0で終わり、標準エラーに`usage-log: error <例外名>`を出力する。記録の失敗は、クロスチェックの結果に影響しない。記録ファイルの権限は、記録のたびに0600にする。1行を1回の書き込みで追記するため、複数のエージェントが同時に記録しても行は混ざらない。

## 集計

```bash
scripts/usage_log.py summary
```

スキルとモードの組ごとに、呼び出し数（`calls`）、起動した側の内訳（`user`・`agent`）、結果ごとの件数、結果のない呼び出し数（`no_outcome`）を表で出力する。表の後に、対応する呼び出しがない結果の数と、読めなかった行の数を出力する。読めなかった行は数えて読み飛ばす。
