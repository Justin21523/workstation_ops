import sys
from PyQt6.QtWidgets import QApplication, QWidget, QLineEdit, QVBoxLayout, QLabel
from PyQt6.QtGui import QGuiApplication
QGuiApplication.setDesktopFileName("org.keepassxc.KeePassXC")
app = QApplication(sys.argv)
w = QWidget(); w.setWindowTitle("KeePassXC - 測試資料庫 (fake)"); w.resize(700, 420)
l = QVBoxLayout(w); l.addWidget(QLabel("FAKE KeePassXC for the C2R sensitive-window test")); e = QLineEdit(); e.setEchoMode(QLineEdit.EchoMode.Password); l.addWidget(e)
w.show(); sys.exit(app.exec())
