# cross-checkの再現可能な検証

実モデルを呼び出さず、試験用CLIと合成入力で実行・回収・終了処理を確認します。モデルの判断品質と独立判断の手順全体は別の評価です。

```bash
python3 -m unittest discover -s tests -p 'test_cross_check*.py' -v
python3 -m unittest discover -s tests -p 'test_portable_contracts.py' -v
```

| 対象 | 確認する契約 |
|---|---|
| 引数と実行 | 明示したモデルまたはCLI既定値だけを使用。失敗でも自動切り替え・再試行しない |
| 明示記録 | 未指定時はホームを探索しない。同じセッションIDの許可済み個別記録だけを使い、読取時のSHAと同じ内容から回収 |
| 入力エラー | 欠落・不一致・不正な型では元の応答を保ち、終了コード2とメタデータを残す |
| 観測 | モデル未観測は4。effortの依頼値を観測値にしない |
| 復元 | 設定した点検応答だけを対象に、同じ呼出の最終回答を復元。復元不可は6 |
| 終了 | CLI失敗、時間切れ、取消、子孫の停止失敗を区別し、復元失敗で元の失敗を隠さない |

QA用収集器`tests/cross_check_capture.py`も単一呼出だけを回収します。公開イベントとCLIの終了状態を分け、思考ブロックを回答へ混ぜません。保存先の原ストリームと、報告に使える公開イベントを区別します。

[旧版の検証記録](archive/cross-check-before-portability.md)は当時のソースに対する結果です。現在の通過件数や実モデルの対応状況を証明しません。現行仕様は[実装契約](../../skills/cross-check/references/scripts.md)にあります。
