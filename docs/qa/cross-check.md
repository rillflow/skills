# cross-checkの検証

更新日: 2026-12-09

応答の復元、CLIの終了処理、使用上限とFableのモデル別credits要求に応じたモデル選択を対象に、合成回帰試験とCLIの実行結果を記録します。モデルの判断品質や、不一致を交換する手順全体の検証は含みません。

## 環境とローカルでの検証

実行環境はmacOSです。全127件の回帰と静的検証にはPython 3.12.11を使いました。過去のPython 3.9.6による回帰とは区別します。以下のコマンドはリポジトリのルートで実行します。準備手順は[README](../../README.md)と共通です。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/validate.py
.venv/bin/python -m unittest discover -s tests -v
```

検証スクリプトは、3個のスキルと35個のMarkdownファイルで成功しました。

実際のモデルを呼び出さずに、引数の検証と合成CLIからの応答収集だけを確認する場合:

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_cross_check*.py' -v
bash -n skills/cross-check/scripts/ask.sh
git diff --check
```

## 合成入力による回帰試験

実在の業務資料は使っていません。rolloutとClaudeのJSONを一時フォルダに生成し、試験用CLIで起動の有無と応答収集を確認します。

| 対象 | 確認した動作 |
|---|---|
| 最終応答の復元 | 長いanalysis・commentary・種別不明のメッセージを除外し、最終応答だけを復元する |
| 最終応答の識別 | `channel=final`と、channelが無い場合の`phase=final_answer`を認識する。両方の値が矛盾する場合は除外する |
| 短い応答 | 短い最終応答も復元する。通常の答えに点検の定型句が含まれていても保持する |
| 復元できない応答 | 元の`.out`を保持し、`output_unverified`・終了コード6を返す |
| 失敗の優先順位 | CLIの失敗・時間切れ・モデル不一致・モデル未確認を、応答復元不可で上書きしない |
| モデルIDの比較 | Codexのrollout・stderrとClaudeのmodelUsageで、指定IDとの完全一致を確認する。接頭辞・接尾辞・大文字と小文字が異なるIDは終了コード5にする。Claudeで指定IDと補助モデルが併記された場合は受け付け、指定IDが無ければ不一致にする。モデル指定を省略した既存の複数モデルの観測も保持する |
| オプションの値 | 6種類のオプションで、値の欠落・空文字・次のオプションを渡す18ケースが終了コード2になる。正常な必須引数を先に指定し、CLIも出力フォルダも作成しないことを確認する |
| 正常な引数 | Codex・Claudeの試験用CLIを起動し、応答とモデルをmetaへ収集する |
| 相対パスの作業フォルダ | Codex・Claudeとも、空白を含むフォルダへの相対シンボリックリンクを解決し、実際の作業フォルダとmetaが同じ絶対パスになる。相対指定のプロンプトと出力先は呼び出し元を基準にする |
| CDPATHが設定された作業フォルダ | 呼び出し元とCDPATHの検索先の両方に同名フォルダを用意する。検索先だけのCDPATHと、現在のフォルダを先頭に含むCDPATHで、Codex・Claudeとも呼び出し元を選び、metaのcwdを改行の無い絶対パスにする。先頭がハイフンの名前、空白とシンボリックリンク、相対指定のstdin・出力先も確認する。子CLIへ渡す元のCDPATHは保持する |
| 時間切れと子プロセス | TERMで終了する親とTERMを無視する親の両方で、TERMを無視する子のheartbeatが戻り後に増えず、子のPIDも消える。別のグループで動かす無関係なプロセスは生存する |
| CLIの終了理由 | CLI自身の終了コード7・124と、SIGTERM終了の143を`error`として保持し、時間切れに変更しない |
| CLIの起動失敗 | 実行ファイルなしは127、実行権限なしは126とし、起動エラーの理由をmetaに保持する |
| helperの状態JSON | 空・不正なJSON・終了コードの不一致を成功にせず、原文と失敗理由をmetaに保持する |
| 呼び出しの取消 | 呼び出し元のグループ全体とhelper単体に、それぞれSIGTERM・SIGINTを送る。全体の取消では100ms待機し、呼び出し元が未終了なら強制終了する。分離されたCLI・子のheartbeat停止とPID消滅、無関係なプロセスの生存を確認する。helperだけの取消は143・130と`error`になり、時間切れにはならない |
| 初期化・回収の競合 | Popenとシグナル操作を差し替えた単体試験で、初期化中の取消を保持し、cleanup中の別のシグナルでも最初の取消理由を変えない。回収直後の取消では、既に無効化したグループIDへシグナルを送らない |

2026-10-27の修正前の実装では、相対指定の作業フォルダがCodexで二重に適用されました。CDPATHの影響で検索先が選ばれ、cdの出力がcwdに混ざる条件も再現しました。時間切れでは、親の終了後に残った子のheartbeatが増え続けました。モデルIDの部分一致により、`gpt-4.1`の指定で`gpt-4.1-mini`などを成功とする10条件も再現しました。2026-10-27の版では、これらの回帰試験を含む全53件の単体テストが成功しました。上表のオプションの18ケース、CDPATHの8条件、モデルIDの22条件は単体テスト内で個別に確認しています。

heartbeatを送る合成の子は30秒で自然終了します。取消の判定は開始後15秒未満、時間切れの判定は20秒未満に終えることも確認し、自然終了を検証の成功と取り違えないようにしています。既に回収されたPIDやファイルに残ったPIDへの一括終了処理は行いません。

## 終了状態とモデル選択の回帰（2026-10-28）

今回の修正では、killpgの権限エラーが終了処理から伝播し、helperの状態JSONを失う経路を合成入力で再現しました。CLI自身の124とhelperの時間切れは区別します。状態JSONが不正な場合、timeoutと終了処理の成否はnullで保持します。

| 対象 | 確認する境界 |
|---|---|
| 終了処理 | グループ送信のEPERM・ESRCH、直接子の回収失敗、入力を開けない場合もJSONを返す。timeoutと取消、CLI自身の終了理由を別々に保持する |
| 外部JSON | 最上位のnull・文字列・配列、message・content・modelUsage・result・system/session・構造化エラーの不正な型を未確認として扱い、原本を保持する |
| 入力の同一性 | 初回実行中に元ファイルが変わっても、二度目には凍結した初回の本文を渡す。入力の消失で状態JSONを失わない |
| 使用上限 | Fable要求の構造化されたアカウント使用上限だけでOpusを一度要求する。追加課金、支出上限、不明な429、認証、終了処理失敗では次を起動しない |
| 応答の出典 | stdoutが点検の返答だけの場合、同じセッションの構造化stderr最終resultと非空のモデルID一覧が一致するときだけ復元する。他セッション・他モデル・通常のstderr文字列・不正なmessageは復元しない |
| callerの試験用収集 | normal・auth failure・pre-tool quota・post-tool quotaの4条件で、native init・公開tool event・実CLIの終了・方針の終了・各attemptを分けて保持する。post-tool quotaではcallerを再起動しない |

前回の固定ソースで、QA権限の回帰4件を追加したcross-check関連の全64件が64.315秒で成功しました。runtimeの12件とmetadataの20件、QA権限の4件、caller収集のnormal・auth・pre-tool quota・post-tool quotaの4条件を含みます。試験前後で五つの実行ソースのSHA-256が一致しました。この結果は、以下のSDKイベント対応を追加した版の最終回帰とは区別します。

使用上限の匿名化fixtureの先頭行は、D2の公開エラーからSDKの`api_error`、`api_error_status`、`api_error_origin`、`is_api_error_message`と`api_error_params.rate_limit_info`を抽出したものです。セッションIDは置き換え、メッセージ本文は含めていません。最終resultの行はparserを検証する合成入力であり、実モデルの応答やモデル確認の証拠には使いません。parser・meta・公開イベント収集を通して同じエラー情報が残ることを確認します。`org_level_disabled`による追加課金の無効化と、`org_level_disabled_until`などの支出上限は区別します。別名キーの不一致、不正な型、イベント間の失敗情報の食い違いは切り替えの対象にしません。

2026-10-29のcredits要求対応前の固定ソースでは、全108件の単体テストが89.892秒で成功しました。検証スクリプトは3スキル・35Markdownファイルを検証しました。61ファイルのhashと権限は試験前後で一致しています。独立検証の11条件も通過しました。中間の全体試験では、CDPATHのCodex側1条件が外側の10秒で時間切れになりました。当時のfixtureが残っておらず、原因は未確認です。診断付きの同じ8条件は、製品5秒・外側10秒を変えず、0.887〜2.750秒で終了コード0でした。この結果で以前の失敗原因を確定しません。最終試験の合成helper40呼び出しでは、選択したCLIの実体・hash・引数・出力・metaを保存しました。実モデルの新規セッション二方向の結果は、この合成回帰には含めません。

取消試験は、heartbeatとPID記録で子の準備を確認してからシグナルを送ります。準備待ちと外側の回収予算を、製品のtimeoutから分離しました。未準備の場合はmeta・stderr・部分出力を診断用に残し、終了処理の成功としません。

以前の4条件では準備ファイルが無く試験が失敗しましたが、当時の一時フォルダを回収できず、起動遅延か実行失敗かは未確認です。同一条件の一つを診断付きで再実行し、準備1.889秒、全体2.494秒、実CLIのSIGKILL終了、helperの143、timeout=false、グループ終了を確認しました。この結果を以前の失敗原因の確定には使いません。

macOSで直接作成したsleepを使い、TERM成功後の未回収のZ状態にKILLを送ると、killpgがEPERMを返す境界を確認しました。その後のwaitは-15で、グループの存在確認はESRCHでした。途中の送信エラーと、後で確認できたグループの不在は両方保持します。実際のC1でEPERMが出た正確なシグナルは、当時のフィールドに無く未確認です。

QAのClaude callerでは、実際のインストール経路がcanonicalへのシンボリックリンクでも、Bashの許可は記述された経路と比較されます。D1はインストール経路の許可が欠け、helper要求2件が実行前に拒否されました。canonical・.agents・.claude・.codexの四つのhelperについて同じrealpathとSHA-256を確認し、direct・bashの形式で固定fixture向けの完全一致規則を生成する回帰を追加しました。別リポジトリの同名・同じ内容のコピー、別CLI・別fixture・別出力先は許可しません。公式仕様は[permissions](https://code.claude.com/docs/en/permissions)を参照してください。

開発版の新規セッション試験では、共通インストールをmainのままにし、プロジェクトの候補スキルを選択します。helperの許可対象は、候補と同じ実体を指すプロジェクト内のパスだけに限定します。共通インストールと候補のhashが同じとは仮定しません。実行したhelperのrealpathとSHA-256、nativeのスキル一覧と実際に読んだ候補本文を照合します。

このQA設定はhelperの実行を事前承認する一覧です。一般のRead権限全体を隔離するsecurity sandboxではありません。読み取り用Bash規則のwildcardは追加引数も含むため、全ての読み取りをfixture内へ強制するとは扱いません。実際の参照先は、公開合成fixtureと使用するインストール済みスキルに限るタスク範囲と公開イベントの監査で確認します。

Claude 2.1.311の同一実行文脈でversion・auth status・doctorを一度実行しました。全て終了コード0で、auth statusはloggedIn=trueでした。これはローカル資格情報の存在の確認であり、以前の認証失敗の解消や推論APIの認証成功を証明しません。再ログインや資格情報の変更は行っていません。

実サービスのFable使用上限からOpusへの切り替え、今回の修正後の新規caller二方向、利用者が報告したStopフック事例そのものの再現は、この合成回帰の結果に含めません。

## Fableのモデル別credits要求と新規セッション（2026-10-29）

実際のFable要求は、`api_error=model_requires_usage_credits`、`api_error_status=429`、`api_error_origin=first_party`で終了しました。assistantのモデル欄は`<synthetic>`、最終`modelUsage`は空で、判断応答を得ていません。変更前の候補では切り替えず、元のエラーと終了状態を保存しました。実行担当への委任もあり、caller自身の直接呼び出しという試験条件は満たしませんでした。

別の新規Codex callerでは、明示したOpusへの直接呼び出しを確認しました。候補スキルのnative一覧と本文全体、初期判断23行の再閲覧、caller自身のpeer実行、Opus/highの応答回収、初期判断のhash・mtime不変を公開記録で確認しました。peerは86秒・終了コード0で、callerは2026-10-29T01:56:08.772281Zから02:02:51.891059Zまでに終了しました。双方でtimeoutはfalse、子の回収とグループの終了は確認済みです。これは変更前の固定ソースによる明示Opusの基礎確認であり、既定Fableからの切り替えを確認した結果ではありません。

利用者が選択した方針に従い、モデル別credits要求も条件付きでOpus一度の対象にしました。購入・追加課金への同意・設定変更は行いません。匿名化fixtureは最初の実行の公開エラーを保持し、session IDだけを置き換えています。支出上限・残高・組織方針・同意・不明な追加パラメーター、別のモデル・提供元・状態コード、最終session_idの欠落・空白、別セッションと不一致の別名を拒否する回帰を追加しました。使用上限とは別の`fallback_reason`を残し、`quota_eligible`をtrueにはしません。明示Opusは切り替え方針を通らず、callerのツール実行後は再起動しないことも合成入力で確認します。

この方針を反映した固定ソースでのnative二方向の実行は、以下の過去の観測と分けて記録します。

## モデル別credits要求の診断と実行結果（2026-10-29）

モデル別credits要求の判定では、APIエラーと別に出力される`rate_limit_event`を診断として保持します。未知の値、追加使用中、支出上限、同意要求、異なるセッション、不正な形式がある場合は、このエラーによる切り替えを行いません。診断イベントが不正でも、正常な最終応答は破棄しません。利用者が許可したエラーに伴い、追加使用が無効と示された観測済みの診断は保持して受け付けます。

| 方向 | 確認した結果 |
|---|---|
| CodexからClaude | 既定のFableはモデル別credits要求で終了し、Opusに一度切り替えて応答を回収した。元の実行後に診断の判定を追加したため、実行時の候補と最終候補は異なる。元の公開イベントを最終候補で再生し、切り替え理由、選択モデル、応答が一致することを確認した |
| ClaudeからCodex | 最終候補を使った新規セッションでFableからOpusに一度切り替え、Codexを直接呼び出して応答を回収した。callerとpeerは時間切れなく終了し、それぞれの子プロセスを回収した |

両方向は合成の同じ質問で確認しました。購入、追加課金への同意、アカウント設定の変更は行っていません。観測した追加使用の状態は、全体の費用を示すものではありません。合成回帰126件と静的検証が成功しました。

## 診断と最終応答の追加回帰（2026-10-29）

使用上限のエラーについて、APIエラーのパラメーターと別の診断イベントも確認します。合成入力では、支出上限・残高不足・同意要求・未知の項目が含まれる場合に切り替えを停止することを確認しました。これらの項目が実際のSDKで出力されるとは判定していません。許可された使用上限とモデル別credits要求は引き続き切り替えます。

終端イベントに`result`が無い場合、途中のassistantテキストを最終応答にしません。エラーの終端では、`result`が無くてもエラー情報と切り替え判定を保持します。stdoutの点検返答をstderrで復元するときも、終端の`result`が無ければ復元しません。

## 既定モデルと点検の返答の復元の変更（2026-12-09）

Claude側で`--model`を省いた場合は、Fableを要求せずCLIの既定モデルを使うように変更しました。点検の返答の検出と復元は、環境変数`CROSS_CHECK_HOOK_REPLY`を設定した場合だけ行います。仕様は[scripts.md](../../skills/cross-check/references/scripts.md)にあります。実際のモデルは呼び出さず、試験用CLIと合成入力で次を確認しました。

| 対象 | 確認した動作 |
|---|---|
| Claude側のモデル省略 | CLIへ`--model`を渡さず、試行ファイルも作らない。`model_requested`・`model_primary`・`model_attempted`・`model_mismatch`はnullで、`modelUsage`のモデルを`model_observed`に記録する。`modelUsage`が空なら終了コード4になる |
| Fableの明示 | `--model claude-fable-5-2`を明示した実行では、従来どおり使用上限でOpusへ一度切り替える |
| 点検の返答（未設定） | `CROSS_CHECK_HOOK_REPLY`が未設定なら、Codex側・Claude側とも「点検しました。」だけの応答を通常の応答として採用し、終了コード0になる |
| 点検の返答（設定あり） | 環境変数に定型句を設定すると、復元できない点検の返答は終了コード6になる。既存の復元試験は定型句を明示して実行する |
| 点検の定型句の誤り | `CROSS_CHECK_HOOK_REPLY`に`(`または`a\|`を設定すると、`ask.sh`はCLIを起動せず終了コード2になり、metaの状態は`usage_error`になる |
| モデル省略時の拒否 | `--model`を省いてCLIが失敗し、stderrに`unrecognized_model`がある場合は、`model_mismatch`がtrue、終了コードが5になる |
| 試験の環境 | 開発者の`CROSS_CHECK_HOOK_REPLY`とホームのセッション記録に依存しない。`CROSS_CHECK_HOOK_REPLY='.*'`を設定した状態でも同じ件数が成功する |

この版では、cross-checkの試験だけを対象とする`python3 -m unittest discover -s tests -p 'test_cross_check*.py'`の104件が成功しました。この件数は、環境の節に記録したリポジトリ全体の回帰の件数とは対象が異なります。この節以外の節は、変更前の版の記録です。

## 既定effortの実行確認（2026-11-25）

既定effortを`medium`に変更した版で、`--effort`を省略して[`ask.sh`](../../skills/cross-check/scripts/ask.sh)を両側で一度ずつ実行しました。プロンプトは「了解」とだけ返すよう依頼する合成質問です。どちらのCLIもアカウントの使用上限で応答を返さず、終了コードは1でした。モデルの応答とeffortの実測値は得ていません。

| CLI | 観測 |
|---|---|
| Codex CLI 0.167.2 | 起動時の表示が`reasoning effort: medium`。その後、使用上限のエラーで終了した |
| Claude Code 2.1.319 | 実行ファイルに渡った引数に`--effort medium`と`--permission-mode default`が含まれた。起動イベントの`permissionMode`は`default`で、その後429で終了した。`claude --help`の`--permission-mode`の選択肢に`default`は表示されない |

## 実際のCLIによる合成試験（2026-10-26の記録）

この節は2026-10-26に実行した版の観測です。2026-10-27のプロセス管理の変更後には、モデルを追加で呼び出していません。Codex CLIの`--version`と`exec --help`を実行し、`-C`の受け付けを確認しました。作業フォルダへの適用とプロセスの終了は、試験用CLIで検証しました。

ツールの呼び出し、ファイルの読み書き、外部資料へのアクセス、公開を禁止した合成プロンプトを使いました。進捗として`SYNTHETIC_PROGRESS`、最終応答として`SYNTHETIC_FINAL_OK`を返すよう依頼しました。

呼び出しには[`ask.sh`](../../skills/cross-check/scripts/ask.sh)を使い、共通で`--timeout 120 --effort high`を指定しました。`--prompt-file`・`--out-dir`・`--cwd`には合成試験用の一時フォルダ内のパスを指定しました。Codexには`--model gpt-6.1-sol`も指定し、Claudeではモデル指定を省略しました。

| 選択されたCLI | 結果 |
|---|---|
| Codex CLI 0.164.0-alpha.11.1 | 10秒、終了コード0、`ok`。stdoutは`SYNTHETIC_FINAL_OK`だけで、進捗はstderrに出力された。rolloutには`phase=commentary`と`phase=final_answer`が記録された。モデル`gpt-6.1-sol`とeffortの`high`をrolloutで確認した |
| PATHが最初に選んだClaude Code 1.0.44 | 2秒、終了コード1、`error`。stderrは`error: unknown option '--effort'`。モデルの応答は得られず、モデル・effort・セッションは未確認だった |
| 既にインストールされていたClaude Code 2.1.207 | 起動プロセスのPATHだけを変更して実行した。8秒、終了コード0、`ok`。JSONの`result`と`.out`は、進捗と最終応答を空行でつないだ内容だった |

Claude Code 2.1.207の`modelUsage`は、`claude-haiku-4-5-20251001`と`claude-opus-4-8[1m]`でした。応答を生成したassistantの記録は`claude-opus-4-8`でした。effortは`high`を指定しましたが、セッション記録に値が無く、metaの実測値は`null`です。

Claudeの最初の失敗は、PATHから古いCLIが選ばれたことが原因でした。`command -v claude`・`claude --version`・`claude --help`で、実際に選択される版と必要なオプションを確認してください。対応するCLIが既にある場合は、その実行ファイルのあるディレクトリを、試験プロセスのPATHの先頭に指定できます。この試験ではCLIの更新・インストールと、永続的なPATHや設定の変更は行っていません。

## 検証していない範囲

- 2つのモデルによる独立判断から、不一致を交換して報告するまでの手順全体。
- 実際の書き込み後の点検フックへの再入と、その場での応答復元。復元の回帰試験は合成rolloutで行いました。
- Claudeの実際のeffort値。値の無い記録から、指定どおりに実行されたとは判断していません。
- ClaudeのmodelUsageに複数のモデルがある場合の、応答を生成したモデル単独の識別。指定IDが一覧にあることだけを比較します。
- 自ら`setsid`や`setpgid`を実行して、専用プロセスグループから離脱した子の終了。終了処理の対象は、CLI用に作成した同じグループです。
- helper自身がSIGKILLを受けた場合の終了転送と、呼び出し元のBashも終了した場合のmetaの生成保証。


## 公開イベントと初期判断の再閲覧を確認する回帰試験

リポジトリのルートで次を実行します。実際のモデルや利用者の設定は使いません。

```bash
python3.12 -m unittest discover -s tests -p 'test_cross_check_capture.py' -v
```

[QA用収集器](../../tests/cross_check_capture.py)は、通常のCLIを呼ぶローカルQAから利用します。通常のcaptureは認証・モデル・許可ルールを変更せず、渡されたCLIを専用グループで実行します。capture_policyは明示されたFable callerに共通run_cliの方針を適用し、ツール実行前の使用上限だけでOpusを一度要求します。公開ブロックだけをevents.jsonlへ残し、stderr.logとcapture.jsonにCLIの終了と収集エラーを分けて記録します。公開eventsには内部の思考ブロックを含めません。capture_policyは各attemptのCLI原本から公開eventsを抽出し、実CLIのcaller_returncodeと方針のpolicy_exit_codeを分けます。原本にはCLIが出した全ストリームを保持するため、公開eventsだけを報告に使います。

文字列・null・配列のmessageやpermission_deniedも収集します。形式や保存のエラーは理由を残して出力を読み続け、正常な読み取りBashを命令文字列の一致だけで停止しません。時間切れ・取消・収集処理の例外では、所有するグループを終了してCLIを回収します。

readback_evidenceは、保存原文と実際に返った本文の全行を照合します。表示用の行番号を除去する場合だけnumberedを明示し、本文の数字・字下げ・空行は保ちます。先頭5行や結論を欠いた返却、途中の省略は完了になりません。元の総行数と公開結果の参照も残します。

peer_evidenceは全Bash命令とmeta/outの一覧を返します。生成前の失敗や同じファイルへの上書きがあるため、生成物の個数だけで実際の呼び出し数を確定しません。命令と生成物の両方を照合できなければ未確認とします。
