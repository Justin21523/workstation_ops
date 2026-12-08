---

## name: asset3d description: 用 asset3d 生成 3D 角色：指令、預設參數、限制 metadata: version: "1.0" source: assets3d/README\_使用說明.md、asset3d \--help、CURRENT\_STATE.md

# asset3d

> 目前 Discord 只能查詢；執行要等 M13-4。可以告訴 Justin 指令怎麼下，不能代跑。

執行前提：ComfyUI（`ai-comfyui`，127.0.0.1:8188）正在執行，3D 工作跑在 RTX 5080。

## 指令

用文字生成角色（描述用英文效果最好；約 5 分鐘，含 5 個動作約 5–8 分鐘）：

```sh
asset3d --prompt "a young fisherman boy in a striped shirt and shorts, realistic proportions" --name demo_fisherman
```

用圖片生成角色（`--prompt` 仍然必填；圖片要單一角色、全身、正面、A-pose、乾淨背景）：

```sh
asset3d --prompt "a young fisherman boy" --image /mnt/c/ai_projects/assets3d/m12/inputs/fisherman/front.png --name demo_from_image
```

## 最終預設參數（不用輸入；不要擅自改回舊值）

`--pose-spec auto --split p3sam --garment s1 --legs auto --skirt-chains off --rig-tries 3 --proportion auto`

- 想快一點用 `--rig-tries 1`。固定結果用 `--seed 123`。  
- 還原舊預設：`bash /mnt/c/ai_tools/media/asset3d/restore_defaults.sh`（`--new` 切回新預設，`--status` 查看）。

## 產出

`/mnt/c/ai_projects/assets3d/<日期>/<名稱>/`：`character.glb`（主要成品）、`character.fbx`、`preview.mp4`、`report.json`（QA 與 `delivery_tier`）。 交付前一定要看 `motions/<動作>/contact_sheet_<動作>.png`；QA 通過不代表外觀正常。

## 已知限制

及地斗篷與寬袖長袍失敗；長裙在蹲下、跳躍、迴旋踢時腿會穿出；Q 版尾巴常脫離；偶發腳滑與穿地。

## 非商用元件

Qwen-Image 2.1、P3-SAM、facebook/sonata encoder、HY-Motion 1.0。商用前逐一確認授權。

完整說明：/mnt/c/ai\_projects/assets3d/README\_使用說明.md