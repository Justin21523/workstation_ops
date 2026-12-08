# clip-tag 規格

## 用途

使用 open\_clip（ViT-B-32）對指定資料夾內的圖片進行零樣本場景分類，輸出每張圖前 5 個場景標籤與分數，結果以 JSON 寫入輸出目錄，stdout 同步印出摘要。GPU 存取一律透過 `gpu-lease run --class BATCH` 取得。

## 輸入

| 參數 | 說明 | 預設值 |
| :---- | :---- | :---- |
| `input_dir`（位置參數） | 待標記圖片所在目錄 | 無（必填） |
| `--out-dir` | JSON 輸出目錄 | `os.environ.get("TF_OUT_DIR", "/mnt/c/ai_projects/agent_work/tool_out/clip-tag")` |
| `--top-k` | 每張圖保留的標籤數 | `5` |
| `--model` | open\_clip 模型名稱 | `ViT-B-32` |
| `--weights` | open\_clip 權重檔路徑 | `/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` |
| `--vocab-file` | 可選：自訂候選詞表（每行一個標籤）；未提供時使用內建詞表 | 無 |

### 內建候選場景詞表（零樣本分類，≥ 20 個）

```
harbor, pier, dock, port, beach, forest, mountain, city street, park, desert,
kitchen, dining room, restaurant, living room, bedroom, bathroom, office,
warehouse, garage, hallway,
person, people, man, woman, child
```

工具啟動時將上述詞表作為 open\_clip 零樣本分類的候選 prompt 集合（格式：`a photo of a {label}`）。若提供 `--vocab-file` 則完全取代內建詞表。

### GPU 取得方式

程式內部以 subprocess 呼叫：

```
gpu-lease run --class BATCH -- python3 tool.py <args>
```

若 `gpu-lease` 不可用或取得失敗，工具以非零結束碼退出並印出錯誤訊息。

## 輸出

### stdout

每張圖片一行，格式：

```
<filename>: <tag1>(<score1>), <tag2>(<score2>), <tag3>(<score3>), <tag4>(<score4>), <tag5>(<score5>)
```

分數保留小數點後 4 位。

### 輸出檔案

- `<out_dir>/tags.json`：JSON 物件，以圖片檔名為鍵，值為包含 `tags`（字串陣列，依分數遞減）與 `scores`（浮點數陣列）的物件。

```json
{
  "harbor_empty_plate.png": {
    "tags": ["harbor", "pier", "dock", "port", "beach"],
    "scores": [0.3120, 0.2845, 0.1502, 0.1201, 0.0987]
  },
  "kitchen_night_plate.png": {
    "tags": ["kitchen", "dining room", "restaurant", "living room", "office"],
    "scores": [0.4210, 0.2103, 0.1340, 0.1102, 0.0899]
  }
}
```

### 結束碼

- `0`：所有圖片成功處理。  
- `1`：輸入目錄不存在、無圖片、GPU 取得失敗、權重檔缺失等致命錯誤。  
- `2`：部分圖片處理失敗（仍寫出成功部分）。

## 真實樣本與預期結果

樣本資料夾：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`

內含兩張 H3 已核准空景底圖（sha256 與 H3 references checksum 一致，無任何人物）：

| 檔案 | H3 reference | 場景 |
| :---- | :---- | :---- |
| `harbor_empty_plate.png` | 352a6369 | 港口空景 |
| `kitchen_night_plate.png` | 162fcd27 | 夜間廚房空景 |

**Positive 預期：**

- `harbor_empty_plate.png` 前 5 標籤必須包含 `harbor` 或 `pier`。  
- `kitchen_night_plate.png` 前 5 標籤必須包含 `kitchen`。

**Negative 預期：**

- 兩張空景板的前 5 標籤均不得出現 person 類標籤（`person`、`people`、`man`、`woman`、`child`）。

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
      "args": ["/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/"],
      "expect_rc": 0,
      "expect_contains": [
        "harbor_empty_plate.png",
        "harbor",
        "kitchen_night_plate.png",
        "kitchen"
      ]
    }
  ],
  "negative_samples": [
    {
      "args": ["/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/"],
      "expect_rc": 0,
      "expect_not_contains": [
        "person",
        "people",
        "man",
        "woman",
        "child"
      ]
    }
  ]
}
```

## 資源等級

GPU（RTX 5080），必須經 `gpu-lease run --class BATCH` 取得 GPU 租約後方可執行推論。runtime 為 `clip_gpu`（Python 3.12，torch cu130，open\_clip）。

## 允許讀寫的路徑

讀：

- `/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`（樣本圖片目錄）  
- `/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors`（open\_clip 權重）

寫：

- `/mnt/c/ai_projects/agent_work/tool_out/clip-tag`（輸出目錄，寫入 `tags.json`）

## 是否需要網路

否。open\_clip 權重已在本機離線存放，工具不可連網。