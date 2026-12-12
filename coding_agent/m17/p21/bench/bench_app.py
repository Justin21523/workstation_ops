#!/usr/bin/python3
"""M17 P2-1 Step 2: 20-target GUI Grounding benchmark PyQt6 app (Breeze Dark style, AT-SPI + blind-spot + micro targets).

Runs inside P2-0 1.7x virtual desktop sandbox:
  bench_app.py <out_json_path>
Records exact ground-truth bounding boxes & centers in window-local logical coordinates,
plus every mouse press received via QApplication eventFilter (covers both QPushButtons and CanvasWidget).
"""
import json
import math
import os
import sys
from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QApplication, QPushButton, QWidget

WIN_W, WIN_H = 1520, 880

# 20 targets in window-local logical coordinates (x, y, w, h)
# Categories:
#   - std_button (6): real QPushButton widgets (AT-SPI + OCR + Vision visible)
#   - blind_icon (8): QPainter-only vector icons on canvas (0 AT-SPI nodes, 0 text)
#   - mini_target (6): 14..24 logical px tiny targets on canvas (test high-precision + zoom-in)
TARGET_SPECS = [
    # 6 Standard QPushButton widgets
    {"id": "btn_save", "cat": "std_button", "desc": "the 'Save Project' button", "ocr": "Save Project", "rect": [40, 26, 170, 42]},
    {"id": "btn_export", "cat": "std_button", "desc": "the 'Export Video' button", "ocr": "Export Video", "rect": [230, 26, 170, 42]},
    {"id": "btn_audit", "cat": "std_button", "desc": "the 'Run Audit' button", "ocr": "Run Audit", "rect": [420, 26, 150, 42]},
    {"id": "btn_zoom", "cat": "std_button", "desc": "the 'Reset Zoom' button", "ocr": "Reset Zoom", "rect": [590, 26, 160, 42]},
    {"id": "btn_prefs", "cat": "std_button", "desc": "the 'Preferences' button", "ocr": "Preferences", "rect": [770, 26, 160, 42]},
    {"id": "btn_close", "cat": "std_button", "desc": "the 'Close Panel' button", "ocr": "Close Panel", "rect": [1310, 26, 170, 42]},
    # 8 Blind-spot vector icons (44x44 logical px, QPainter only, no text, no AT-SPI)
    {"id": "icon_play", "cat": "blind_icon", "desc": "the green circular Play triangle icon", "ocr": "", "rect": [120, 160, 48, 48]},
    {"id": "icon_pause", "cat": "blind_icon", "desc": "the orange Pause icon with two vertical bars", "ocr": "", "rect": [300, 160, 48, 48]},
    {"id": "icon_trash", "cat": "blind_icon", "desc": "the red Trash Can delete icon", "ocr": "", "rect": [480, 160, 48, 48]},
    {"id": "icon_search", "cat": "blind_icon", "desc": "the cyan Magnifying Glass search icon", "ocr": "", "rect": [660, 160, 48, 48]},
    {"id": "icon_gear", "cat": "blind_icon", "desc": "the silver Settings Gear cogwheel icon", "ocr": "", "rect": [120, 320, 48, 48]},
    {"id": "icon_folder", "cat": "blind_icon", "desc": "the yellow Folder icon", "ocr": "", "rect": [300, 320, 48, 48]},
    {"id": "icon_lock", "cat": "blind_icon", "desc": "the orange Padlock security icon", "ocr": "", "rect": [480, 320, 48, 48]},
    {"id": "icon_star", "cat": "blind_icon", "desc": "the gold 5-pointed Star favorite icon", "ocr": "", "rect": [660, 320, 48, 48]},
    # 6 Tiny miniature targets (14x14 .. 24x24 logical px)
    {"id": "mini_pin_blue", "cat": "mini_target", "desc": "the small 14x14 blue circular dot marker near (980, 220)", "ocr": "", "rect": [973, 213, 14, 14]},
    {"id": "mini_close_x", "cat": "mini_target", "desc": "the small 16x16 red X close icon in the top-right corner of the Inspector card", "ocr": "", "rect": [1394, 148, 16, 16]},
    {"id": "mini_checkbox", "cat": "mini_target", "desc": "the small 18x18 square checkbox directly to the left of the text 'Snap Grid'", "ocr": "", "rect": [940, 360, 18, 18]},
    {"id": "mini_port_in", "cat": "mini_target", "desc": "the small 14x14 cyan input socket circle on the left edge of the 'Shader' box", "ocr": "", "rect": [913, 520, 14, 14]},
    {"id": "mini_port_out", "cat": "mini_target", "desc": "the small 16x16 lime output socket circle on the right edge of the 'Shader' box", "ocr": "", "rect": [1173, 520, 16, 16]},
    {"id": "mini_plus", "cat": "mini_target", "desc": "the small 22x22 '+' zoom-in square icon at the bottom-right corner of the canvas", "ocr": "", "rect": [1448, 818, 22, 22]},
]


def _enriched_specs():
    out = []
    for t in TARGET_SPECS:
        x, y, w, h = t["rect"]
        out.append({
            **t,
            "cx": x + w / 2.0,
            "cy": y + h / 2.0,
            "min_dim": min(w, h),
        })
    return out


class BenchWindow(QWidget):
    def __init__(self, out_path: str):
        super().__init__()
        self.out_path = out_path
        self.specs = _enriched_specs()
        self.clicks = []
        self.last_hit_id = None
        self.setFixedSize(WIN_W, WIN_H)
        self.setWindowTitle("p21-grounding-bench")
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)
        self.setStyleSheet(
            "BenchWindow { background-color: #202328; color: #eff0f1; }"
            "QPushButton { background-color: #31363b; color: #eff0f1; border: 1px solid #525962; "
            "border-radius: 5px; font-size: 14px; font-weight: 600; }"
            "QPushButton:hover { background-color: #3daee9; color: #ffffff; }"
        )
        self.buttons = []
        for t in self.specs:
            if t["cat"] == "std_button":
                x, y, w, h = t["rect"]
                btn = QPushButton(t["ocr"], self)
                btn.setObjectName(t["id"])
                btn.setGeometry(x, y, w, h)
                self.buttons.append(btn)
        self.flush()

    def record_press(self, lx: float, ly: float):
        # Record window-local logical coordinate and match nearest enclosing or nearest target
        hit = None
        for t in self.specs:
            x, y, w, h = t["rect"]
            if x <= lx <= x + w and y <= ly <= y + h:
                hit = t["id"]
                break
        if hit:
            self.last_hit_id = hit
        self.clicks.append({"lx": round(lx, 3), "ly": round(ly, 3), "hit_id": hit})
        self.flush()
        self.update()

    def flush(self):
        data = {
            "window_size": [WIN_W, WIN_H],
            "dpr": self.devicePixelRatioF(),
            "targets": self.specs,
            "clicks": self.clicks,
        }
        tmp = self.out_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, self.out_path)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Main dark workspace background + toolbar divider
        p.fillRect(self.rect(), QColor(32, 35, 40))
        p.fillRect(0, 0, WIN_W, 92, QColor(41, 44, 48))
        p.setPen(QPen(QColor(68, 74, 82), 1))
        p.drawLine(0, 92, WIN_W, 92)

        # Left Blind-Spot Canvas panel
        p.setPen(QPen(QColor(70, 76, 86), 1.5))
        p.setBrush(QBrush(QColor(37, 41, 48)))
        p.drawRoundedRect(30, 115, 760, 720, 8, 8)
        p.setPen(QColor(150, 160, 175))
        p.setFont(QFont("Sans Serif", 10))
        p.drawText(48, 138, "Canvas Toolbar (Icon-Only / No AT-SPI)")

        # 8 distinct vector icons
        self._draw_icon(p, "icon_play", 120, 160, 48)
        self._draw_icon(p, "icon_pause", 300, 160, 48)
        self._draw_icon(p, "icon_trash", 480, 160, 48)
        self._draw_icon(p, "icon_search", 660, 160, 48)
        self._draw_icon(p, "icon_gear", 120, 320, 48)
        self._draw_icon(p, "icon_folder", 300, 320, 48)
        self._draw_icon(p, "icon_lock", 480, 320, 48)
        self._draw_icon(p, "icon_star", 660, 320, 48)

        # Right panel: Inspector floating card + tiny targets
        p.setPen(QPen(QColor(78, 86, 98), 1.5))
        p.setBrush(QBrush(QColor(43, 47, 54)))
        p.drawRoundedRect(840, 130, 588, 690, 8, 8)
        p.setPen(QColor(220, 224, 230))
        p.setFont(QFont("Sans Serif", 11, QFont.Weight.Bold))
        p.drawText(860, 162, "Inspector Properties")

        # Tiny Target 1: mini_pin_blue (973, 213, 14, 14) on mini viewport box
        p.setPen(QPen(QColor(65, 72, 82), 1))
        p.setBrush(QBrush(QColor(26, 29, 34)))
        p.drawRect(865, 190, 240, 110)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(45, 160, 255)))
        p.drawEllipse(973, 213, 14, 14)

        # Tiny Target 2: mini_close_x (1394, 148, 16, 16)
        p.setBrush(QBrush(QColor(210, 62, 62)))
        p.drawRoundedRect(1394, 148, 16, 16, 3, 3)
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawLine(1398, 152, 1406, 160)
        p.drawLine(1406, 152, 1398, 160)

        # Tiny Target 3: mini_checkbox (940, 360, 18, 18) + label to right
        p.setPen(QPen(QColor(190, 196, 205), 2))
        p.setBrush(QBrush(QColor(28, 31, 36)))
        p.drawRect(940, 360, 18, 18)
        p.setPen(QColor(235, 238, 242))
        p.setFont(QFont("Sans Serif", 11))
        p.drawText(970, 374, "Snap Grid")

        # Tiny Targets 4 & 5: 'Shader' node box with cyan left socket & lime right socket
        p.setPen(QPen(QColor(100, 110, 125), 1.5))
        p.setBrush(QBrush(QColor(54, 60, 70)))
        p.drawRoundedRect(920, 480, 260, 94, 6, 6)
        p.setPen(QColor(235, 238, 242))
        p.setFont(QFont("Sans Serif", 11, QFont.Weight.Bold))
        p.drawText(QRectF(920, 480, 260, 94), Qt.AlignmentFlag.AlignCenter, "Shader")
        # mini_port_in (913, 520, 14, 14)
        p.setPen(QPen(QColor(20, 24, 28), 1.5))
        p.setBrush(QBrush(QColor(0, 220, 255)))
        p.drawEllipse(913, 520, 14, 14)
        # mini_port_out (1173, 520, 16, 16)
        p.setBrush(QBrush(QColor(115, 235, 85)))
        p.drawEllipse(1173, 520, 16, 16)

        # Tiny Target 6: mini_plus (1448, 818, 22, 22)
        p.setPen(QPen(QColor(135, 142, 155), 1.5))
        p.setBrush(QBrush(QColor(52, 58, 66)))
        p.drawRoundedRect(1448, 818, 22, 22, 4, 4)
        p.setPen(QPen(QColor(240, 244, 248), 2))
        p.drawLine(1459, 823, 1459, 835)
        p.drawLine(1453, 829, 1465, 829)

        # Status readout + visual hit marker on recent clicks
        p.setPen(QColor(160, 210, 170))
        p.setFont(QFont("Monospace", 10))
        hits = sum(1 for c in self.clicks if c["hit_id"])
        p.drawText(48, 812, f"Clicks: {len(self.clicks)}  Hits: {hits}  Last: {self.last_hit_id or '-'}")
        for c in self.clicks[-5:]:
            col = QColor(80, 240, 120) if c["hit_id"] else QColor(255, 90, 90)
            p.setPen(QPen(col, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(c["lx"], c["ly"]), 8, 8)

    def _draw_icon(self, p: QPainter, name: str, x: int, y: int, s: int):
        # Card backing for clean contrast
        p.setPen(QPen(QColor(68, 74, 84), 1))
        p.setBrush(QBrush(QColor(48, 53, 62)))
        p.drawRoundedRect(x, y, s, s, 8, 8)
        cx, cy = x + s / 2.0, y + s / 2.0
        if name == "icon_play":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(72, 214, 114)))
            path = QPainterPath()
            path.moveTo(cx - 8, cy - 12)
            path.lineTo(cx + 13, cy)
            path.lineTo(cx - 8, cy + 12)
            path.closeSubpath()
            p.drawPath(path)
        elif name == "icon_pause":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(245, 170, 50)))
            p.drawRect(int(cx - 10), int(cy - 11), 7, 22)
            p.drawRect(int(cx + 3), int(cy - 11), 7, 22)
        elif name == "icon_trash":
            p.setPen(QPen(QColor(235, 85, 85), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(int(cx - 11), int(cy - 9), int(cx + 11), int(cy - 9))
            p.drawRect(int(cx - 5), int(cy - 13), 10, 4)
            p.drawRect(int(cx - 9), int(cy - 9), 18, 21)
            p.drawLine(int(cx - 3), int(cy - 4), int(cx - 3), int(cy + 7))
            p.drawLine(int(cx + 3), int(cy - 4), int(cx + 3), int(cy + 7))
        elif name == "icon_search":
            p.setPen(QPen(QColor(65, 205, 235), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx - 3, cy - 3), 9, 9)
            p.drawLine(int(cx + 4), int(cy + 4), int(cx + 13), int(cy + 13))
        elif name == "icon_gear":
            p.setPen(QPen(QColor(215, 222, 230), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 8, 8)
            for k in range(8):
                ang = k * math.pi / 4.0
                p.drawLine(int(cx + 9 * math.cos(ang)), int(cy + 9 * math.sin(ang)), int(cx + 14 * math.cos(ang)), int(cy + 14 * math.sin(ang)))
        elif name == "icon_folder":
            p.setPen(QPen(QColor(245, 200, 65), 2))
            p.setBrush(QBrush(QColor(235, 185, 50)))
            p.drawRect(int(cx - 13), int(cy - 11), 10, 5)
            p.drawRoundedRect(int(cx - 13), int(cy - 7), 26, 18, 2, 2)
        elif name == "icon_lock":
            p.setPen(QPen(QColor(240, 145, 55), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(int(cx - 7), int(cy - 14), 14, 14, 0, 180 * 16)
            p.setBrush(QBrush(QColor(240, 145, 55)))
            p.drawRoundedRect(int(cx - 10), int(cy - 4), 20, 16, 2, 2)
        elif name == "icon_star":
            p.setPen(QPen(QColor(255, 215, 65), 2))
            p.setBrush(QBrush(QColor(255, 215, 65)))
            pts = []
            for i in range(10):
                r = 14.0 if i % 2 == 0 else 6.0
                ang = -math.pi / 2.0 + i * math.pi / 5.0
                pts.append(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)))
            path = QPainterPath()
            path.moveTo(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            path.closeSubpath()
            p.drawPath(path)


class GlobalPressFilter(QObject):
    def __init__(self, win: BenchWindow):
        super().__init__()
        self.win = win

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.MouseButtonPress and obj is not None:
            try:
                if hasattr(ev, "globalPosition") and self.win.isVisible():
                    gpos = ev.globalPosition()
                    # Map widget-global or screen-local click to BenchWindow-local coords
                    wpos = self.win.mapFromGlobal(gpos.toPoint())
                    # Use fractional widget position if obj == self.win else map via top-level
                    if obj is self.win:
                        self.win.record_press(ev.position().x(), ev.position().y())
                    elif isinstance(obj, QWidget) and obj.window() is self.win:
                        origin = obj.mapTo(self.win, QPointF(0.0, 0.0).toPoint())
                        self.win.record_press(float(origin.x()) + ev.position().x(), float(origin.y()) + ev.position().y())
            except Exception:
                pass
        return False


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: bench_app.py <out.json>")
    app = QApplication(sys.argv)
    win = BenchWindow(sys.argv[1])
    filt = GlobalPressFilter(win)
    app.installEventFilter(filt)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
