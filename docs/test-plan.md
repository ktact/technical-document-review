# テスト計画

| 層 | 対象 | 実装 | 実行方法 |
|---|---|---|---|
| 規則の自己テスト | rules.toml の正規表現検査に埋め込んだ正例と反例（各検査に 1 件以上） | `rules test` / test_rules.py | `python3 skills/technical-document-review/scripts/docreview.py rules test` |
| 単体 | パーサ（ネスト、表、コード、URL、脚注、HTML、Mermaid、include、UTF-8、CRLF、BOM、空文書、同一段落、長文、壊れた構文） | tests/unit/test_parser.py | `python3 -m unittest discover -s tests -t .` |
| 単体 | 保護領域での誤検出、用語集の例外、同じ語の別概念、ファイル横断の揺れ、リンク・見出し・表の検査 | tests/unit/test_rules.py | 同上 |
| 単体 | 設定の優先順位、免除できない項目、未知のキー、schema | tests/unit/test_config_schema.py | 同上 |
| 結合 | 台帳の欠落、重複、存在しない根拠、原文の改ざん、stale（本文・文脈・規範の変化）、空レビュー、理由のない N/A、P1 の未解決、例外承認、範囲 changed、入力の変化、lint 未実行、revision での条件消失 | tests/integration/test_pipeline.py | 同上 |
| 結合 | インストーラー I-01〜I-20、配置の同期、frontmatter の可搬性 | tests/integration/test_installer.py | 同上 |
| 評価（機械） | E01〜E16 に対する lint のみのベースライン | tests/evals/run_eval.py machine | CI でも実行 |
| 評価（AI） | E01〜E16 に対する、スキルありの AI レビュー（スキルなしとも比較する） | tests/evals/run_eval.py score --runs DIR | 手動。手順は tests/evals/README.md |
| 実クライアント | 発見、明示起動、reference の読み込み、scripts の実行、copy 配布での単独動作、指示ファイルによる選択 | docs/verification.md | 手動 |

## 受入シナリオと対応するテスト

| 受入条件 | テスト |
|---|---|
| 正常な文書と欠陥を混入した文書を含むサンプル mdBook で、指摘と根拠が出力される | test_example_mdbook_end_to_end（機械部分）、実クライアントでの実行（docs/verification.md） |
| 台帳を 1 件欠落させると判定が pass にならず、再開後に当該ブロックが処理される | test_missing_one_review_is_incomplete_and_resumable |
| 原稿を変更すると古いレビューが無効になる | test_input_change_and_new_file_make_gate_undecidable、test_stale_by_content_context_and_policy、test_dropped_condition…（carry） |
| 校正で落とした条件が差分検証で指摘される | test_dropped_condition_and_normative_change_detected |
| 正本の変更後、同期されていない配置物が CI で検出される | test_unsynced_copy_detected、.github/workflows/skill-sync.yml |
