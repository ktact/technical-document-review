# DMA リングとディスクリプタ

## ディスクリプタリング

ドライバは、バッファのアドレスと長さを記述子に書き込みます。各ディスクリプタは `struct sampledev_desc` で表されます。

```mermaid
flowchart LR
    Device -->|doorbell| Driver
```

上の図のとおり、ドライバは新しいバッファを用意した後、デバイスのドアベルレジスタに書き込んで通知します。

```c
{{#include ../code/doorbell.c}}
```

{{#include ../code/doorbell.c}}

| フィールド | 型 | 意味 |
|---|---|---|
| addr | __le64 | バッファの DMA アドレス |
| len | __le32 |
