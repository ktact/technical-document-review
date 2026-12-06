# 併用スキルと textlint

本スキルは技術文書の品質保証（正確性・根拠・用語・構成・台帳・判定）を受け持ち、日本語の推敲と表記の機械検査は既存の仕組みに任せる。

日本語の文章そのものの規範は、次の 2 つのスキルに頼る。どちらも本スキルの配布リポジトリに git submodule として含まれ、インストーラーが同じプロジェクトに並べて導入する（`--no-companions` で外せる）。

| スキル | 作者・ライセンス | 本スキルでの使い方 |
|---|---|---|
| japanese-tech-writing | hikimay、MIT | 段階 3 の精読で、文章の規範として `reference/rules.md`、`reference/checklist.md`、`reference/ng-vocab.md` を読む |
| yomiyasu | nanaism、MIT（一部 Unicode License） | `docreview lint` が `scripts/yomiyasu_lint.py` を自動で実行し、結果を TXT-006 の候補として取り込む。精読で迷ったときは `references/review-points.md`、`references/calques.md` を読む |

併用スキルが見つからない場合は、本スキルだけで続ける。そのときは報告に「併用スキルなし」と書く。

## textlint

表記・文法の機械検査は textlint に任せる。本スキルは textlint を導入も設定もしない。対象プロジェクトに `node_modules/.bin/textlint` と `.textlintrc`（`.json`、`.yml` なども可）がある場合に限り、`docreview lint` がそれを実行し、結果を TXT-007 の候補として取り込む。どの規則を使うかは、プロジェクトの `.textlintrc` が決める。

用語集から prh 辞書を作って textlint で使う場合は、`glossary export --format prh --out prh.yml` で生成し、`.textlintrc` から参照する。

## 優先順位

規則が衝突したときは、`references/terminology.md` の優先順位に従う。併用スキルの規則は、文章の自然さに関する規則として扱い、次のものより後に置く。

1. 技術的正確性（TECH）と根拠（EVID）
2. 用語集、プロジェクトの規約、定着した専門用語、識別子（TERM）
3. 原文の引用、コード、コマンド、エラーメッセージの保護
4. 併用スキルの文章規範（japanese-tech-writing の観点 1〜8、yomiyasu の候補）
5. 好み

具体的には次のように扱う。

- yomiyasu の「AI頻出語彙」などの語の候補を退けてよいのは、その語がプロジェクトの用語集に根拠付きで登録されている場合だけである。用語集にある語と `companions.yomiyasu_allow` の語は、lint の時点で取り込まない。
- 用語集にない語について「分野で定着している」「このスキルの用語だ」と AI が判断しただけでは、候補を退けない。読者に意味が伝わる普通の言葉に直す。どうしても残す必要があると考えるなら、指摘として `requires_author_decision: true` を付け、用語集への登録（根拠付き）を著者に提案する。
- japanese-tech-writing の「和欧文間に半角スペースを入れる」「一文一改行」は、プロジェクトがその規約を採用している場合だけ適用する。規約がない文書で一律に指摘しない（TXT-003）。識別子の中に空白を入れない。
- japanese-tech-writing の「『必ず』など絶対化を避ける」は、TECH-001 と同じ方向の規則として扱う。保証の主体と条件が確認できている「必ず」まで消さない。
- どちらのスキルも「意味を変えない」ことを最優先にしている。本スキルでもこの点は同じで、修正後は `verify-revision` で条件・数値・否定・規範表現が変わっていないか確認する。

## 記録のしかた

- 併用スキルの規範に基づく指摘も、本スキルの台帳に書く。`rule_id` は内容に合う本スキルの規則（TXT-00x、SENT-00x、PARA-00x など）にし、`reason` に根拠の規範を書く（例: 「japanese-tech-writing 観点 5: 無生物主語で行為者がぼやけている」）。
- yomiyasu の候補を採るときは、その lint ID を `lint_ids` に入れる。候補は誤りの確定ではない。候補のないブロックも読む。
- 併用スキル単独の作業手順（yomiyasu が最終稿を別ファイルに保存する手順、japanese-tech-writing の採点モードなど）は、本スキルのレビューの中では実行しない。利用者がそのスキルを名指しで頼んだ場合は、そのスキルの手順に従う。

## 設定

```toml
[companions]
yomiyasu = "auto"          # auto: 見つかれば使う / on: 必須（見つからなければ lint をエラーにする） / off: 使わない
yomiyasu_doc_type = ""     # yomiyasu の --doc-type。空ならプロファイルから決める（readme → manual など）
yomiyasu_allow = []        # yomiyasu・textlint の候補として取り込まない語（用語集の語は指定しなくても除外）
textlint = "auto"          # auto: プロジェクトに textlint と設定があれば使う / on: 必須 / off: 使わない
```

TXT-006 の候補を個別に止めるには、`lint.disable` に `TXT-006/yomiyasu:<規則名>`（例: `TXT-006/yomiyasu:pause_comma`）を書く。すべて止めるには `TXT-006` を書く。textlint は `TXT-007/textlint:<ruleId>` と `TXT-007` で同様に止められる。
