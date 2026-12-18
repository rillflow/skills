# cross-check

答えが決まっていない問いを、ClaudeとCodexに独立に判断させるスキルです。食い違った主張だけを根拠と一緒に交換します。結果は主張台帳として残ります。どの主張が新しい根拠で変わり、どの不一致が判断として残ったかを確認できます。本文と参照資料は日本語です。

| 場面 | 動作 |
|---|---|
| 答えが決まっていない設計・方針・評価・選択で、その判断が構造や費用、後続作業を左右する | 2つのモデルが独立に結論を出し、不一致だけを最大3ラウンド交換して、推奨1つを返します。 |
| 別のAIの結論を持ち込んで「どう思うか」と聞く | 持ち込まれた側の検討を再利用し、もう一方だけが独立判断をしてから比べます。 |
| 調査・照会、決まった修正、通常のコードレビュー、表現の推敲 | 使いません。 |

## 前提

- Claude Code（`claude`）とCodex CLI（`codex`）の両方が使え、ログイン済みであること。
- PATHから選ばれる`claude`が、`--effort`・`--permission-mode`・`--output-format stream-json`・`--verbose`・`--disallowedTools`をサポートしていること。`command -v claude`・`claude --version`・`claude --help`で確認できます。ただし、helperが渡す`--permission-mode default`は、`claude --help`の選択肢に表示されない版があります。Claude Code 2.1.319でも選択肢には表示されません。この版で`-p`と組み合わせて実行すると、起動イベントの`permissionMode`は`default`になりました。未対応のオプションでCLIが失敗した場合は、`.err`とmetaの`error`に残ります。
- macOSまたはLinuxの`bash`とPython 3があること。
- ideationがあれば、各モデルが結論の前に問題の枠と候補を作るときに使います。なくても動きます。

## インストールと使い方

```bash
npx skills add rillflow/skills --skill cross-check
```

手動で配置する場合は、`references/`と`scripts/`を含む`skills/cross-check/`全体を、使用するエージェントのスキルフォルダにコピーするかリンクします。

- 「この2案のどちらで進めるべきか、両方のAIで確かめてください。」
- 「Codexはこの設計に反対しています。どう思いますか。」

呼び出し回数と所要時間の上限は、最初に問いを固定するときに決めます。合意しなかった不一致は、そのまま報告されます。利用者の価値判断が必要な点は、問いとして返します。

使用上限のリセット待ちでも、新たな検討に必要な呼出しは予定時刻より前に試せます。同じ呼出しの失敗を繰り返さず、同じ保留理由を毎回報告しません。明示的な休止と認証失敗の再開条件は[利用できないとき](SKILL.md#利用できないとき)にあります。

記録は自動探索しません。必要な場合だけ`--codex-record <FILE>`で許可された同じ呼出の個別記録を指定します。未観測のモデル・effortは未確認のまま残します。共通更新ではローカル入口・参照・オプションを上書きしません。補足の`docs/local-adaptation.md`はソースリポジトリ内の資料で、実行に必須ではありません。

## 構成

- [SKILL.md](SKILL.md): 使う場面、役割、手順、上限と停止、報告の形式
- [references/claude-code.md](references/claude-code.md): Claude Codeから呼ぶときの役割
- [references/codex.md](references/codex.md): Codexから呼ぶときの役割
- [references/ledger-template.md](references/ledger-template.md): 主張台帳の形式
- [references/scripts.md](references/scripts.md): `scripts/`の各ファイルの役割、モデルの選択、終了処理、metaのフィールド、終了コード
- [検証ガイド](../../docs/qa/cross-check.md): 合成回帰試験、CLIの実行結果、未検証の範囲
- `scripts/`: 相手のCLIを呼び、応答とmetaを残す補助スクリプト。各ファイルの役割は[references/scripts.md](references/scripts.md)にあります。

## 設定

| 項目 | 既定 | 変更する場合 |
|---|---|---|
| 相手のモデル | 両側ともCLIの既定モデル | `--model`で指定します。自動で別モデルへ切り替えません |
| 点検の返答の復元 | 無効。応答をそのまま採用します | 書き込み後の点検を求めるフックにより、最後の応答が短い点検の返答になる環境では、環境変数`CROSS_CHECK_HOOK_REPLY`に定型句の正規表現を設定します。設定例は表の下にあります。復元の条件は[references/scripts.md](references/scripts.md)を参照してください |

```bash
export CROSS_CHECK_HOOK_REPLY='点検しました|修正が必要な箇所はありません|점검했습니다|고칠 것이 없습니다'
```

モデルの判断が正しいことは保証しません。台帳は、何が根拠で変わり何が判断で残ったかを追えるようにするための記録です。
