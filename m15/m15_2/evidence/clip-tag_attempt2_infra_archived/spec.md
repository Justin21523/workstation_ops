# clip-tag 規格

## 用途
使用 open_clip（ViT-B-32）對指定資料夾中的圖片進行零樣本場景分類，輸出每張圖前 5 個場景標籤與分數，結果以 JSON 寫入輸出目錄，同時在 stdout 印出摘要。

## 輸入

| 參數 | 說明 | 預設值 |
|------|------|--------|
| `--input-dir` | 待標記圖片所在目錄 | `/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/` |
| `--out-dir` | JSON 輸出目錄 | `/mnt/c/ai_projects/agent_work/tool_out/clip-tag` |
| `--model-path` | open_clip 權重檔（.safetensors） | `/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` |
| `--top-k` | 每張圖保留的標籤數 | `5` |
| `--vocab` | 候選場景詞表（逗號分隔英文單字/短語） | 見下方內建詞表 |

**內建候選場景詞表（≥ 20 個，含室內外、常見場景及 person 類）：**

```
harbor, pier, beach, forest, mountain, city, park, desert, lake, river,
street, garden, kitchen, bedroom, living_room, bathroom, office, library,
garage, hallway, night, day, empty, crowded,
person, people, man, woman, child
```

所有路徑均可由命令列參數覆寫。

## 輸出

### stdout
每張圖一行，格式：

```
<檔名>: <tag1>, <tag2>, <tag3>, <tag4>, <tag5>
```

### 輸出目錄檔案
- `tags.json`：以圖片檔名為鍵，值為 `{標籤: 分數}` 的字典（按分數降序，取前 top-k）。

```json
{
  "harbor_empty_plate.png": {"harbor": 0.87, "pier": 0.74, "water": 0.61, "dock": 0.55, "sea": 0.50},
  "kitchen_night_plate.png": {"kitchen": 0.92, "night": 0.78, "indoor": 0.65, "counter": 0.52, "stove": 0.48}
}
```

### 結束碼
- `0`：全部圖片處理成功。
- `1`：輸入目錄不存在、無圖片、或 GPU 申請失敗。

## 真實樣本與預期結果

樣本目錄：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`

| 檔案 | H3 reference | 場景 |
|------|-------------|------|
| `harbor_empty_plate.png` | 352a6369 | 港口空景（無人物） |
| `kitchen_night_plate.png` | 162fcd27 | 夜間廚房空景（無人物） |

**Positive 預期：**
- `harbor_empty_plate.png` 的前 5 個標籤必須包含 **harbor** 或 **pier**。
- `kitchen_night_plate.png` 的前 5 個標籤必須包含 **kitchen**。

**Negative 預期：**
- 兩張空景板的標籤中 **不得** 出現 person 類標籤（person、people、man、woman、child）。

```json tf_meta
{
  "entry": "tool.py",
  "kind": "image-tagger",
  "resource": "GPU",
  "runtime": "clip_gpu",
  "read_paths": [
    "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/",
    "/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors"
  ],
  "write_paths": ["/mnt/c/ai_projects/agent_work/tool_out/clip-tag"],
  "out_dir": "/mnt/c/ai_projects/agent_work/tool_out/clip-tag",
  "network": false,
  "positive_samples": [
    {
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/", "--out-dir", "/mnt/c/ai_projects/agent_work/tool_out/clip-tag"],
      "expect_rc": 0,
      "expect_contains": ["harbor_empty_plate.png", "harbor", "kitchen_night_plate.png", "kitchen"]
    }
  ],
  "negative_samples": [
    {
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/", "--out-dir", "/mnt/c/ai_projects/agent_work/tool_out/clip-tag"],
      "expect_rc": 0,
      "expect_not_contains": ["person", "people", "man", "woman", "child"]
    }
  ]
}
```

## 資源等級
GPU（RTX 5080）。程式必須透過 `gpu-lease run --class BATCH` 申請 GPU 後方可載入模型與推論；未取得 lease 則以結束碼 1 退出。

## 允許讀寫的路徑
讀：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`、`/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors`
寫：`/mnt/c/ai_projects/agent_work/tool_out/clip-tag`（僅此目錄，可由 `--out-dir` 覆寫）

## 是否需要網路
否。open_clip 權重已在本機，模型載入與推論全程離線。
