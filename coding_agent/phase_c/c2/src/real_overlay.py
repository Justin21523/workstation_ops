#!/usr/bin/python3
"""C2: corner badge "Agent 操作中". SIGUSR1 = hide (screenshot in progress), SIGUSR2 = show, SIGTERM = quit. Never takes focus."""
import signal, sys, os
from PyQt6.QtWidgets import QApplication, QLabel
from PyQt6.QtCore import Qt, QTimer
os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
app = QApplication(sys.argv)
lab = QLabel(sys.argv[1] if len(sys.argv) > 1 else "Agent 操作中")
lab.setWindowTitle("AgentOverlay")
lab.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
lab.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
lab.setStyleSheet("background:#c0392b;color:white;font-size:20px;font-weight:bold;padding:10px 18px;border-radius:8px;")
lab.adjustSize(); lab.show()
state = {"hide": False, "show": False, "quit": False}
signal.signal(signal.SIGUSR1, lambda *a: state.update(hide=True)); signal.signal(signal.SIGUSR2, lambda *a: state.update(show=True))
signal.signal(signal.SIGTERM, lambda *a: state.update(quit=True)); signal.signal(signal.SIGINT, lambda *a: state.update(quit=True))
def tick():
    if state["quit"]: app.quit()
    if state["hide"]: state["hide"] = False; lab.hide(); open("/tmp/real_overlay.hidden", "w").close()
    if state["show"]:
        state["show"] = False; lab.show()
        try: os.unlink("/tmp/real_overlay.hidden")
        except OSError: pass
t = QTimer(); t.timeout.connect(tick); t.start(20)
sys.exit(app.exec())
