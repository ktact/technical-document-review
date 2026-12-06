# インストーラー

`tools/install_skill.py` は、このリポジトリのスキルを別のプロジェクトにインストール、アップデート、アンインストールするためのツールです。併用スキル（yomiyasu、japanese-tech-writing）も同時に扱います。

## サブコマンド

```sh
python3 tools/install_skill.py install   --target PROJECT --client claude   # インストールする
python3 tools/install_skill.py status    --target PROJECT                   # インストールした版と構成を表示する
python3 tools/install_skill.py check     --target PROJECT                   # 手で変更されていないか確認する
python3 tools/install_skill.py update    --target PROJECT                   # 最新版にアップデートする
python3 tools/install_skill.py uninstall --target PROJECT                   # アンインストールする
python3 tools/install_skill.py recover   --target PROJECT                   # 中断した処理を元に戻す
```

`install`、`update`、`uninstall` は `--dry-run` を付けると、何を変更するかを表示するだけで、何も書き込みません。同じ `install` を 2 回実行しても、2 回目は何も変更しません。

## オプション

| オプション | 説明 |
|---|---|
| `--client claude` | Claude Code 用。`.claude/skills/` にスキルを置く |
| `--client copilot` | GitHub Copilot 用。`.github/skills/` にスキルを置く |
| `--client shared` | Claude Code と Copilot の両方で使う場合。`.claude/skills/` だけにスキルを置く（下の注を参照） |
| `--client both` | `.claude/skills/` と `.github/skills/` の両方にスキルを置く（下の注を参照） |
| `--mode copy`（既定） | `.claude/skills/` などに、`skills/` にあるスキル本体のコピーを置く |
| `--mode symlink` | `.claude/skills/` などに、スキル本体へのシンボリックリンクを置く（Windows では使えない場合がある） |
| `--instructions claude,copilot,agents` | AI への指示を追記するファイル（指示ファイル）を選ぶ（`CLAUDE.md`、`.github/copilot-instructions.md`、`AGENTS.md`）。省略すると `--client` に応じて決まる |
| `--instructions none` | 指示ファイルに追記しない |
| `--init-config` | `docreview.toml` がなければ、設定例をコピーして作る |
| `--no-companions` | 併用スキル（yomiyasu、japanese-tech-writing）をインストールしない |
| `--with-companions` | `update` で、`--no-companions` を付けて省いた併用スキルを追加する |
| `--force PATH` | 手で変更された管理対象のファイルを、上書きしてよいと明示する。インストーラーが入れていないファイルは、指定しても上書きしない。複数のファイルを指定するときは、`--force` を繰り返す |
| `--against-source` | `check` で、配布元（手元のこのリポジトリ）に新しい版や違う内容があれば、不一致として扱う |
| `--json` | 結果を JSON で出力する |

`shared` と `both` について: GitHub のドキュメントは、Copilot がリポジトリの `.github/skills`、`.claude/skills`、`.agents/skills` からスキルを読むと説明しています（[About agent skills](https://docs.github.com/en/copilot/concepts/agents/about-agent-skills)）。ただし、読む場所は Copilot の使い方（クラウドエージェント、CLI、IDE など）によって異なる場合があり、コードレビューについては `.github/skills` だけが挙げられています。同じスキルが 2 か所にある場合の扱いは書かれていません。このリポジトリでは Copilot での動作を確認していないため、使う環境の説明を確認してから選んでください。

`update` は、前回の `install` で選んだ `--client`、`--mode`、`--instructions`、併用スキルの有無を引き継ぎます。変えたいときだけ指定してください。`update` で `--client` だけを変えても、指示ファイルは前回の選択のまま変わりません。変えるときは `--instructions` も指定してください。

`update` が使うのは、手元に取得したこのリポジトリの内容です。最新版にするときは、先にこのリポジトリで `git pull --recurse-submodules` を実行してください。

## 追加・変更されるファイル

| パス | 内容 |
|---|---|
| `skills/technical-document-review/` | スキル本体 |
| `.claude/skills/technical-document-review/` | Claude Code が読むスキル（`--client claude` / `shared` / `both`） |
| `.github/skills/technical-document-review/` | Copilot が読むスキル（`--client copilot` / `both`） |
| `skills/yomiyasu/`、`skills/japanese-tech-writing/` と、`.claude/skills/` などの同名のディレクトリ | 併用スキル（`--no-companions` を付けなければ入る）。ライセンスファイルも一緒に入る |
| `.skill-installations/technical-document-review.json` | インストールしたものの記録。コミットしてください |
| `.skill-installations/.work/` | 処理中だけ使う作業用ディレクトリ。コミットしないでください |
| `CLAUDE.md` などの指示ファイル | 末尾に、マーカーコメントで囲んだ短い指示を追記する。ファイルがなければ作る |
| `docreview.toml` | `--init-config` を付けたときだけ作る |

指示ファイルに追記されるのは、次のようなマーカーコメントで囲んだ部分（管理ブロック）だけです。

```markdown
<!-- BEGIN managed:technical-document-review -->
…
<!-- END managed:technical-document-review -->
```

既存の本文、ほかのツールが追記した部分、文字コードの BOM、改行コードには触れません。`uninstall` すると、管理ブロックだけを取り除きます。インストール後にブロックの外を編集していなければ、ファイルは追記前とまったく同じ内容に戻ります。

`.gitignore`、git の hooks、CI の設定は変更しません。プロジェクトの `.gitignore` には次を手で追加してください。

```gitignore
.skill-installations/.work/
.docreview/
```

## 既存ファイルの保護

- インストーラーが入れたものではない同名のファイルやディレクトリ（自分で入れた yomiyasu など）があれば、上書きせずに処理を中止します（何も書き込みません）。
- 管理対象のファイルが手で変更されていれば、上書きせずに処理を中止します（`--force` で明示した場合を除く）。
- `docreview.toml`、用語集、レビュー結果（`.docreview/`）は、`update` でも `uninstall` でも変更・削除しません。
- ディレクトリをまとめて削除することはしません。インストーラーが作ったディレクトリも、空になったときだけ削除します。
- 途中で失敗したら、それまでの変更を元に戻します。

## トラブルシューティング

| メッセージ | 原因と対処 |
|---|---|
| `managed block was edited by hand` | 指示ファイルの管理ブロックの内側が手で変更されています。手で加えた変更を破棄してよい場合は、`--force CLAUDE.md` のようにファイルを指定して再実行します。変更を残したい場合は、その内容をマーカーコメントの外へ移してから再実行します |
| `not managed by this installer` | 同名のファイルやスキルが既にあります。どちらを残すか決めて、不要な方を移動してから再実行します。名前が同じで中身が違うスキルもあります（例: 別の作者が公開している japanese-tech-writing）。中身を確認してから移動してください。インストーラーが入れていないファイルは `--force` でも上書きしません |
| `ledger … is corrupt` | `.skill-installations/` の記録が壊れています。git から元に戻してください |
| `no SKILL.md in …vendor/…` | 併用スキルの submodule を取得していません。このリポジトリで `git submodule update --init` を実行します |
| マーカーコメントが重複している、または片方しかない | 指示ファイルのマーカーコメントを手で直してください（`--force` では直せません） |
| `an unfinished installer journal exists` | 強制終了などで、前回の処理が途中で止まっています。`recover` を実行すると、その処理の前の状態に戻します |

## 終了コード

| コード | 意味 |
|---|---|
| 0 | 成功（`check` では、記録と一致している） |
| 1 | 衝突があった、または `check` で不一致が見つかった |
| 2 | 引数や設定の誤り（submodule を取得していない場合を含む） |
| 3 | ファイルの読み書きに失敗した、または中断した処理が残っている（`recover` が必要） |

## ほかのスキルのインストール

インストーラー自体は特定のスキルに依存していません。`templates/<スキル名>/install.toml` を用意すれば、`--skill <スキル名>` で別のスキルも入れられます。リポジトリの外にある設定は `--metadata path/to/install.toml` で指定します。書き方は [templates/technical-document-review/install.toml](../templates/technical-document-review/install.toml) を参照してください。
