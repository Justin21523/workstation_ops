# clip-tag 規格

## 用途

使用 open\_clip（ViT-B-32）對指定資料夾內的圖片進行零樣本場景分類，輸出每張圖前 5 個場景標籤與分數，結果寫成 JSON 至輸出目錄，並透過 gpu-lease 取得 GPU 資源。

## 輸入

| 參數 | 說明 | 預設值 |
| :---- | :---- | :---- |
| `--input-dir` | 待標記圖片所在目錄（含 .png / .jpg / .jpeg） | 無（必填） |
| `--out-dir` | JSON 輸出目錄 | `/mnt/c/ai_projects/agent_work/tool_out/clip-tag` |
| `--model-path` | open\_clip 權重檔路徑 | `/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` |
| `--top-k` | 每張圖輸出的標籤數 | `5` |

所有路徑均可由命令列參數覆寫。

### 候選場景詞表（零樣本分類，至少 20 個）

工具內建以下英文候選標籤，用於 open\_clip 零樣本分類：

```
harbor, pier, dock, port, kitchen, restaurant, living room, bedroom,
bathroom, office, warehouse, factory, forest, beach, mountain, city,
street, park, garden, person, people, man, woman, child, dog, cat,
car, building, bridge, road, highway, airport, train station, library,
school, hospital, church, market, cafe, gym, pool, playground, farm,
field, lake, river, ocean, desert, snow, night, day, sunset, sunrise
```

詞表包含室內場景、室外場景、以及 person/people 類標籤，確保工具不會因無標籤可打而失敗。

## 輸出

### stdout

每張圖一行，格式：

```
<檔名>: <tag1>(<score1>), <tag2>(<score2>), <tag3>(<score3>), <tag4>(<score4>), <tag5>(<score5>)
```

### 輸出檔案

- 檔名：`tags.json`  
- 位置：`--out-dir` 指定目錄（預設 `/mnt/c/ai_projects/agent_work/tool_out/clip-tag`）  
- 結構：以圖片檔名為鍵，值為含 `tags`（字串陣列）與 `scores`（浮點數陣列）的物件：

```json
{
  "harbor_empty_plate.png": {
    "tags": ["harbor", "pier", "dock", "port", "ocean"],
    "scores": [0.42, 0.31, 0.18, 0.06, 0.03]
  },
  "kitchen_night_plate.png": {
    "tags": ["kitchen", "restaurant", "living room", "night", "office"],
    "scores": [0.55, 0.20, 0.12, 0.08, 0.05]
  }
}
```

### 結束碼

- `0`：所有圖片處理成功。  
- `1`：輸入目錄不存在、無可處理圖片、或 GPU 取得失敗。

### GPU 取得方式

程式內部以 `gpu-lease run --class BATCH` 申請 GPU，不直接佔用裝置。

## 真實樣本與預期結果

樣本資料夾：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`

- `harbor_empty_plate.png`（H3 reference 352a6369，港口空景，無人物）  
- `kitchen_night_plate.png`（H3 reference 162fcd27，夜間廚房空景，無人物）

**Positive 預期：**

- `harbor_empty_plate.png` 的前 5 個標籤必須包含 `harbor` 或 `pier`。  
- `kitchen_night_plate.png` 的前 5 個標籤必須包含 `kitchen`。

**Negative 預期：**

- 兩張空景板的標籤中不得出現 person 類標籤（`person`、`people`、`man`、`woman`、`child`）。

```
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
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/"],
      "expect_rc": 0,
      "expect_contains": ["harbor_empty_plate.png", "kitchen_night_plate.png", "kitchen"]
    }
  ],
  "negative_samples": [
    {
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/"],
      "expect_rc": 0,
      "expect_not_contains": ["person", "people", "man", "woman", "child"]
    }
  ]
}
```

## 資源等級

GPU（RTX 5080），必須經 `gpu-lease run --class BATCH` 取得，不可直接佔用 GPU 裝置。

## 允許讀寫的路徑

讀：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`、`/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` 寫：`/mnt/c/ai_projects/agent_work/tool_out/clip-tag`

## 是否需要網路

否（open\_clip 權重已在本機，離線執行）