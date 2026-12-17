"""The GPCWindows theme: black with deep red. One palette feeds the Qt stylesheet, the Qt palette, the painted
panels and the Monaco theme (web/gpc.js), so everything matches. There is one theme only; the old
dark/light/system choice is gone."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QPalette

DATA = (Path(__file__).with_name("data")).as_posix()     # stylesheet images (tab close button)

GPC = {
    # surfaces, darkest to lightest
    "bg": "#0b0b0d", "panel": "#111114", "raised": "#1a1a1f", "hover": "#222228", "border": "#26262b",
    "border_hi": "#3a3a42", "text": "#e8e8ea", "muted": "#8a8a93",
    # brand: "brand" is the deep red for fills; "accent" is the same hue light enough to read on black
    "brand": "#56040a", "brand_hi": "#6e0710", "brand_lo": "#3a0207", "accent": "#c41e2a", "accent_text": "#ffffff",
    "selection": "#3d0a10", "ok": "#3fbf7f", "warn": "#e0a43a", "error": "#ff4d57", "status_text": "#f3dcdd",
    # controller art
    "pad_body": "#17171b", "pad_edge": "#2a2a30", "pad_btn": "#232328", "pad_on": "#d42a36",
    "pad_label": "#c8c8cc", "trigger_fill": "#c41e2a",
    # Monaco
    "ed_bg": "#0e0e11", "ed_line": "#16161a", "ed_kw": "#ff4f5e", "ed_num": "#ffd28a", "ed_str": "#d6c08e",
    "ed_fn": "#f2c14e", "ed_lib": "#ff8a65", "ed_ident": "#e8a0a6", "ed_const": "#ff9f5a", "ed_comment": "#5c5c66",
    "ed_type": "#d9737c", "ed_var": "#e8e8ea", "ed_param": "#ff9aa2",
}


def resolve(choice: str = "") -> dict:
    """The theme dict. `choice` is the old Settings value; it is ignored (one theme)."""
    return dict(GPC, name="dark")


def qcolor(t: dict, key: str) -> QColor:
    return QColor(t[key])


def palette(t: dict) -> QPalette:
    """Qt palette for what the style draws itself (check boxes, radio buttons, sliders, native text cursors)."""
    p = QPalette()
    c = lambda k: QColor(t[k])   # noqa: E731
    R = QPalette.ColorRole
    for role, key in ((R.Window, "bg"), (R.WindowText, "text"), (R.Base, "raised"), (R.AlternateBase, "panel"),
                      (R.Text, "text"), (R.Button, "raised"), (R.ButtonText, "text"), (R.BrightText, "accent_text"),
                      (R.Highlight, "brand"), (R.HighlightedText, "accent_text"), (R.ToolTipBase, "panel"),
                      (R.ToolTipText, "text"), (R.PlaceholderText, "muted"), (R.Link, "accent"), (R.Light, "border_hi"),
                      (R.Midlight, "border"), (R.Mid, "border"), (R.Dark, "bg"), (R.Shadow, "bg")):
        p.setColor(role, c(key))
    if hasattr(R, "Accent"):
        p.setColor(R.Accent, c("accent"))
    for role in (R.WindowText, R.Text, R.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, c("muted"))
    return p


def stylesheet(t: dict) -> str:
    return f"""
* {{ font-size: 9.5pt; }}
QMainWindow, QDialog {{ background: {t['bg']}; color: {t['text']}; }}
QWidget {{ color: {t['text']}; }}
QToolTip {{ background: {t['panel']}; color: {t['text']}; border: 1px solid {t['brand']}; padding: 4px 6px; }}

/* title bar */
#titlebar {{ background: {t['bg']}; border-bottom: 1px solid {t['border']}; }}
#titlebar QLabel#wintitle {{ color: {t['muted']}; }}
#titlebar QMenuBar {{ background: transparent; border: none; }}
#titlebar QMenuBar::item {{ background: transparent; padding: 5px 10px; margin: 0; border-radius: 3px; }}
#titlebar QMenuBar::item:selected {{ background: {t['hover']}; }}
#titlebar QMenuBar::item:pressed {{ background: {t['brand']}; color: {t['accent_text']}; }}
#titlebar QToolButton {{ background: transparent; border: none; border-radius: 0; padding: 0; }}
#titlebar QToolButton:hover, #titlebar QToolButton[hot="true"] {{ background: {t['hover']}; }}
#titlebar QToolButton:pressed, #titlebar QToolButton:down {{ background: {t['raised']}; }}
#titlebar QToolButton#winclose:hover {{ background: {t['accent']}; }}
#titlebar QToolButton#winclose:pressed {{ background: {t['brand']}; }}

/* main toolbar */
QToolBar#toolbar {{ background: {t['panel']}; border: none; border-bottom: 1px solid {t['border']}; spacing: 2px;
    padding: 3px 6px; }}
QToolBar#toolbar QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 3px;
    padding: 4px 9px; }}
QToolBar#toolbar QToolButton:hover {{ background: {t['hover']}; border-color: {t['border']}; }}
QToolBar#toolbar QToolButton:pressed {{ background: {t['raised']}; }}
QToolBar#toolbar QToolButton:disabled {{ color: {t['muted']}; }}
QToolBar#toolbar QToolButton#primary {{ background: {t['brand']}; color: {t['accent_text']};
    border: 1px solid {t['brand_hi']}; font-weight: 600; padding: 4px 14px; }}
QToolBar#toolbar QToolButton#primary:hover {{ background: {t['brand_hi']}; border-color: {t['accent']}; }}
QToolBar#toolbar QToolButton#primary:pressed {{ background: {t['brand_lo']}; }}
QToolBar#toolbar QToolButton#primary:disabled {{ background: {t['raised']}; color: {t['muted']}; border-color: {t['border']}; }}
QToolBar::separator {{ background: {t['border']}; width: 1px; margin: 5px 6px; }}

/* icon rail */
QToolBar#rail {{ background: {t['bg']}; border: none; border-right: 1px solid {t['border']}; spacing: 0; padding: 0; }}
QToolBar#rail QToolButton {{ background: transparent; border: none; border-left: 2px solid transparent;
    border-radius: 0; padding: 0; margin: 0; min-width: 44px; min-height: 44px; }}
QToolBar#rail QToolButton:hover {{ background: {t['hover']}; }}
QToolBar#rail QToolButton:checked {{ background: {t['panel']}; border-left: 2px solid {t['accent']}; }}

/* docks and panels */
QMainWindow::separator {{ background: {t['border']}; width: 1px; height: 1px; }}
QMainWindow::separator:hover {{ background: {t['brand']}; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget > QWidget, QTabWidget::pane, QFrame#panel {{ background: {t['panel']}; border: none; }}
#panelhead {{ background: {t['panel']}; border-bottom: 1px solid {t['border']}; }}
#panelhead QLabel {{ color: {t['muted']}; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }}
#panelhead QToolButton {{ background: transparent; border: none; border-radius: 3px; padding: 2px; }}
#panelhead QToolButton:hover {{ background: {t['hover']}; }}

/* tabs: editor documents, bottom panels, tab widgets */
QTabBar {{ background: {t['bg']}; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 6px 14px; border: none;
    border-top: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {t['text']}; background: {t['panel']}; }}
QTabBar::tab:selected {{ color: {t['text']}; background: {t['panel']}; border-top: 2px solid {t['accent']}; }}
QTabBar#doctabs::tab {{ border-right: 1px solid {t['border']}; padding: 7px 10px 7px 14px; }}
QTabBar#doctabs::tab:selected {{ background: {t['ed_bg']}; }}
QTabBar::close-button {{ image: url("{DATA}/tab-close.svg"); subcontrol-position: right; border-radius: 3px;
    margin: 2px; }}
QTabBar::close-button:hover {{ image: url("{DATA}/tab-close-hover.svg"); background: {t['brand']}; }}
QTabWidget::tab-bar {{ left: 0; }}

/* buttons and inputs */
QPushButton, QToolButton {{ background: {t['raised']}; border: 1px solid {t['border']}; border-radius: 3px;
    padding: 5px 12px; }}
QPushButton:hover, QToolButton:hover {{ background: {t['hover']}; border-color: {t['border_hi']}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {t['brand_lo']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t['muted']}; background: {t['panel']}; }}
QPushButton:checked {{ background: {t['brand']}; border-color: {t['accent']}; color: {t['accent_text']}; }}
QPushButton:focus {{ border-color: {t['accent']}; }}
QPushButton#primary, QPushButton:default {{ background: {t['brand']}; color: {t['accent_text']};
    border-color: {t['brand_hi']}; font-weight: 600; }}
QPushButton#primary:hover, QPushButton:default:hover {{ background: {t['brand_hi']}; border-color: {t['accent']}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QTextBrowser {{ background: {t['raised']};
    border: 1px solid {t['border']}; border-radius: 3px; padding: 4px 6px; selection-background-color: {t['brand']};
    selection-color: {t['accent_text']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {t['accent']}; }}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border-color: {t['border_hi']}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {t['panel']}; border: 1px solid {t['border_hi']}; outline: none;
    selection-background-color: {t['brand']}; selection-color: {t['accent_text']}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}

/* lists and tables */
QTableView, QTreeView, QListView {{ background: {t['panel']}; alternate-background-color: {t['raised']};
    border: none; gridline-color: {t['border']}; selection-background-color: {t['brand']};
    selection-color: {t['accent_text']}; outline: none; }}
QTreeView::item:hover, QListView::item:hover {{ background: {t['hover']}; }}
QHeaderView {{ background: {t['panel']}; }}
QHeaderView::section {{ background: {t['bg']}; color: {t['muted']}; border: none;
    border-bottom: 1px solid {t['border']}; border-right: 1px solid {t['border']}; padding: 4px 6px; font-weight: 600; }}

/* status bar: the red strip along the bottom */
QStatusBar {{ background: {t['brand']}; color: {t['status_text']}; border-top: 1px solid {t['brand_hi']}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {t['status_text']}; padding: 0 8px; }}
QStatusBar QToolButton, QStatusBar QPushButton {{ background: transparent; color: {t['status_text']}; border: none;
    border-radius: 0; padding: 1px 8px; }}
QStatusBar QToolButton:hover, QStatusBar QPushButton:hover {{ background: {t['brand_hi']}; }}

/* menus */
QMenuBar {{ background: {t['bg']}; }}
QMenu {{ background: {t['panel']}; border: 1px solid {t['border_hi']}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 28px 5px 24px; background: transparent; }}
QMenu::item:selected {{ background: {t['brand']}; color: {t['accent_text']}; }}
QMenu::item:disabled {{ color: {t['muted']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 4px 0; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 6px; }}

/* scroll bars */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #2e2e35; border-radius: 2px; min-height: 28px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #2e2e35; border-radius: 2px; min-width: 28px; margin: 2px; }}
QScrollBar::handle:hover {{ background: #45454e; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: {t['border']}; }}
QLabel#muted {{ color: {t['muted']}; }}
QLabel#warn {{ color: {t['warn']}; }}
QLabel#error {{ color: {t['error']}; }}
QLabel#ok {{ color: {t['ok']}; }}
QGroupBox {{ border: 1px solid {t['border']}; border-radius: 3px; margin-top: 16px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {t['muted']}; font-weight: 600; }}
"""


def monaco_theme(t: dict) -> dict:
    """Monaco defineTheme() data; semantic token types map to the same colors."""
    c = lambda k: t[k].lstrip("#")   # noqa: E731
    rules = [
        {"token": "comment", "foreground": c("ed_comment"), "fontStyle": "italic"},
        {"token": "keyword", "foreground": c("ed_kw"), "fontStyle": "bold"},
        {"token": "number", "foreground": c("ed_num")},
        {"token": "string", "foreground": c("ed_str")},
        {"token": "type", "foreground": c("ed_type")},
        {"token": "function", "foreground": c("ed_fn")},
        {"token": "function.defaultLibrary", "foreground": c("ed_lib")},
        {"token": "enumMember", "foreground": c("ed_ident")},
        {"token": "macro", "foreground": c("ed_const")},
        {"token": "variable", "foreground": c("ed_var")},
        {"token": "variable.readonly", "foreground": c("ed_const")},
        {"token": "parameter", "foreground": c("ed_param")},
        {"token": "operator", "foreground": c("ed_var")},
    ]
    colors = {"editor.background": t["ed_bg"], "editor.lineHighlightBackground": t["ed_line"],
              "editor.lineHighlightBorder": t["ed_line"], "editorGutter.background": t["ed_bg"],
              "editor.foreground": t["ed_var"], "editorCursor.foreground": t["accent"],
              "editor.selectionBackground": t["brand"] + "cc", "editor.inactiveSelectionBackground": t["brand"] + "80",
              "editor.selectionHighlightBackground": t["brand"] + "55", "editor.findMatchBackground": t["accent"] + "88",
              "editor.findMatchHighlightBackground": t["brand"] + "99", "editor.wordHighlightBackground": "#ffffff12",
              "editorLineNumber.foreground": "#45454d", "editorLineNumber.activeForeground": t["text"],
              "editorIndentGuide.background1": "#1f1f24", "editorIndentGuide.activeBackground1": "#3a3a42",
              "editorBracketMatch.background": t["brand"] + "66", "editorBracketMatch.border": t["accent"],
              "editorWidget.background": t["panel"], "editorWidget.border": t["border_hi"],
              "editorSuggestWidget.background": t["panel"], "editorSuggestWidget.border": t["border_hi"],
              "editorSuggestWidget.selectedBackground": t["brand"], "editorSuggestWidget.highlightForeground": t["pad_on"],
              "editorHoverWidget.background": t["panel"], "editorHoverWidget.border": t["border_hi"],
              "list.hoverBackground": t["hover"], "list.activeSelectionBackground": t["brand"],
              "list.highlightForeground": t["pad_on"], "focusBorder": t["accent"],
              "input.background": t["raised"], "input.border": t["border"],
              "scrollbarSlider.background": "#ffffff14", "scrollbarSlider.hoverBackground": "#ffffff26",
              "scrollbarSlider.activeBackground": t["brand"] + "cc", "editorOverviewRuler.border": t["ed_bg"],
              "editorError.foreground": t["error"], "editorWarning.foreground": t["warn"],
              "minimap.background": t["ed_bg"]}
    return {"base": "vs-dark", "inherit": True, "rules": rules, "colors": colors, "semanticHighlighting": True}
