# 付属ツール（docreview.py）

通常は AI がスキルの手順に沿って実行するため、自分で実行する必要はありません。結果を手で確認したいときや、CI に組み込むときに使います。

以下の例はスキルを入れたプロジェクトのルートで実行します。最初に次のシェル関数を定義してください。

```sh
dr() { python3 skills/technical-document-review/scripts/docreview.py "$@"; }
```

以下の `dr` はこの関数を指します。

## 機械的な検査

AI を使わずに、表記揺れ、見出しレベルの飛び、リンク切れ、表の列数の不一致などを検査できます。

```sh
dr inventory --root . --out .docreview/run --include 'docs/**/*.md'   # 対象ファイルを段落単位に分ける
dr lint      --run .docreview/run                                    # 検査する
```

`--include` を省き、`docreview.toml` もない場合はプロジェクト内のすべての Markdown が対象になります（SKILL.md のあるディレクトリ、つまりインストールしたスキルなどは除きます）。

検査で見つかるのは「確認したほうがよい候補」です。候補がすべて誤りとは限りません。また、検査で何も見つからなくても、文書に問題がないとは限りません。

## レビューの流れ

AI が実行する流れは次のとおりです。

| サブコマンド | すること |
|---|---|
| `inventory` | 対象ファイルを段落・見出し・表・図などの単位に分け、一覧を作る |
| `lint` | 機械的な検査をする |
| `batches` | AI が読みやすい大きさ（章や節）に分ける |
| （AI が読む） | 分けた単位ごとにすべてのブロックを読み、指摘・技術的主張・根拠を記録する |
| `audit` | 記録に漏れや矛盾がないか確認する |
| `gate` | 直すべき指摘や読み残しが残っていないかを判定する（`pass`、`fail` など） |
| `report` | `report.md` を作る |

```sh
dr inventory --root . --out .docreview/run
dr lint      --run .docreview/run
dr batches   --run .docreview/run
#   ここで AI が .docreview/run/batches/B-*.md を読み、記録を書く
dr audit     --run .docreview/run
dr gate      --run .docreview/run
dr report    --run .docreview/run
```

## そのほかのサブコマンド

| サブコマンド | 用途 |
|---|---|
| `resume --run RUN` | 読み残しや、原稿の変更で古くなった記録を一覧にする |
| `batches --run RUN --pending-only` | 読み残しの部分だけを分け直す |
| `inventory --scope changed --base main` | `main` からの差分とその前後だけを対象にする |
| `diff --before RUN1 --after RUN2` | 2 つの時点の文書を段落単位で比べる |
| `verify-revision --before RUN1 --after RUN2` | 修正で条件・数値・否定・「しなければならない」などが変わっていないか確認する |
| `carry --from RUN1 --to RUN2` | 変わっていない段落のレビュー記録を新しい時点に引き継ぐ |
| `lint --run RUN --only violation` / `--quiet` | 画面に違反だけを出す / 最後の集計だけを出す（`lint.jsonl` にはすべて残る）。CI で `--strict` と組み合わせる |
| `glossary check` | 用語集の書き方を確認する（知らない項目も警告する） |
| `glossary export --format md\|prh [--out FILE]` | 用語集から `GLOSSARY.md` や `prh.yml` の内容を作る（`--out` を省略すると画面に表示）。組み込みの用語の例は `--with-builtin` を付けたときだけ含める |
| `rules list` / `rules test` | 検査規則の一覧と、規則の自己テスト |
| `validate` | 記録ファイルの形式を確認する |
| `init` | `docreview.toml` の例を作る（既にあれば上書きしない） |

各サブコマンドの引数は `--help` で確認できます。

## 終了コード

| コード | 意味 |
|---|---|
| 0 | 成功（`gate` では `pass` または `pass_with_exceptions`） |
| 1 | `gate` が `fail`、`audit` が記録の誤りを見つけた、`lint --strict` で違反が見つかった、`glossary check` で誤りが見つかった、または `rules test` が失敗した |
| 2 | 引数・設定・記録の形式の誤り |
| 3 | 判定できない（読み残しがある、途中で原稿が変わった） |

## CI での利用

GitHub Actions の例は [adapters/github-actions/docreview.yml](../adapters/github-actions/docreview.yml) にあります。
