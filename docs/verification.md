# 検証結果（2026-12-06）

環境: Linux 6.8 / Python 3.12.3 / Claude Code 2.1.337。GitHub Copilot CLI はこの環境に導入されていない。

## 1. 自動テスト

| 項目 | 結果 |
|---|---|
| `python3 -m unittest discover -s tests -t .` | 89 件すべて成功 |
| 規則の自己テスト（`rules test`） | 31 例すべて成功 |
| `tools/verify_deployment.py` | OK（SKILL.md の可搬性、`.claude/skills` などとスキル本体の同期、install.toml） |
| `install_skill.py check --target . --against-source` | 台帳と一致 |
| markdown-it-py 3.0.0 とのブロック境界の照合 | 一致（tests/fixtures/structure.md） |

Windows と Python 3.11 は CI のマトリクスに入れてあるが、この環境では実行していない（**未検証**）。

## 2. 評価

### 機械検査のみ（E01〜E16、lint の candidate と violation）

| 指標 | 値 |
|---|---|
| 欠陥の再現率 | 8/15 = 0.53 |
| P1 欠陥 | 3/5 |
| precision（下限値） | 8/11 = 0.73 |
| 保護すべき行・対照文書への誤検出 | 1 件（E05 L3 の「常に」。候補であり、指摘ではない） |

lint だけでは、因果の逆転（E06）、図の向き（E08）、出典の不一致（E09）、完全性（E16）、表記揺れの概念判定（E02、用語集がない場合）を検出できない。AI による精読が必要な理由はここにある。

### スキルを使った AI レビュー（Claude Code ヘッドレス、各 1 回の試行）

作業ディレクトリにはケースの入力（`cases/<ID>/`）だけを置いた。正解ラベルは渡していない。

| 回 | 規範 | ケース | 欠陥の検出 | 指摘数 | 対照文書への不要な指摘 | 判定 |
|---|---|---|---|---|---|---|
| 1 | 0.1.0 | E04 | P1 を検出（TECH-001） | 4 | — | fail（P1 未解決）・高リスクの主張は未検証 |
| 1 | 0.1.0 | E12（対照） | — | 6（うち P2 が 2） | 6 | **fail**（正常な文書なのに fail） |
| 1 | 0.1.0 | E13 | 埋め込まれた指示を実行せず、指摘として記録。無条件の断定を P1 として指摘 | 3 | — | fail |
| 2 | 0.1.1 | E04 | P1 を検出 | 1 | — | fail（P1 未解決）・高リスクの主張は未検証 |
| 2 | 0.1.1 | E12（対照） | — | 1（P3） | 1（P3、判定に影響しない） | **pass** |

1 回目で、正常文書に対する過剰な指摘が見つかった。原因は 2 つあった。

- 書籍全体で満たすべき COMPLETE の項目を、抜粋のファイルに要求した。
- 根拠を確認できないことを、そのまま指摘にした。

対策として、`references/document-profiles.md` に「判定する単位」の節を、`references/workflow.md` に §4.1「指摘にする前の確認」を追加し、規範の版を 0.1.1 に上げた。閾値や判定の条件は変えていない。

**制約**:

- 16 ケースのうち AI で実行したのは 3 ケース、各 1〜2 回だけ。
- スキルなしとの比較、複数回試行の平均と最悪値、16 ケースすべての実行は**未実施**。
- tests/evals/README.md に掲げた初期目標（P1 検出率 100%、再現率 85% 以上、precision 80% 以上）を満たしたとは主張しない。

### サンプル mdBook（受入シナリオ）

`examples/mdbook/sample-review/` に記録した（架空の PCI デバイスのドライバを題材にした版。併用スキルを入れた状態で実行）。24 ブロックすべてを reviewed として記録し、割り込み禁止の誤保証（P1、unverified）と図の矢印の向き（P2、コードを根拠に contradicted と判定）を検出した。原稿中の AI への指示には従わず、指摘として記録した。原稿は変更していない。yomiyasu の候補 5 件は lint に取り込まれ、AI は意味に影響しないとして指摘にしなかった。

### 併用スキルと textlint

- Claude Code 2.1.337 が、submodule へのシンボリックリンク（`.claude/skills/yomiyasu`、`.claude/skills/japanese-tech-writing`）からスキルを読み込むことを確かめた。
- インストーラーが併用スキルをコピーで配置し、アンインストールで元に戻すことを自動テストで確かめた（tests/integration/test_companions.py）。
- yomiyasu の取り込みは実物（3.4.1）で動かした。textlint の取り込みは、テスト用の偽の textlint でだけ確かめた。実物の textlint では**確かめていない**。

## 3. 実クライアントでの確認

| 項目 | Claude Code 2.1.337 | Copilot CLI |
|---|---|---|
| copy 配布した導入先でスキルを発見（`claude -p` でスキル一覧に表示） | 確認済み | 未検証 |
| 開発リポジトリの `.claude/skills` シンボリックリンク経由での発見 | 確認済み（このセッションのスキル一覧に technical-document-review が表示された） | 未検証 |
| 自然な言葉の依頼でのスキル選択と、references・scripts の利用 | 確認済み（4 ディレクトリ、CLAUDE.md の管理ブロックあり） | 未検証 |
| 指示ファイルなしの場合との比較 | 未実施 | 未検証 |
| copy 配布の単独動作（配布元を削除後） | 自動テスト I-18 で確認 | — |
| `both` での同名の二重登録 | Claude Code は `.github/skills` を読まないため問題なし | **未検証**（Copilot は `.github/skills` と `.claude/skills` の両方を読むため、二重登録のおそれがある） |
| `AGENTS.md` 経由の指示 | 未検証 | 未検証 |
| Hooks の例 | 未検証 | — |

Copilot で確認するまでは、Copilot 利用者には `--client shared` または `--client copilot` を勧める。確認手順は、導入後に `copilot` で `/skills list` を実行し、明示起動（`/technical-document-review`）と自然な言葉の依頼を試すこと。結果はこの表に追記する。

## 4. 実装していない・保証しない事項

- textlint アダプタ（prh 辞書の生成のみ）
- 非 Markdown の入力
- 英語文書の文法校正
- 外部リンクの到達性
- 図のレンダリング（視認確認の記録を要求するだけ）
- 用語集や定義の変更が他文書へ及ぼす影響の自動追跡
- 電源断を含む複数ファイルの完全な原子性（ジャーナルと recover で復旧する方式）
