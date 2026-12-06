# 修正と修正後の検証（REV）

原稿を変更するのは、ユーザーが変更を許可した場合だけ。許可された指摘以外を「ついでに」直さない。

## 手順

1. 修正前の run（A）をそのまま残す。
2. 原稿を修正する。文章校正と、根拠に基づく技術的な訂正は分けて扱う。
3. 新しい inventory（B）を作る: `inventory --out .docreview/run-B`
4. 有効なレビューを引き継ぐ: `carry --from A --to B`（本文・文脈・規範の版が一致するブロックだけ引き継がれる）
5. 意味の変化の候補を列挙する: `verify-revision --before A --after B` → B/revision.json
6. 候補ごとに判定を `B/revision_checks/*.jsonl` に書く。
7. 変更されたブロックと影響範囲（周辺段落、同じ用語の使用箇所、図、参照先）を再レビューする: `batches --run B --pending-only`
8. `lint` → `audit` → `gate` → `report`。

## 比較する項目

主張、主体、対象、前提、例外、条件、規範性、数値・単位、識別子、参照、不確実性、著者の意図。
機械は候補だけを出す（識別子、数値・単位、リンク、条件表現、規範表現、否定、不確実性、量・範囲、コード・図、削除・追加されたブロック、所属見出しの変化）。意味が変わったかどうかは文脈で判定する。

## 判定（revision_checks/*.jsonl）

```json
{"candidate_id":"R-…","decision":"meaning_preserved","reviewer":"claude-code:session-b","notes":"「場合」を「とき」に言い換えただけで条件は同じ"}
```

| decision | 意味 | 要件 |
|---|---|---|
| `meaning_preserved` | 意味は保たれている | 理由を notes に書く |
| `not_a_change` | 機械の誤検出（実質的な変化なし） | 理由 |
| `intentional_correction` | 誤った説明を根拠付きで訂正した | `evidence_ids` と `approved_by`（著者などの承認者）が必須 |
| `meaning_changed` | 承認されていない意味の変化 | 判定は fail。元に戻すか、訂正として承認を得る |

反例:

- 「対象環境では A の場合に B が可能である」→「B ができる」: 簡潔だが条件（対象環境、A の場合）が落ちている → meaning_changed。
- 「MAY」→「必ず」: 規範性の変更 → meaning_changed。
- 誤った説明を根拠付きで直した場合は、意味の保持を求めず、訂正の根拠と承認を求める。

## 影響範囲

用語集・定義・見出し・図の変更は、それを参照する本文の意味を変えることがある。revision.json の `shared_changes` に glossary / policy が出たら、関係するブロックを再確認する。
コード・図・式の変更（category=code）は、テストやレンダリング確認の要否を notes に記録する。

## 独立性

自分で修正した文章を同じセッションで評価する場合は独立性がないと明記する。可能なら新しいセッションか別のエージェントに、修正前の指摘や合格ラベルを渡さずにレビューさせ、そのあと差分を突き合わせる。
