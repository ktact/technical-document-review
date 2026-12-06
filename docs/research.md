# 事前調査（2026-12-06）

## 1. 利用可能なクライアントとバージョン

| クライアント | 状態 | 確認方法 |
|---|---|---|
| Claude Code | 2.1.337 が利用可能 | `claude --version` |
| GitHub Copilot CLI | **この環境に未導入**（`copilot` コマンドなし） | `copilot --version` → command not found |
| Python | 3.12.3（要件は 3.11+） | `python3 --version` |
| markdown-it-py | 3.0.0（任意。テストの境界照合にのみ使用） | `import markdown_it` |

Copilot CLI 側の発見・起動・同名重複・シンボリックリンク処理は**未検証**（docs/verification.md）。

## 2. 公式仕様の確認結果

| 資料 | 本実装に関係する要点 |
|---|---|
| Agent Skills specification (agentskills.io/specification) | `name` は 1–64 文字の小文字英数字とハイフンで、親ディレクトリ名と一致させる。`description` は 1–1024 文字。任意フィールドは `license`、`compatibility`（500 文字以下）、`metadata`（文字列から文字列への map）、`allowed-tools`（実験的）。`scripts/`、`references/`、`assets/` を置ける。参照は 1 階層まで、SKILL.md は 500 行未満を推奨。 |
| Claude Code Skills (code.claude.com/docs/en/skills) | プロジェクトスキルは `.claude/skills/<name>/SKILL.md`。スキルフォルダのシンボリックリンクに対応し、複数の場所から同じ実体を指しても 1 回だけ読み込む。`context: fork`、`disable-model-invocation`、`$ARGUMENTS`、`` !`cmd` `` は Claude 固有の拡張。`license`、`compatibility`、`metadata` は受け付けるが動作には使わない。 |
| Copilot CLI add-skills / Agent Skills concept (docs.github.com) | プロジェクトスキルは `.github/skills`、`.claude/skills`、`.agents/skills` から検出される。個人スキルは `~/.copilot/skills`、`~/.agents/skills`。`/skills list`、`/skills reload` で確認できる。**同名重複とシンボリックリンクの扱いはページに記載がない。** |

この結果を受けた設計上の判断:

- SKILL.md の共通部分は `name`、`description`、`license`、`compatibility`、`metadata` だけを使い、Claude 固有の機能は使わない（`tools/verify_deployment.py` で検査）。
- バージョンの正本は `metadata.version` に置く。
- Copilot も `.claude/skills` を読むため、`both` では同じスキルが二重登録されるおそれがある。開発リポジトリでは `both`（両方シンボリックリンク）を採用したが、Copilot での実測が済むまでは `shared` を代替として用意する。

## 3. 既存の公開スキル・ツールの調査

調査時点のリポジトリの SKILL.md、関連ファイル、LICENSE を読んだ。読めなかったファイルは末尾に記載する。

| 候補 | ライセンス | 用語管理の規則 | スクリプト | 本要件との衝突 |
|---|---|---|---|---|
| mathbullet/skills `ja-text-communication` | MIT | 定訳 → カタカナ → 英語（略語・固有名のみ）の順。「定訳の有無は推測せず確認する」。同一概念には同一語を使い、用語表を保つ（仕組みはない） | なし | B2「地の文の英ハイフン複合語・英名詞複合も日本語に展開する」は過度な日本語化に当たる。識別子を保持する規則がない |
| ultimatile/dotfiles `japanese-writing`（terminology-discipline） | Unlicense（著者のオリジナル部分） | 定訳 → カタカナ → 意味を失う場合は英語。造語を禁止し、確認を求める手順がある。用語集はプロジェクトの GLOSSARY.md に委ねる | なし（textlint/prh はプロジェクト側） | 定着したカタカナがある語の英字表記を問題視する規則に、識別子の除外がない |
| nanaism/yomiyasu | MIT | 分野で定着した用語を使い、識別子・API 名・引用は変えない。`.yomiyasu-words/` の allow/flag リスト | lint、diff、check、hook（Python） | 「英語の術語に当てた2字以上の名詞」を書き換え候補にするため、採用済みの訳語と衝突し得る。近くで同じ語が続くことを問題視する点は「概念ごとに 1 表記」と衝突する。ファイル横断の一貫性検査はない |
| hikimay/japanese-tech-writing | MIT（ng-vocab は第三者の MIT） | 「術語は一度導入したもので通す。分野の慣用訳語を選ぶ」の 1 行程度 | なし（手動の採点表） | 英語・日本語表記の方針、用語集、根拠の要求がない。和欧間スペースの規則が識別子を壊す可能性がある |
| textlint-rule-prh | MIT | 文字列から文字列への辞書（`expected` と `patterns`、`wordBoundary` オプション） | textlint ルール | 文脈と概念を判定できない。表記の強制には使えるが、概念の管理はできない |

### 判断

- 本スキルが必要とする要件を満たす既存スキルはない。満たされていない要件は、概念単位の用語管理、識別子の保護、ファイル横断の一貫性、訳語の根拠記録、ブロック単位のレビュー台帳と判定。
- 一方で、各スキルの規則には相互に矛盾する部分（日本語化を優先するか、原語を維持するか）がある。組み合わせて使うと優先順位の調整が必要になる。
- そこで独立したスキルを新規に実装した。既存スキルの文言は取り込んでいない（ライセンス上は可能だが、規則の審査と出典表示の手間を避けた）。取り入れたのは考え方だけで、出典を記録しておく:
  - 識別子・API 名・引用を変えない（yomiyasu）
  - 造語の禁止と確認手順（ultimatile）
  - 単一の用語集を正本とし、prh 辞書を生成する方式
- その後、方針を見直した（docs/decisions.md の ADR-008）。日本語の推敲は yomiyasu と japanese-tech-writing を git submodule として取り込んで併用し、このスキルは技術文書の品質保証（正確性・根拠・用語・構成・台帳・判定）に注力する。規則の衝突は、技術的正確性と用語集を優先する順序で解決する（`references/companions.md`）。
- prh は任意のアダプタとして扱う。`glossary export --format prh` で、policy=exact の用語だけを出力する。textlint は実行環境で使えるとは限らないため、必須の依存にしない。

### 読めなかった・読んでいないもの

- ultimatile: terminology-discipline 以外の items
- hikimay: reference/rules.md、checklist.md、ng-vocab.md
- yomiyasu: references/、docs/、スクリプトのソース
- prh: src/、test/

上の評価は、読んだファイルの範囲に限った判断である。
