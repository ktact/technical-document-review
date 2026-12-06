# technical-document-review

## 概要

technical-document-review は、日本語の技術文書（Markdown）の品質を確認するためのスキルです。Claude Code や GitHub Copilot に読み込ませて使います。

設計書、仕様書、技術書（mdBook）、README、手順書などを対象に、AI が文書の全体（段落、見出し、表、図）を読み、技術的な誤り、根拠のない断定、用語の揺れ、構成の破綻を指摘します。指摘はすべて記録に残り、最後に「直すべき指摘が残っていないか」「読み残しがないか」を判定します。

日本語の言い回しの推敲は [yomiyasu](https://github.com/nanaism/yomiyasu) と [japanese-tech-writing](https://github.com/hikimay/japanese-tech-writing) に、表記の機械検査は textlint に任せます。yomiyasu と textlint の検査結果はこのスキルが取り込み、japanese-tech-writing の規範は AI が精読のときに参照し、指摘を 1 つのレビュー結果にまとめます。

## 背景と課題

AI に技術文書のレビューを頼むと、次のような問題が起きることがあります。

1. 文章は自然に直っても、技術的な誤りが残る  
   「割り込みを禁止しているため、競合は発生しない」のように、成り立つ条件が書かれていない断定は、言い回しを整えても誤りのままです。
2. 長い文書の後半を読まずに終わる  
   AI が先頭の数章だけを読んで「レビューしました」と答えても、利用者には分かりません。
3. 直したときに意味が変わる  
   読みやすくするための書き換えで、「〜の場合に限り」のような条件や、「してもよい」と「しなければならない」の区別が消えることがあります。
4. 用語が章ごとに揺れる  
   AI が章ごとに別々に直すと、同じ概念を「ディスクリプタ」「記述子」と書き分けたり、逆に別の概念を同じ語にまとめたりします。

## 仕組み

このスキルは技術文書の品質を確認する手順と記録の仕組みを受け持ちます。

- 文書を段落・見出し・表・図の単位に分け、AI がどの単位を読んだかを 1 つずつ記録します。読み残しがあれば完了にしません。
- 技術的な主張を取り出し、ソースコードや仕様書と照らし合わせたかどうかを記録します。照らし合わせられなかった主張は「未確認」として残します。
- 指摘には場所、原文、問題点、理由、修正案、重大度（P1〜P4）を付けます。
- 修正の前後を比べ、条件、数値、否定、「しなければならない」などの言い切りの強さが変わっていないかを確認します。
- 最後に、直すべき指摘や読み残しが残っていないかを判定します。

日本語の言い回しの検査には併用する 2 つのスキルの規範と検査ツールを使います。ただし、それらの規則よりも技術的な正確さとプロジェクトの用語集を優先します。

## 指摘の例

サンプルの技術書（[examples/mdbook](examples/mdbook/)、架空の PCI デバイスのドライバを解説する本）をレビューしたときの指摘の 1 つです。全文は [examples/mdbook/sample-review/report.md](examples/mdbook/sample-review/report.md) にあります。

> - 位置: `src/ch01-interrupts.md:7`
> - 原文: 「割り込みを禁止しているため、ハンドラとの競合は発生しない。」
> - 重大度: P1（技術的な誤り）
> - 問題: 誰がどの割り込みをどの範囲で禁止するのか、どの共有資源についての競合なのか、成立条件（単一 CPU など）が示されていない。
> - 理由: Linux の SMP 構成では、ローカル CPU の割り込み禁止（local_irq_disable 等）は他 CPU 上でのハンドラ実行を止めないため、共有データの排他には通常スピンロック（spin_lock_irqsave 等）を併用する。
> - 修正案: 対象のコードを確認し、成立条件を本文に書く。例: 「単一 CPU 構成で、このデバイスの割り込みハンドラとの競合に限る」など、確認できた条件だけを書く。

（読みやすさのため、記録から一部を省いて載せています）

## インストール

Python 3.11 以上が必要です。追加のパッケージは必要ありません。

```sh
# このリポジトリを取得する（併用スキルは submodule なので --recurse-submodules を付ける）
git clone --recurse-submodules https://github.com/ktact/technical-document-review.git
cd technical-document-review

# 何が書き込まれるかを確認する（まだ何も変更しない）
python3 tools/install_skill.py install --target /path/to/your-project --client claude --dry-run

# インストールする
python3 tools/install_skill.py install --target /path/to/your-project --client claude
```

`--client` には使う AI に合わせて `claude`（Claude Code）、`copilot`（GitHub Copilot）、`shared`（Claude Code と Copilot の両方。スキルは `.claude/skills/` だけに置きます）を指定します。Copilot が `.claude/skills/` を読むかどうかは Copilot の使い方によって異なるため、[docs/installation.md](docs/installation.md) の注を確認してください。ほかの指定も同じ文書にあります。

インストールすると、プロジェクトに次のものが入ります。

- このスキルと、併用する yomiyasu、japanese-tech-writing（`skills/` と `.claude/skills/` など）
- `CLAUDE.md` などの指示ファイルの末尾に、このスキルを使うよう AI に伝える短い指示
- 何を入れたかの記録（`.skill-installations/`）

すでにあるファイルの本文は書き換えません。併用スキルが要らないときは `--no-companions` を付けます。詳しくは [docs/installation.md](docs/installation.md) にあります。

プロジェクトの `.gitignore` には次の 2 行を追加してください。

```gitignore
.skill-installations/.work/
.docreview/
```

### アップデート

```sh
cd technical-document-review
git pull --recurse-submodules
python3 tools/install_skill.py update --target /path/to/your-project
```

### アンインストール

```sh
python3 tools/install_skill.py uninstall --target /path/to/your-project
```

インストーラーが入れたものだけを消し、`CLAUDE.md` などからは追記した管理ブロックを取り除きます（インストール後にブロックの外を編集していなければ、元の内容に戻ります）。設定ファイル、用語集、レビュー結果は消しません。`update` と `uninstall` はどちらも `--dry-run` を付けると変更内容を事前に確認できます。

## 使い方

プロジェクトで Claude Code（または Copilot）を起動し、次のように頼みます。

```text
technical-document-review を使って book/src をレビューしてください。原稿は変更しないでください。
```

ほかにも次のように頼めます。

| やりたいこと | 頼み方の例 |
|---|---|
| 指摘だけほしい | 「docs/design.md をレビューして。修正はしないで」 |
| 直してほしい | 「レビューして、P1 と P2 の指摘は直して。直したあと意味が変わっていないか確認して」 |
| 変更した部分だけ見てほしい | 「main からの差分だけレビューして」 |
| 中断したレビューを続けてほしい | 「前回のレビューの続きをして」 |

### 判定と重大度

レビューが終わると、AI が結果を要約して報告します。詳しい内容は `.docreview/` の下の `report.md` にあります。

最初に見るのは、報告の冒頭にある判定（`pass`、`fail` など）です。

| 判定 | 意味 |
|---|---|
| `pass` | 文書の全体を読み、直すべき指摘が残っていない |
| `pass_with_exceptions` | 承認済みの例外を除けば `pass` |
| `fail` | 直すべき指摘が残っている |
| `incomplete` | 読み残しがある、または重要な主張を根拠と照らし合わせていない |

指摘の重大度は 4 段階です。初期設定では、P1 か P2 が残っていると `fail` になります。

| 重大度 | 目安 |
|---|---|
| P1 | 技術的な誤り、事故や重大な誤解につながる記述 |
| P2 | 正しい理解を妨げる不備（条件の欠落、説明の順序、根拠の不足） |
| P3 | 文章・表記・構成の改善 |
| P4 | 好みの範囲の改善 |

`pass` は、このスキルの規範で定めた観点で、文書のすべての単位（段落、見出し、表、図など）を確認したという意味です。内容が正しいことの保証ではありません。

### 設定

プロジェクトのルートに `docreview.toml` を置くと、レビューの対象、文書の種類、文体を指定できます。置かない場合はプロジェクト内のすべての Markdown が対象になります（SKILL.md のあるディレクトリ、つまりインストールしたスキルなどは除きます）。通常は `include` で対象を指定してください。

```toml
schema_version = 1
profile = "book"                 # 文書の種類
include = ["src/**/*.md"]        # レビューの対象

[style]
voice = "desu-masu"              # desu-masu（です・ます）、dearu（である）、preserve（文書で多いほうに合わせる）
term_policy = "glossary.toml"    # 用語集（なくてもよい）
```

`profile` によって確認する項目が変わります。たとえば設計書（`design`）では異常時の扱いが、手順書（`runbook`）では元に戻す手順が書かれているかを確認します。

| profile | 文書 |
|---|---|
| `generic` | 汎用。文書の種類を指定しない場合（初期設定） |
| `book` / `tutorial` | 技術書、mdBook、入門記事 |
| `design` / `specification` / `api-reference` | 設計書、仕様書、API リファレンス |
| `research` | 調査報告書 |
| `runbook` / `test-spec` | 運用手順書、試験仕様書 |
| `readme` / `adr` | README、設計判断の記録 |

設定できる項目の一覧は [config.example.toml](skills/technical-document-review/assets/config.example.toml) にあります。

### 用語集

用語をそろえたいときは、用語集を TOML で書きます。

```toml
[[term]]
id = "descriptor"
source = "descriptor"
preferred = "ディスクリプタ"
variants = ["記述子", "デスクリプタ"]
context = "DMA リングの要素"
reason = "データシートの descriptor に対応させ、章をまたいで統一する"   # 採用理由（必須）
policy = "suggest"            # suggest: 変種を候補として示す、exact: 変種を違反として報告する（confirmed の用語で使う）
status = "provisional"        # 根拠を確認したら confirmed にし、evidence に出典を書く
protected = ["sampledev_desc"]  # コードの識別子など、置き換えない文字列
```

項目の詳しい説明は [references/terminology.md](skills/technical-document-review/references/terminology.md) にあります。

用語集の語は yomiyasu や textlint が書き換えの候補に挙げても取り込みません。用語集からは、人が読むための `GLOSSARY.md` と、textlint で使う `prh.yml` も作れます（[docs/cli.md](docs/cli.md)）。

### textlint との連携

プロジェクトに textlint（`node_modules/.bin/textlint`）と設定ファイル（`.textlintrc`）があれば、その結果もレビューに取り込みます。このスキルが textlint を入れたり設定したりすることはありません。

## 付属ツール

AI はレビューの途中で、スキルの付属ツール（`docreview.py`）を使います。人が直接実行することもでき、たとえば次のサブコマンドなら AI を使わずに機械的な検査だけを行えます。

```sh
python3 skills/technical-document-review/scripts/docreview.py inventory --root . --out .docreview/run --include 'docs/**/*.md'
python3 skills/technical-document-review/scripts/docreview.py lint --run .docreview/run
```

サブコマンドの一覧と終了コードは [docs/cli.md](docs/cli.md) にあります。

## 制限事項

- 対象は Markdown（CommonMark、GFM、mdBook）だけです。英語の文法の校正は行いません。
- 機械的な検査は決まった形を拾うだけです。候補が出なかった箇所も AI が読みます。
- AI が根拠と照らし合わせられるのは、手元にあるソースコードや資料だけです。外部の仕様書を読めなかった主張は「未確認」のまま報告します。
- 動作を確認したのは Linux 上の Claude Code だけです。GitHub Copilot と Windows では確認していません。
- textlint の取り込みはテスト用のスタブでしか確認していません。
- 確認した範囲は [docs/verification.md](docs/verification.md) にあります。

## リポジトリ構成

```text
.
├── LICENSE                             # MIT License
├── skills/technical-document-review/   # スキル本体（SKILL.md、規範、規則、付属ツール）
├── vendor/                             # 併用スキル（git submodule）
│   ├── yomiyasu/                       #   nanaism/yomiyasu（MIT License、一部 Unicode License V3）
│   └── japanese-tech-writing/          #   hikimay/japanese-tech-writing（MIT License）
├── templates/                          # インストール時に使う指示文と設定
├── tools/                              # インストーラーと配置の検査
├── adapters/                           # Claude Code と GitHub Actions 向けの設定例
├── examples/                           # サンプル（意図的に誤りを入れた技術書と設計書）
├── tests/                              # テストと評価用の文書
└── docs/                               # 詳しい説明
    ├── installation.md                 #   インストーラーの詳しい使い方
    ├── cli.md                          #   付属ツールの使い方
    ├── decisions.md                    #   設計の判断とその理由
    ├── verification.md                 #   動作を確認した範囲
    ├── research.md                     #   既存のスキルとツールの調査
    └── test-plan.md                    #   テストの構成
```

## 開発

テストは次のコマンドで実行します。

```sh
python3 -m unittest discover -s tests -t .
python3 tools/verify_deployment.py
```

`.claude/skills/` と `.github/skills/` の下は `skills/` と `vendor/` へのシンボリックリンクです。スキルを直すときは `skills/technical-document-review/` を編集してください。

## 謝辞

日本語の推敲には次の 2 つのスキルを利用しています。

- [yomiyasu](https://github.com/nanaism/yomiyasu)（nanaism 氏）
- [japanese-tech-writing](https://github.com/hikimay/japanese-tech-writing)（hikimay 氏）

どちらも MIT License で公開されています（yomiyasu に含まれる Unicode 由来のデータには Unicode License V3 も適用）。ライセンスの全文は `vendor/` の各ディレクトリにあります。
