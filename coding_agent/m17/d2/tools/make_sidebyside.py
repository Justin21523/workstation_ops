from PIL import Image, ImageDraw
SH = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/shots"
host = Image.open(f"{SH}/host_full.png").convert("RGB").resize((1280, 720), Image.LANCZOS)
apps = ["kate", "dolphin", "konsole", "systemsettings"]
cell = (800, 533); W = 1280 + 20 + cell[0] * 2 + 10; Hh = max(720 + 60, cell[1] * 2 + 10 + 60)
sheet = Image.new("RGB", (W, Hh), (60, 60, 60)); d = ImageDraw.Draw(sheet)
sheet.paste(host, (0, 50)); d.text((10, 10), "PHYSICAL desktop (read-only screenshot; Brave is maximised in front of Dolphin/Konsole, so those four apps are NOT visible here)", fill=(255, 255, 255))
d.text((1300, 10), "SANDBOX desktop: Kate / Dolphin / Konsole / System Settings, each 1200x800 logical at 1.7x", fill=(255, 255, 255))
for i, a in enumerate(apps):
    im = Image.open(f"{SH}/sbx_{a}.png").convert("RGB").resize(cell, Image.LANCZOS)
    sheet.paste(im, (1300 + (i % 2) * (cell[0] + 10), 50 + (i // 2) * (cell[1] + 10))); d.text((1304 + (i % 2) * (cell[0] + 10), 52 + (i // 2) * (cell[1] + 10)), a, fill=(255, 255, 0))
sheet.save(f"{SH}/side_by_side_d2.png"); print(sheet.size)
