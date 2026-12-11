# スクリプトの実装契約

[SKILL.md](../SKILL.md)のスクリプト節から参照する。`scripts/`の各ファイルが守る動作、`.meta.json`のフィールドの意味、終了コードの決め方を定める。相対パスはスキルのディレクトリを基準とする。

| ファイル | 役割 |
|---|---|
| `scripts/ask.sh` | 引数を検証し、相手のCLIの起動を`run_cli.py`に、metaの確定を`collect_meta.py`に依頼する |
| `scripts/run_cli.py` | CLIを専用プロセスグループで実行し、終了コード・時間切れ・起動エラーなどの状態JSONを`ask.sh`へ返す。Fableを明示した場合の二度目の試行もここで行う |
| `scripts/claude_events.py` | Claudeの公開イベントを型検証し、回答と構造化された失敗理由を取り出す。切り替えの条件を判定する |
| `scripts/collect_meta.py` | 実行ログからモデルとeffortを確認し、応答本文とmetaと終了コードを確定する |
| `scripts/usage_log.py` | 任意の利用記録を追記・集計する。項目と有効にする方法は[usage-log.md](usage-log.md)にある |

## 入力と作業フォルダ

- `--effort`を明示する条件は[SKILL.md](../SKILL.md)のスクリプト節にある。
- プロンプトは実行前に読み取り、匿名一時ファイルからstdinへ渡してEOFを保証する。Claude側の二つの試行には、最初に読み取った同じ本文を使う。各試行の`prompt_sha256`で照合できる。
- `--cwd`は呼び出し元を基準に一度だけ絶対パスへ解決し、CLIとmetaに同じ作業フォルダを渡す。プロンプトと出力先の相対パスは、呼び出し元を基準にする。
- effortは、Claudeには`claude -p --effort`、Codexには`-c model_reasoning_effort`で渡す。

## 出力ファイル

`<D>/<side>-<時刻>-<pid>`を接頭辞として、次のファイルを残す。

| ファイル | 中身 |
|---|---|
| `.out` | 応答本文。Fableを明示して二度試行した場合は最終試行の回答 |
| `.err` | stderr |
| `.meta.json` | 依頼したモデル、実行ログで確認したモデルとその出典、effort、終了コード、開始・終了時刻、所要秒、時間切れの有無、状態 |
| `.raw.json` | Claude側のCLIが出した`--output-format stream-json --verbose`の原本 |
| `.attempt-1.raw.json`・`.attempt-1.out`・`.attempt-1.err` | Claude側でFableを明示した実行の初回試行。二度目があれば同様に`.attempt-2.*`を残す |
| `.out.hook` | 点検の返答を復元した場合の元の応答（Codex側） |

`run_cli.py`の状態JSONの原文は`.meta.json`の`runner_result_raw`に保存し、別の状態ファイルは作成しない。

## モデルの選択

- `--model`を省くと、両側ともCLIの既定モデルを使い、CLIへモデルを渡さない。切り替えの方針も適用しない。metaの`model_requested`・`model_primary`・`model_attempted`はnullとし、実行結果で確認したモデルを`model_observed`に記録する。`model_mismatch`は原則nullのままにする。ただし、CLIが失敗し、stderrか応答本文の先頭2000字にモデルの拒否を示すエラー文があれば、`model_mismatch`をtrue、終了コードを5（`model_mismatch`）とする。実行結果でモデルを確認できなければ、終了コード4（`model_unverified`）とする。
- 明示したモデルはそのまま要求する。この選択はhelper内だけに適用し、利用者の設定は変更しない。
- `--model`の値は観測したモデルIDと完全一致で比較する。別名や接尾辞は補完しない。Claudeの`modelUsage`に複数のIDがある場合は、指定したIDが含まれるかを確認する。
- 実際のeffortはCodexのrolloutとClaudeのセッション記録から読み、依頼と異なれば`effort_mismatch`をtrueにする。effortの不一致は終了コードを変えない。

## Fableを明示した場合のOpusへの切り替え

Claude側で`--model`に`claude-fable-5-2`・`claude-fable-5-1`・`claude-fable-5`のいずれかを明示した場合だけ、初回の公開イベントが次のどちらかの条件を全て満たすときに`claude-opus-5-5`を一度要求する。この一覧は`claude_events.py`の`FABLE_MODELS`と`ask.sh`の`case`で同じにする。

| 原因（`fallback_reason`） | 条件 |
|---|---|
| `fable_request_usage_limit`（使用上限） | `api_error=usage_limit_reached`、`is_api_error_message=true`、`api_error_status=429`、`api_error_origin=first_party`で、`rate_limit_info.status=rejected`、`isUsingOverage=false`、`rateLimitType`が`five_hour`または`seven_day`である。`overageStatus`・`overageDisabledReason`・`limitScope`は全てnullまたは未指定とする。例外として、追加課金が無効な`overageStatus=rejected`と`overageDisabledReason=org_level_disabled`の組合せは、`limitScope`がnullまたは未指定なら受け付ける |
| `fable_request_model_requires_usage_credits`（モデル別credits要求） | `api_error=model_requires_usage_credits`、`is_api_error_message=true`、`api_error_status=429`、`api_error_origin=first_party`である。使用上限とは区別する。最終resultのsession_idが空でなく、同一セッションの記録に限る。構造化された追加パラメーターがなく、観測モデルIDが未取得または要求IDだけの場合に限る |

切り替えない場合と制約は次のとおりである。

- `org_level_disabled_until`などの支出上限、追加課金中、課金への同意が必要な状態、起動・認証・権限・通信・時間切れ・不明な429では切り替えない。モデル別credits要求では、他のエラー分類、支出上限・残高・組織方針・同意を示すパラメーターがある場合も対象にしない。
- 互換キーの`api_error_kind`・`apiError`、`apiErrorParams`、`isApiErrorMessage`も読み取る。同じフィールドの別名や複数イベントの値が食い違う場合、不正な型がある場合は切り替えず、原本と型検証の失敗理由を保持する。
- どちらの切り替えでも、購入・追加課金への同意・設定変更は行わない。既存の権限でOpusを試し、Opusも利用できなければ終了する。
- この使用上限はアカウント共通の場合があり、Opusも失敗し得る。二つの試行のエラーを残す。初回の子の回収やグループの終了を確認できない場合も、次を起動しない。
- 二つの試行は同じ本文・cwd・effortと一つの実行期限を共有する。残り時間がなければ二度目を起動しない。終了処理の猶予は期限後も最大4.5秒かかる。実際のCLI起動をそれぞれ呼び出し数に数え、手順0の上限に含める。

## metaのモデルと切り替えのフィールド

| フィールド | 意味 |
|---|---|
| `model_requested` | 利用者の指定。省略時はnull |
| `model_primary` | 初回要求。省略時はnull |
| `model_attempted` | 最終試行の要求。省略時はnull |
| `model_observed`・`model_observed_source` | 実行結果で確認したモデルとその出典 |
| `approved_fallback` | 承認されたOpusへの切り替えだけをtrueにする |
| `model_mismatch` | 依頼したモデルと異なるモデルへの代替や、モデルの拒否をtrueにする。モデルの拒否は、依頼したモデルが無い場合もtrueにする。それ以外で依頼したモデルが無ければnull |
| `fallback_reason`（最上位） | 実際に切り替えた場合の原因 |
| `attempts[].fallback_eligible`・`attempts[].fallback_reason` | 各試行での切り替え条件の成立と原因。`fable_request_usage_limit`と`fable_request_model_requires_usage_credits`を区別し、元の`error_kind`も保持する |
| `attempts[].quota_eligible` | 互換フィールド。使用上限の場合だけtrueにする |

## 点検の返答の復元

書き込み後の点検を求めるフックなどが動く環境では、Codex側・Claude側とも最後の応答が短い点検の返答になる場合がある。この返答を検出して直前の最終応答を復元するには、点検の定型句の正規表現を環境変数`CROSS_CHECK_HOOK_REPLY`に設定する。

- 既定では無効である。`CROSS_CHECK_HOOK_REPLY`が未設定または空なら、両側とも検出も復元も行わず、応答をそのまま採用する。短い応答だけを理由に終了コード6にはならない。
- 設定例: `CROSS_CHECK_HOOK_REPLY='点検しました|修正が必要な箇所はありません|점검했습니다|고칠 것이 없습니다'`
- 設定した場合、400字未満で、定型句と句読点だけの応答を復元の対象にする。両側の判定に同じ値を使う。
- 正規表現として不正な値、先頭にインラインフラグを付けた値（`(?i)ok`など）、空文字列に一致する値（`a|`など）は設定の誤りとする。`ask.sh`はCLIを起動せずに理由をstderrと`.err`に出力し、metaの状態を`usage_error`、終了コードを2にする。`collect_meta.py`を直接実行した場合も同じ状態と終了コードにする。
- Codex側の復元にはrolloutの`response_item`にある`assistant`の最終応答だけを使う。`channel=final`、またはchannelが無い場合の`phase=final_answer`で識別する。両方の値が矛盾するメッセージは使わない。最後に記録された最終応答が`.out`と一致すれば、点検の返答を除いた直前の最終応答を長さに関係なく復元する。復元先は`.out`とし、元の応答を`.out.hook`に残す。途中の検討・進捗や、最終応答と識別できないメッセージは復元に使わない。
- Claude側では、最終回答が点検の定型句だけの場合、stderrにある構造化された最終resultから復元できる。同じsession_idと、空でないmodelUsageのモデルID一覧が一致する必要がある。通常のstderr文字列だけでは復元しない。
- どちらの側でも、復元できなければ元の`.out`と原本を保持し、状態を`output_unverified`、終了コードを6にする。

## Claudeの出力の読み取り

`scripts/claude_events.py`は公開のtext・構造化エラー・最終resultだけを回答や判定に使い、thinkingを回答へ混ぜない。

## プロセスの実行と終了処理

| 場面 | 動作 |
|---|---|
| 実行 | CLIは専用プロセスグループで実行する |
| 時間切れ | TERMを送り、リーダーを回収する前に2秒後のKILLを送る。グループへの送信に失敗した場合は、未回収の直接子だけにKILLを送る。直接子の回収は最大2秒、グループの存在確認は最大0.5秒で終了する |
| 正常終了 | 回収したリーダーのIDには、終了シグナルを送らない |
| helperがSIGTERM・SIGINTを受けた | 専用グループへ直ちにKILLを送る。最初に受けたシグナルを`cancel_signal`として状態JSONに保持する。helperだけの取消では、SIGTERMは143、SIGINTは130とし、metaの状態を`error`、時間切れをfalseにする。既に時間切れになっている場合は、124と`timeout=true`を保持し、取消シグナルも別に記録する |
| CLIの起動失敗 | CLIが見つからなければ127、実行権限が無ければ126とし、`launch_error`を`note`へ記録する |

- グループが残る場合や権限で確認できない場合は、終了完了と記録しない。
- 終了処理は`process_reaped`・`cleanup_complete`・`cleanup_errors`で確認する。PID・PGID・実効UID・実行ファイル・PythonとOSの版を安全な診断情報として残す。終了処理の失敗で本来の時間切れや取消を消さない。
- CLI自身の終了は`cli_returncode`、helperの判定は`exit_code`で区別する。helperの終了コードは、CLIの終了コード、シグナル終了なら128+シグナル番号、時間切れなら124とする。CLI自身の終了コード124は、時間切れと区別して`error`にする。
- 状態JSONが空・不正・helperの終了コードと不一致の場合は、成功にせず理由をmetaの`note`へ記録する。`runner_state=invalid`とし、時間切れと終了処理の成否は`null`で残す。

## 終了コード

| 終了コード | 状態 |
|---|---|
| 0 | 成功 |
| 124 | 時間切れ |
| 2 | 使い方の誤り。`CROSS_CHECK_HOOK_REPLY`の設定の誤り（metaの状態は`usage_error`）を含む |
| 3 | 応答本文なし |
| 4 | モデル未確認 |
| 5 | モデル不一致（拒否・代替） |
| 6 | 応答復元不可（`CROSS_CHECK_HOOK_REPLY`を設定した場合だけ） |
| CLIの終了コード | 成果物エラー（`artifact_errors`）・状態JSON不正（`runner_state=invalid`）・終了処理の失敗（`cleanup_error`）・それ以外のCLIの失敗。その値が0なら1を返す |

判定は、`CROSS_CHECK_HOOK_REPLY`の設定の誤り、時間切れ、成果物エラー、状態JSON不正、終了処理の失敗、モデル不一致、CLIの失敗、応答本文なし、モデル未確認、応答復元不可の順に優先する。

## 認証エラー

認証エラーでは応答・stderrと公開エラー種別を残して終了する。`claude auth status`の`loggedIn=true`はローカルの資格情報の存在を表し、推論APIの認証成功を証明しない。別のモデルへの変更や再ログインを自動実行しない。

モデルとCLIの仕様: [モデル設定](https://code.claude.com/docs/en/model-config)、[認証](https://code.claude.com/docs/en/authentication)、[CLI参照](https://code.claude.com/docs/en/cli-reference)。
