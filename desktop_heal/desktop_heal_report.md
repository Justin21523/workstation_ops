# 桌面全面健檢與根因修復報告（2026-12-08）

狀態：**verified（2026-12-08）**：3 次冷開機（`desktop-check` 每次全 PASS）＋2 次登出重登（Justin 回報全部正常）。 備份與一鍵還原：`~/Downloads/desktop_heal_20261208_184423_backup/`（驗收已完成，是否清理由 Justin 決定；`*_restore_all.sh`、`*_SOURCE_MAP.tsv`、`*_STAGE_ADDED.txt`、`*_SHA256SUMS`，已鏡像 /mnt/backup6tb/downloads\_mirror/）。未硬性驗收完成前保留。 未動：NVIDIA／AMD 驅動、CUDA、ROCm、ComfyUI、ai-llm、任何 ai-\* 服務（前後比對：ai-llm iq3s、ComfyUI 200、8080 200、rocminfo 3 agents、RADV 兩卡皆同）。

## 日常指令

`desktop-check`（唯讀，登入後執行；任何 FAIL 回傳 1；程式 /mnt/c/ai\_tools/ops/desktop-heal/desktop-check，\~/.local/bin 為軟連結）。檢查：kwin／plasmashell 為 radeonsi 且在 iGPU、`/dev/dri/igpu-card`→7c:00.0、user manager 環境無污染、kwin DRM 日誌、NRestarts=0、fcitx5、Print 快捷鍵、縮放 1.7、failed 單元、AI 服務與 ComfyUI、Shake Cursor 關閉、游標尺寸一致、System Monitor 首頁、Dolphin 狀態列、三個掛載點、/tmp 殘留腳本。

## 根因（證據）

1. **ld.so 順序（最底層根因）**：`/etc/ld.so.conf.d/20-amdgpu.conf`（amdgpu-install）讓所有程式先載 `/opt/amdgpu` 的 libdrm\_amdgpu 2.4.125，Mesa 26.2.4 需 2.4.134 → radeonsi 初始化失敗 → **kwin 實際跑 llvmpipe（CPU）**。解釋：GL 初始化失敗、得用 `QT_QUICK_BACKEND=software`（軟體後端不支援 ShaderEffect → 圖示文字陰影變實心黑框）、System Monitor 觸發 kwin 崩潰。kwin\_wayland 帶 `cap_sys_nice`，會忽略 `LD_LIBRARY_PATH`，只能由 ld.so 修。修法：新增 `/etc/ld.so.conf.d/00-system-libdrm-first.conf`（內容 `/usr/lib/x86_64-linux-gnu`）＋ldconfig，不動任何 ROCm／amdgpu 檔；還原＝同腳本加 `undo`。  
2. **KWIN\_DRM\_DEVICES 冒號切分**：`/dev/dri/by-path/pci-0000:7c:00.0-card` 的冒號被當分隔符 → "No suitable DRM devices"，kwin 連續重啟。修法：udev 規則 `/etc/udev/rules.d/60-igpu-stable.rules` 建立 `/dev/dri/igpu-card`（以 PCI 0000:7c:00.0 比對，不受 card 編號漂移）；`gpu.conf` 與 `igpu-drm-env.service`（優先 igpu-card、否則 readlink by-path；WantedBy graphical-session-pre.target）。  
3. **Wayland 環境變數污染**：`~/.profile` 與 `~/.profile.d/90-gpu-optimizations`（以及被 `for` 迴圈一併 source 的 `.bak` 可執行檔）匯出 NVIDIA-only 的 `__GLX_VENDOR_LIBRARY_NAME`、`VK_ICD_FILENAMES`、`__NV_PRIME_RENDER_OFFLOAD`、`LIBVA_DRIVER_NAME`、`ANGLE_DEFAULT_PLATFORM`，經 SDDM wayland-session 進入桌面。修法：加 `XDG_SESSION_TYPE != wayland` 條件；`.bak` 移到 `~/.profile.d.disabled/`。**user manager 有 Linger=yes，登出不會重置環境**，殘留的 `LIBGL_ALWAYS_SOFTWARE`、`LIGBL_ALWAYS_SOFTWARE`（拼錯）等需 `systemctl --user unset-environment`。`~/.bashrc:229` 的 `VK_ICD_FILENAMES` 只影響互動 shell，未動。  
4. **kwinrc 被截斷**：只剩 `[Wayland]`，遺失 Compositing／Desktops／Tiling／`[Xwayland] Scale=1.7`。以 plasma\_bk 的完整版原子還原（mktemp＋mv，不用 kwriteconfig6 與執行中的 kwin 競寫）。  
5. **全域快捷鍵（更正舊判斷）**：Plasma 6.6 的 `org.kde.kglobalaccel` 由 **kwin\_wayland 本身提供**，`plasma-kglobalaccel.service` 立即結束是正常的，不是 Print 失效原因。Print 失效是 kwin 在 llvmpipe／反覆重啟下設定遺失。現況（經 `busctl --user call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel setShortcut asaiu …` 設定，寫入 kglobalshortcutsrc）：`Print`→\_launch（Spectacle 主視窗，`onLaunchAction=TakeFullscreenScreenshot`）；`Meta+Shift+S`、`Meta+Shift+Print`→RectangularRegionScreenShot。**直接改 kglobalshortcutsrc 會被 kwin 覆蓋**，要用 D-Bus。  
6. **Fcitx5**：`~/.pam_environment` 另設 GTK／QT／SDL／GLFW\_IM\_MODULE，與 Wayland text-input-v3 重複 → 移除，保留 `XMODIFIERS`。kwinrc `InputMethod[$e]` 維持 `fcitx5-wayland-launcher.desktop`（`--reopen`，kwin 重啟後自動重開 fcitx5）。Brave／Discord 已帶 `--enable-wayland-ime`。  
7. **System Monitor／ksystemstats／guard**：自製 sensorface `org.local.workstation.gpumetric/metadata.json` 缺 `"KPackageStructure": "KSysguard/SensorFace"` 已補。`gpu-monitor-guard` 每 60 秒以 D-Bus 喚醒並重啟 ksystemstats（一天 1400+ 次），而 ksystemstats 閒置會自行退出。改為每 5 分鐘；`guard.py` 先檢查 ksystemstats 在跑才動作，檢查中途消失視為正常（不再報失敗）。  
8. **殘留／雜訊**：移除 `software.conf`（plasmashell、spectacle）drop-in 與 System Monitor `.desktop` 覆蓋；`nvidia-settings-autostart`、`ubuntu-advantage-notification` 以 `~/.config/autostart/*.desktop` `Hidden=true` 隱藏；`sudo systemctl mask apport-autoreport.path`（apport 本就 `enabled=0`）；刪除 /tmp 的 f.sh、fix2\~4.sh 與 7 份 `~/plasma_bk*`（逐檔 sha256 與備份相同才刪）。

## UI 細節（第二批）

- **Shake Cursor**：`kwinrc [Plugins] shakecursorEnabled=false`。`org.kde.KWin.reconfigure` **不會卸載已載入的 effect**，需另用 `qdbus6 org.kde.KWin /Effects org.kde.kwin.Effects.unloadEffect shakecursor`。  
- **游標尺寸**：`kcminputrc` cursorSize=32、DMZ-White；Xwayland `Xcursor.size=54`＝32×1.7，兩邊一致；**不要**設 `XCURSOR_SIZE`（分數縮放下 wl\_cursor 與 XWayland 無法用同一個值，會互相打架）。  
- **System Monitor 首頁**：`~/.local/share/plasma-systemmonitor/overview.page` 的 `Face-106123406501568` 由 `GPU (all GPUs combined)` 改為 `Storage` 圓環（`disk/all/used`＋`totalSensors=[used,total]`，同 Memory 樣式）。系統原檔 `/usr/share/plasma-systemmonitor/overview.page` 未動。  
- **Dolphin**：25.12.3 **沒有** `ShowSpaceInfo` 設定鍵（kcfg 與執行檔皆無，只有 StatusBarSpaceInfo 元件）；改設 `dolphinrc [General] ShowStatusBar=FullWidth`（選項 Small／FullWidth／Disabled）。需重開 Dolphin 才生效。

## 全機健檢結果（唯讀）

failed 單元：系統與使用者皆為空。fstab 與掛載：`/`(nvme1n1p2)、`/mnt/c`(nvme0n1p1)、`/mnt/backup6tb`(sda1，nofail) 皆正常可寫，用量 49%／47%／62%；記憶體可用 44 GiB、swap 0。核心／journal：無 ext4／nvme／NVRM／Xid 錯誤。無關雜訊（不處理）：`/dev/i2c-*` EACCES（DDC 亮度偵測，使用者不在 i2c 群組）、evolution-source-registry、bluetooth adv\_monitor、wifi bgscan、amdgpu Overdrive 提示（ppfeaturemask，AI 服務側）；`agent-netguard-lan6` 開機時 IPv6 前綴尚未就緒失敗一次，隨後自行更新成功。`$HOME` 內有 root 擁有的檔案（`d2_od_commit_test_output.log`、`hf3u_driver_migration/*.log`、`.anime-adventure-lab/output/sessions`、`.local/state/rtx5080-fan`），未更動。

## 排錯 SOP（下次桌面異常時）

1. `desktop-check` 看哪項 FAIL。  
2. 黑畫面／重登迴圈：`journalctl --user -b -u plasma-kwin_wayland | grep -iE "drm|No suitable"`；確認 `/dev/dri/igpu-card` 存在、`systemctl --user show-environment | grep KWIN_DRM`。  
3. 畫面卡頓或 GL 問題：`qdbus6 org.kde.KWin /KWin supportInformation | grep "OpenGL renderer"` 必須是 radeonsi；若是 llvmpipe，先查 `ldconfig -p | grep libdrm_amdgpu`（system 路徑要排在 /opt/amdgpu 前）、再查環境變數污染與 `systemctl --user show-environment`。  
4. 環境變數類問題記得 **Linger**：改檔後要 `systemctl --user unset-environment …`，登出不會清。  
5. 快捷鍵：用 D-Bus 查 `org.kde.kglobalaccel`（擁有者是 kwin），不要手改 kglobalshortcutsrc。  
6. 任何步驟異常：`bash ~/Downloads/desktop_heal_20261208_184423_backup/desktop_heal_20261208_184423_restore_all.sh`；ld.so 還原 `sudo bash …stage3_sudo_ldso.sh undo`；udev 規則 `sudo rm /etc/udev/rules.d/60-igpu-stable.rules && sudo udevadm control --reload-rules`。TTY 進入：Ctrl+Alt+F3。

## 已知限制

- 根因 1 是以 kwin supportInformation／EGL 探測／libdrm 版本證實；System Monitor 觸發 kwin 崩潰的精確堆疊未取得（未安裝 systemd-coredump，Justin 決定不裝）。  
- `Meta+Shift+S` 現為矩形截圖，與 Spectacle 預設（啟動主視窗）不同，Spectacle 套件更新後若被重設需重跑 D-Bus 設定。  
- 驗收期間 `desktop-check` 的 ai-llm profile 行在開機後約 25 秒內會顯示 none（`ai-llm-restore` 載入模型中），屬正常。

## 補充（第三批，2026-12-08）

- **互動 shell 殘留**：`~/.bashrc` 末段硬編碼 `VK_ICD_FILENAMES`（NVIDIA-only）、`__EGL_VENDOR_LIBRARY_FILENAMES=10_nvidia.json`、`MOZ_X11_EGL=1`；從 Konsole 啟動的 GUI 程式會繼承而失去 iGPU／Mesa 路徑。已加 `XDG_SESSION_TYPE != wayland` 條件（備份 `*_home__justin__.bashrc_pre_wayland_guard`）；需要時在單一指令前臨時加變數。另外：Konsole 行程本身若在清理前啟動，會把當時的 `GTK_IM_MODULE`／`QT_IM_MODULE` 傳給所有分頁，**關掉 Konsole 重開即乾淨**（冷開機後自然消失）。檢查範圍：~~/.bashrc、~~/.bash\_profile、\~/.profile、/etc/bash.bashrc、/etc/profile.d、Konsole profile 皆無 `LIBGL_ALWAYS_SOFTWARE`／`QT_QUICK_BACKEND` 硬編碼。  
- **System Monitor 首頁**：Justin 自行在 Edit Page 存檔的版本（Storage 圓環 `disk/all/used`、總量 `disk/all/total`）已同步進備份，並成為 `restore_all.sh` 還原的版本（舊版標為 ARCHIVE，避免完整還原時蓋掉使用者頁面）。`desktop-check` 的首頁檢查改為只看 `highPrioritySensorIds` 是否仍選 `gpu/all/usage`（顏色殘留鍵無害）。  
- **discord-guard（Justin 決定連修復動作也自動放行）**：`~/.hermes/plugins/discord-guard/policy.py`（備份 `policy.py.bak_desktop_heal`）新增兩條精確規則：`desktop-check`（無參數，auto）與 `desktop-repair <env|shortcuts|shake|failed>`（auto；腳本 /mnt/c/ai\_tools/ops/desktop-heal/desktop-repair，固定、可重複執行）。**完整還原（restore\_all.sh）刻意不自動放行**：仍走按鈕核准；`desktop-repair restore` 與帶參數的 `desktop-check` 為 deny。已用 `classify_command` 實測 14 種輸入（含 `/tmp/evil/desktop-check` 路徑冒充→w2、`&& sudo`→w2）並重啟 `hermes-gateway.service`（active）。還原：`cp policy.py.bak_desktop_heal policy.py` 後重啟 gateway。  
- **R9700 監控「N/A／recovering」（與桌面修復無關）**：`r9700-sensor-watchdog` 有一筆 2026-11-16 未 ack 的舊故障（SMU 感測器 ENOTSUP），導致每次開機都從 RECOVERING 起算、需 60 秒靜默期，System Monitor 的 R9700 欄位這段時間顯示 N/A。感測器與核心日誌皆正常。2026-12-08 由 Justin 核准後執行 `r9700_watchdog.py ack`（證據改名為 `*.acked.json` 保留）並重啟 `r9700-sensor-watchdog.service`，之後 `unacked_fault=false`、`overall_ready=true`、直接 UNKNOWN→OK。下次冷開機應不再出現 recovering；若仍出現請回報。