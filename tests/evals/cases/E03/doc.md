# ジョブキューの設計

API サーバはジョブを `JobQueue` 型の queue に追加する（enqueue する）。

ワーカは queue からジョブを取り出し、処理結果を `ResultQueue` に書き込む。両者は別の型であり、統一しない。
