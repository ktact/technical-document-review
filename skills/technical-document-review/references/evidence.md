# 根拠（EVID）と根拠台帳

## EVID-001 主張に合った根拠

| 主張の種類 | 適切な根拠 |
|---|---|
| 仕様の規範 | 標準仕様書（版・節） |
| 製品の振る舞い | 公式マニュアル、データシート（版・ページ） |
| 実装の振る舞い | ソースコード（リポジトリ、コミット、ファイル、行） |
| 性能・観測 | 実験ログ、測定条件、再現手順 |
| 設計の動機 | 設計議論、ADR、メーリングリスト、コミットメッセージ |
| 用語の定着 | 公式日本語訳、分野の代表的な技術書、複数の独立した用例 |

すべての一般的な説明に外部引用を要求しない。読者が分野の常識として検証できる説明は根拠不要としてよい（その判断は notes に書く）。

## EVID-002 位置と版を固定する

URL だけでなく、文書名、版、節、ページ、コミット ID、ファイルと行番号、確認日を必要に応じて記録する。**実際に読んだ箇所が主張を支持するか**を確認する。

## EVID-003 証拠の不在を隠さない

外部資料にアクセスできない、実機で検証していない、コードが手に入らない場合は `unverified`。
検索結果の断片やスニペットだけで仕様全体を確認済みにしない。ネットワーク利用は `evidence.allow_network` とユーザーの許可に従う。

## EVID-004 再検証できる説明

根拠の引用・要約だけでなく、そこから結論を導いた論理を `relevant_excerpt_or_summary` と `verification_method` に書く。反証資料や適用範囲の違いがあれば併記する。
引用は短くし、それ以外は自分の言葉で要約する。資料の利用条件（ライセンス、転載可否）を尊重し、必要なら `license_note` に書く。

## 根拠台帳（evidence/*.jsonl）

```json
{"id":"E-B003-01","kind":"source_code","title":"sample driver","version":"commit 1a2b3c4",
 "locator":"code/notify.c:1","url_or_path":"examples/mdbook/code/notify.c","accessed_at":"2026-12-06",
 "relevant_excerpt_or_summary":"notify() は virtqueue_kick(vq) を呼ぶだけで、kick はドライバからデバイスへの通知である。",
 "relation_to_claim":"supports","verification_method":"ソースを読んで呼出関係を確認"}
```

- `relation_to_claim`: supports / contradicts / partially_supports / context。verified の主張には supports か partially_supports の根拠が必要（audit が検査する）。
- 確認していない資料に verified を付けない。実在するが主張を支持しない出典は、EVID の指摘として報告する。
- 同じ根拠を複数の主張で使ってよい。ID は run 内で一意にする。
