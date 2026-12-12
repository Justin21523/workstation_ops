# M17 P1-5 見證單（Witness Sheet）

- **鏡像備份目錄（6TB）**：`/mnt/backup6tb/m17_witness_p15_20261212_203232/`（`sha256sum -c SHA256SUMS.txt` 25/25 `OK`）
- **備註**：下列 `.cast`、`traces/*.jsonl`、Godot `.png` 截圖與 2D 遊戲 `.mp4` 均受 `.gitignore` 排除，僅保留於工作站本機與 6TB 鏡像。

| 類別 | 檔案路徑 | 說明 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| asciinema | `coding_agent/m17/witness/witness_orch-p15-godot3d-20261212_181107.cast` | Task A (Godot 3D) 編排錄影 | `bebf3a8881a818e73429107c9733cb3cb78a5d807c6de3c4e4014d7f6364ec4e` | |
| asciinema | `coding_agent/m17/witness/witness_orch-p15-web2d-20261212_192152.cast` | Task B Run 1 (Web 2D) 編排錄影 | `aedba81a5c815b64a5688e98882f6943defc5b6b8464674e5276a9d2eb39c6bf` | |
| asciinema | `coding_agent/m17/witness/witness_orch-p15-web2d-v2-20261212_195848.cast` | Task B Run 2 (Web 2D PASS) 編排錄影 | `99b1c9bf17ca1a43939c8ecc61ce48ef31d6c103f2554f135b64ab66b7732218` | |
| Godot 截圖 | `coding_agent/m17/witness/p15_godot3d_shot1_main_f10.png` | `main.tscn` frame 10 (`igpu-radeonsi`, 449 colors) | `de760bb651a88e6c9757fb30634d95332270e1b2d9ab592043175d982d20d38e` | |
| Godot 截圖 | `coding_agent/m17/witness/p15_godot3d_shot2_main_f90.png` | `main.tscn` frame 90 (`igpu-radeonsi`, 360 colors) | `7edd0eb270cde8fee44f39558a617882e693fe6c62737aefb55137c857261ebf` | |
| 2D 遊戲影片 | `coding_agent/m17/witness/p15_web2d_gameplay_1080p15_fmp4.mp4` | Web 2D 1080p 15fps fMP4 (CPU ffmpeg, 5080 +0 MB) | `aeaef919fe08f2787b51b4c3e2b99dd9ce112919160734149ecf8da8cbabe978` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/34db210c40-10.jsonl` | Godot 3D Orchestrator (iq3s) | `c8ee28fea31797020063b1c8cb303535fec1ff68a2b6cacefd52db62edc33618` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/f74b64cd1f-11.jsonl` | Godot 3D sub1-core (fast) | `0b0ec02da14a76a2335f8c2c92c3dba668b48b32c03f37e6922ab53f82594b3f` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/0c29ea9aca-12.jsonl` | Godot 3D sub2-entities (fast) | `e6497335c6b263bf0fcdb0bd733a03ddd70e6a8d66a9ebc4646f30fcb9546d94` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/fb0b5ac8af-13.jsonl` | Godot 3D sub3-integration-tests (fast) | `11132869b55b6708beda8f9a540861f2863460395f0b7511039ce15e2566b980` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/886cfccec2-14.jsonl` | Godot 3D fix1 (fast) | `e444eec7ccd79edfd77cb01e59d1935be8351355ac0245f3daa8ac450bbaf824` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-godot3d_20261212_181107/9bcf47565e-15.jsonl` | Godot 3D fix2 (fast) | `530a1ce3beef2a2330cf01d4a6ae08fb836e605d6af89c70b6b64aef2a66c797` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/8310d55caf-16.jsonl` | Web 2D Run 1 Orchestrator (iq3s) | `7164e55c8df9c565d4f2bb5157f90179554a3f91c9912b54ead4a7b97d5eb539` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/f2d91d14fe-17.jsonl` | Web 2D Run 1 sub2 attempt 1 | `bc89056c2172123ab3e1cf3b79e0b395c097aa6a6cd4bf502e6e1530c12b3de0` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/ef97179f68-18.jsonl` | Web 2D Run 1 sub1 attempt 1 | `b58acf8678c961a08a81a79c4e26bde0cd3533be1cd3899f9408c3f2e35e0cbf` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/f2d91d14fe-19.jsonl` | Web 2D Run 1 sub2 attempt 2 | `90b06b32b74058ce66d4ee0c3ef2f2b1fed54968e430da4aea7e53124056e70e` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/ef97179f68-20.jsonl` | Web 2D Run 1 sub1 attempt 2 | `20d301d0bd6404e4237a0b5c3ca9f3e31f48e817735c87585d808a7c2eed2a61` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d_20261212_192152/21a340d057-21.jsonl` | Web 2D Run 1 sub3 attempt 1 | `27e539ddd9fa04576505420c866eb796d85d44c1c44d8c67a2208817172aff6f` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/88da55a0d5-22.jsonl` | Web 2D Run 2 Orchestrator (iq3s) | `ad29e3f3c5bb13fc46fa1c8e0c3b0ef6aab7a71c9a418b9507ecc7144a50b18e` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/50d23d0baf-23.jsonl` | Web 2D Run 2 sub2 (fast) | `f6bd408fb64fcbee3db29ac7e6c7bd08630ec90e18d99ae740b80ddf95d09142` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/2bf31ddb6b-24.jsonl` | Web 2D Run 2 sub1 (fast) | `de1f9b93c5a3be69e2c704d6a4308028440ea55eb53885258d6056b8bf5158b3` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/1e7a3ca353-25.jsonl` | Web 2D Run 2 sub3 attempt 1 | `72cc7bfbee6e48de45ce1a831423095cd1b99f89088ab64d98d33e338ea083df` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/1e7a3ca353-26.jsonl` | Web 2D Run 2 sub3 attempt 2 | `4f5de80ff22e7ce53dde1f0a2d6e86cb339a871ba690c6f324d651bcdbd36154` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/1bdd919076-27.jsonl` | Web 2D Run 2 fix1 (fast) | `6a5897fc8b8e9c72f3c2552329d60cefb8eb866ccb34e8f29555884939b022cf` | |
| Trace JSONL | `coding_agent/m17/witness/traces/orch_p15-web2d-v2_20261212_195848/dc1be16360-28.jsonl` | Web 2D Run 2 Reviewer (iq3s) | `3fe3e49fa76b7b3bb7e3459af8da98bbcad25a5a334598485d533d75dcd0c359` | |
