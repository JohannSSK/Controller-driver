"""Light and dark palettes plus the little styling Qt does not provide."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

THEMES = {
    "dark": dict(window="#1e1f22", card="#2a2c31", sidebar="#242529",
                 text="#eceef2", muted="#9aa0aa", border="#3a3d44",
                 button="#34373e", accent="#5b8cff", warn="#f0b44c"),
    "light": dict(window="#f4f5f7", card="#ffffff", sidebar="#e9ebef",
                  text="#1d2026", muted="#646b76", border="#d5d8de",
                  button="#eef0f3", accent="#2f6bef", warn="#9a6200"),
}
colors = dict(THEMES["dark"])          # read by the painted widgets

STYLE = """
QFrame#card {{ background: {card}; border: 1px solid {border}; border-radius: 12px; }}
QListWidget#sidebar {{ background: {sidebar}; border: none; padding: 8px; outline: 0; }}
QListWidget#sidebar::item {{ padding: 10px 12px; border-radius: 8px; }}
QListWidget#sidebar::item:selected {{ background: {accent}; color: white; }}
QLabel#title {{ font-size: 22px; font-weight: 600; }}
QLabel#heading {{ font-size: 14px; font-weight: 600; }}
QLabel#muted {{ color: {muted}; }}
QLabel#warning {{ color: {warn}; }}
QWidget#side {{ background: {sidebar}; }}
"""


def apply(app, mode):
    if mode == "system":
        scheme = QGuiApplication.styleHints().colorScheme()
        mode = "light" if scheme == Qt.ColorScheme.Light else "dark"
    colors.clear()
    colors.update(THEMES[mode])
    app.setStyle("Fusion")
    palette = QPalette()
    role = QPalette.ColorRole
    for name, key in [(role.Window, "window"), (role.Base, "card"),
                      (role.AlternateBase, "sidebar"), (role.Button, "button"),
                      (role.WindowText, "text"), (role.Text, "text"),
                      (role.ButtonText, "text"), (role.Highlight, "accent"),
                      (role.PlaceholderText, "muted")]:
        palette.setColor(name, QColor(colors[key]))
    palette.setColor(role.HighlightedText, QColor("white"))
    for name in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, name, QColor(colors["muted"]))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.format(**colors))
