# 通知

ドライバは新しいバッファを用意した後、デバイスに通知（kick）する。

```mermaid
flowchart LR
    Device -->|kick| Driver
```
