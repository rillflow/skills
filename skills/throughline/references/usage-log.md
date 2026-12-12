# 利用記録

このスキルがどのモードで何回使われたか、誰が起動したか、示した次の行動が採用されたかを、会話の内容を読まずに数えるための記録である。既定では無効である。[SKILL.md](../SKILL.md)の利用記録節から参照する。以下のコマンドのパスは、このスキルのフォルダ(`SKILL.md`がある場所)を起点にした相対パスである。

記録は利用者の端末のファイルに追記するだけで、どこにも送信しない。[usage_log.py](../scripts/usage_log.py)はPython 3.9以降の標準ライブラリだけで動く。ideation・cross-checkスキルにも同じスクリプトがあり、複数を入れた場合は同じ記録先に書く。

## 記録する項目

`record`は呼び出し1回につき1行、`outcome`は結果1件につき1行を追記する。既存の行は書き換えない。

| 項目 | 行 | 内容 |
|---|---|---|
| `event` | 両方 | `call`または`outcome` |
| `id` | 両方 | `record`が生成した12桁の16進数 |
| `ts` | 両方 | 記録したUTC時刻(ISO 8601) |
| `skill` | call | `throughline` |
| `mode` | call | `ask`、`prepare`、`digest`、`next`、`status`、`check`、`weekly` |
| `trigger` | call | 利用者が相談やこのスキルを求めた場合は`user`、エージェントが自分の判断で適用した場合は`agent` |
| `tool` | call | 環境変数`CODEX_THREAD_ID`があれば`codex`、`CLAUDECODE`か`CLAUDE_CODE_ENTRYPOINT`があれば`claude`、どれもなければ`null` |
| `session` | call | 環境変数`CODEX_THREAD_ID`・`CLAUDE_SESSION_ID`・`CLAUDE_CODE_SESSION_ID`のうち、この順で最初にある値。どれもなければ`null` |
| `result` | outcome | 下の表の4値 |

案件コード、案件名、顧客名、相談や記録の内容を入れる項目はない。コマンドのどこにもこれらを入れない。`--mode`は`[a-z0-9_-]{1,32}`に限る。これ以外の値を渡すと、何も書かずに終了コード64で終わる。

## 結果の定義

| 値 | 判定 |
|---|---|
| `adopted` | 示した次の行動をそのまま進めた |
| `modified` | 示した次の行動を変更して進めた |
| `rejected` | 利用者が示した次の行動を明示的に断った |
| `ignored` | 示した次の行動を使わずに会話が次へ進んだ |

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

無効のときは引数を検証せず、`usage-log: disabled`の1行を出力して終了コード0で終わる。書き込みに失敗した場合も終了コード0で終わり、標準エラーに`usage-log: error <例外名>`を出力する。記録の失敗は、スキルが返す結果に影響しない。記録ファイルの権限は、記録のたびに0600にする。1行を1回の書き込みで追記するため、複数のエージェントが同時に記録しても行は混ざらない。

## 集計

```bash
scripts/usage_log.py summary
```

スキルとモードの組ごとに、呼び出し数(`calls`)、起動した側の内訳(`user`・`agent`)、結果ごとの件数、結果のない呼び出し数(`no_outcome`)を表で出力する。表の後に、対応する呼び出しがない結果の数と、読めなかった行の数を出力する。読めなかった行は数えて読み飛ばす。
