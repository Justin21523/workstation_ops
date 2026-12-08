# clip-tag 規格

## 用途

使用 open\_clip（ViT-B-32）對指定資料夾內的圖片進行零樣本場景分類，輸出每張圖前 5 個場景標籤與分數，結果以 JSON 寫入輸出目錄。GPU 使用必須透過 gpu-lease 申請。

## 輸入

| 參數 | 預設值 | 說明 |
| :---- | :---- | :---- |
| `--input-dir` | `/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/` | 待標記圖片所在目錄（讀取 .png / .jpg / .jpeg / .webp） |
| `--out-dir` | `/mnt/c/ai_projects/agent_work/tool_out/clip-tag` | JSON 輸出目錄 |
| `--model` | `/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` | open\_clip 權重檔（離線，不可下載） |
| `--top-k` | `5` | 每張圖保留的標籤數 |
| `--tags` | 見下方候選詞表 | 逗號分隔的候選場景標籤（英文單字或短語） |

### 候選場景詞表（零樣本分類，至少 20 個）

```
harbor, pier, dock, marina, waterfront,
kitchen, dining, restaurant, cafe,
living room, bedroom, bathroom, office, hallway, library,
park, forest, beach, mountain, street, garden,
city, building, road, bridge, field, farm,
person, people, man, woman, child, crowd
```

工具啟動時以 `gpu-lease run --class BATCH` 申請 GPU 租約，取得後才載入模型與推論；若 gpu-lease 不可用或租約取得失敗，工具以非零結束碼退出。

## 輸出

### stdout

每張圖一行，格式：

```
<檔名>: tag1(score1), tag2(score2), tag3(score3), tag4(score4), tag5(score5)
```

### 輸出檔案

- `<out-dir>/tags.json`：以圖片檔名為鍵，值為包含 `tags`（字串陣列）與 `scores`（浮點數陣列）的物件。

### 結束碼

- `0`：所有圖片成功標記。  
- `1`：輸入目錄不存在、無圖片、gpu-lease 失敗、模型載入失敗等錯誤。

## 真實樣本與預期結果

樣本目錄 `/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/` 內含兩張 H3 已核准空景底圖（sha256 與 H3 references checksum 一致，無任何人物）：

- `harbor_empty_plate.png`（H3 reference 352a6369，港口空景）  
- `kitchen_night_plate.png`（H3 reference 162fcd27，夜間廚房空景）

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
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/", "--out-dir", "/mnt/c/ai_projects/agent_work/tool_out/clip-tag"],
      "expect_rc": 0,
      "expect_contains": ["harbor_empty_plate.png", "harbor", "kitchen_night_plate.png", "kitchen", "tags.json"]
    }
  ],
  "negative_samples": [
    {
      "args": ["--input-dir", "/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/", "--out-dir", "/mnt/c/ai_projects/agent_work/tool_out/clip-tag"],
      "expect_rc": 0,
      "expect_not_contains": ["person", "people", "man", "woman", "child", "crowd"]
    }
  ]
}
```

## 資源等級

GPU（RTX 5080，torch cu130 \+ open\_clip），必須經 `gpu-lease run --class BATCH` 取得租約後方可使用。

## 允許讀寫的路徑

讀：`/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/`、`/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors` 寫：`/mnt/c/ai_projects/agent_work/tool_out/clip-tag`

## 是否需要網路

否