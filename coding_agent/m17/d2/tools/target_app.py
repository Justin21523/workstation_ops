#!/usr/bin/python3
"""M17 D2 click-accuracy target (PyQt6, runs inside the sandbox).  Draws 20 magenta targets at known FRACTIONAL logical coordinates inside a
fixed-size window, records the window-local logical position of every mouse press (QMouseEvent.position(), float) to <out>.json.
usage: target_app.py <out.json> <seed>"""
import json, random, sys
from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtGui import QPainter, QColor, QBrush
from PyQt6.QtWidgets import QApplication, QWidget

OUT, SEED = sys.argv[1], int(sys.argv[2]); W, H, R = 1500, 800, 14
rng = random.Random(SEED)
TARGETS = [(round(rng.uniform(R + 20, W - R - 20), 3), round(rng.uniform(R + 20, H - R - 20), 3)) for _ in range(20)]
CLICKS = []

class Win(QWidget):
    def __init__(self):
        super().__init__(); self.setFixedSize(W, H); self.setWindowTitle("d2-target"); self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); p.fillRect(self.rect(), QColor(0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(QColor(255, 0, 255)))
        for x, y in TARGETS: p.drawEllipse(QPointF(x, y), R, R)
    def mousePressEvent(self, e):
        CLICKS.append([e.position().x(), e.position().y()])
        json.dump({"targets": TARGETS, "clicks": CLICKS, "size": [W, H], "dpr": self.devicePixelRatioF()}, open(OUT, "w"))

app = QApplication(sys.argv); w = Win(); w.show()
json.dump({"targets": TARGETS, "clicks": CLICKS, "size": [W, H], "dpr": w.devicePixelRatioF()}, open(OUT, "w"))
sys.exit(app.exec())
