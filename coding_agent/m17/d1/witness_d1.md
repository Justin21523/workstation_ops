# M17 D1 見證單

日期 2026-12-11。錄影檔不進 git（.gitignore），鏡像於 `/mnt/backup6tb/m17_witness_d1_20261211/`；本機路徑 `coding_agent/m17/witness/`。SHA256 清單：`witness/SHA256SUMS.txt`。

| # | 項目 | 結果／錄影 | SHA256 | Justin 簽核 |
|---|---|---|---|---|
| 1 | asciinema 安裝與 SHA256 核對 | ~/.local/bin/asciinema 3.2.1 |  | ☐ |
| 2 | OpenClaw 2026.12.1 不受 CVE-2026-44109 影響；無 12/6 ACP advisory | d1_report.md 步驟 0 |  | ☐ |
| 3 | openclaw security audit | 未執行（需 sudo）— 待 Justin |  | ☐ |
| 4 | iq3s 改造前 4 格 | witness/d1_iq3s_before.cast | `a19c2b7dd5ff1f9c…` | ☐ |
| 5 | iq3s 改造後 4 格 | witness/d1_iq3s_after.cast | `71d502b24fa58f7d…` | ☐ |
| 6 | fast 改造前 4 格 | witness/d1_fast_before.cast | `afb618c07f20cd79…` | ☐ |
| 7 | fast 改造後 4 格 | witness/d1_fast_after.cast | `633bbc4b9bbc4b26…` | ☐ |
| 8 | q6 改造前 4 格 | witness/d1_q6_before.cast | `169ecbd8c90bc710…` | ☐ |
| 9 | q6 改造後 4 格 | witness/d1_q6_after.cast | `6174bc51d7249d93…` | ☐ |
| 10 | opencode 冒煙 PASS | witness/d1_smoke_opencode.cast | `1aed11dd59a1f7f5…` | ☐ |
| 11 | pi-local 冒煙 PASS | witness/d1_smoke_pi-local.cast | `26abfb839b035e29…` | ☐ |
| 12 | hermes-local 冒煙 PASS | witness/d1_smoke_hermes-local.cast | `59f5cf2061d4a05a…` | ☐ |
| 13 | claude-local 冒煙 PASS（/v1/messages） | witness/d1_smoke_claude-local.cast | `afdf0cabdcad0e4a…` | ☐ |
| 14 | omp-local 冒煙 PASS | witness/d1_smoke_omp-local.cast | `d29ee5134c544cfc…` | ☐ |
| 15 | 互動畫面思考內容人眼確認 | 尚未做 — 待 Justin |  | ☐ |

完整 SHA256：
```
633bbc4b9bbc4b26a90282a45ef07ccec17f697492e00175082205f8edbb8040  d1_fast_after.cast
afb618c07f20cd79c273fd810373f366a54e1fd2f95a2e2684f97b89b27e3d84  d1_fast_before.cast
71d502b24fa58f7dc23c7f96bb4592d792d097b9b80558ccf13c9d926e06e1f8  d1_iq3s_after.cast
a19c2b7dd5ff1f9cf819ffea0c88015b0be1342cc9ac4b70aa0a354b08718765  d1_iq3s_before.cast
6174bc51d7249d93aeda181becd6231d3d88c2ab2f50a08a403eecc36e07dc44  d1_q6_after.cast
169ecbd8c90bc710f23ffa0488b56c541e761aa64a254d706c6c4aac845aa411  d1_q6_before.cast
afdf0cabdcad0e4aacafac7e9a6899dab8a489fdd1bceaf29985a0fb2e1c226d  d1_smoke_claude-local.cast
59f5cf2061d4a05aa9d43e4a527b11e78d69e477bab9f733e2015fafc7cc86f4  d1_smoke_hermes-local.cast
d29ee5134c544cfc71938efc93d8925823c61f66f826872f90d6a754e2178cd2  d1_smoke_omp-local.cast
1aed11dd59a1f7f5d99689d401e92b7ea9a47a9290de158307ec5fa23b7869dc  d1_smoke_opencode.cast
26abfb839b035e291a4748ba54d99ce025a3425fa203dd370ff865f8e17efc22  d1_smoke_pi-local.cast
```

結論：12/12 格改造後通過、0 格退步、5/5 CLI 冒煙通過、無 CLI 退回。偏離：埠 8082（Justin 已同意）。
