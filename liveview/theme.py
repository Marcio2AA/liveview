"""Tema escuro do LiveView — paleta neutra estilo TeleSpec (roxo de destaque + cores das plataformas)."""

from __future__ import annotations

BG = "#0e0e10"
SIDEBAR_BG = "#18181b"
PANEL = "#1f1f23"
CARD = "#18181b"
CARD_HOVER = "#1f1f23"
INPUT = "#1f1f23"
BORDER = "#2f2f35"
BORDER_HOVER = "#3f3f46"
TEXT = "#efeff1"
TEXT_SOFT = "#adadb8"
MUTED = "#adadb8"
MUTED_DIM = "#7a7a85"
ACCENT = "#ff7a1a"
ACCENT_HOVER = "#ff963f"
ACCENT_DIM = "#c85a00"
ACCENT_TEXT = "#1c0d02"  # 7,3:1 sobre o laranja (branco dava só 2,6:1)
RED = "#ff8080"
LIVE = "#eb0400"
ORANGE = "#ff7a1a"
BLUE = "#3ea6ff"
PURPLE = "#9146ff"
GREEN = "#00c48c"
STAR = "#ffd24a"
KICK = "#53fc18"
TWITCH = "#9146ff"
YOUTUBE = "#ff0033"
SURFACE2 = "#1f1f23"
SURFACE3 = "#26262c"
TEXT_DIM = "#adadb8"
TEXT_FAINT = "#7a7a85"

QSS = f"""
QWidget {{
    color: {TEXT};
    font-size: 13px;
    selection-background-color: {ACCENT};
    selection-color: #ffffff;
}}
QMainWindow, QDialog, #root {{
    background: {BG};
}}
#sidebar {{
    background: {SIDEBAR_BG};
    border-right: 1px solid {BORDER};
}}
#logoText {{
    font-size: 18px;
    font-weight: 800;
    color: {TEXT};
}}
#sectionTitle {{
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.8px;
}}
#muted, QLabel#muted {{
    color: {TEXT_DIM};
    font-size: 12px;
}}
#mutedSmall {{
    color: {TEXT_FAINT};
    font-size: 11px;
}}
#title {{
    font-size: 21px;
    font-weight: 700;
    color: {TEXT};
}}
#pageSubtitle {{
    color: {TEXT_DIM};
    font-size: 13px;
}}
#h2 {{
    font-size: 16px;
    font-weight: 700;
}}
#h3 {{
    font-size: 14px;
    font-weight: 700;
}}
#channelName {{
    font-size: 20px;
    font-weight: 800;
}}
#errorLabel {{
    color: {RED};
    font-size: 12px;
}}
#okLabel {{
    color: {GREEN};
    font-size: 12px;
}}
#linkLabel {{
    color: {BLUE};
}}
QPushButton {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 7px 13px;
    color: {TEXT};
    font-weight: 600;
}}
QPushButton:hover {{
    background: #303038;
    border-color: {BORDER_HOVER};
}}
QPushButton:pressed {{
    background: #2a2a31;
}}
QPushButton:disabled {{
    color: {MUTED_DIM};
    background: {SURFACE2};
    border-color: {BORDER};
}}
QPushButton#accentBtn {{
    background: {ACCENT};
    border: none;
    color: {ACCENT_TEXT};
    font-weight: 700;
    padding: 8px 16px;
}}
QPushButton#accentBtn:hover {{
    background: {ACCENT_HOVER};
}}
QPushButton#accentBtn:pressed {{
    background: {ACCENT_DIM};
}}
QPushButton#accentBtn:disabled {{
    background: #4a2a14;
    color: #e8c0a0;
}}
QPushButton#dangerBtn {{
    background: #3a1c20;
    border: 1px solid #5b2a30;
    color: #ffb3b3;
}}
QPushButton#dangerBtn:hover {{
    background: #4a2328;
}}
QPushButton#iconBtn {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
}}
QPushButton#iconBtn:hover {{
    background: {SURFACE3};
}}
QPushButton#iconBtn:disabled {{
    background: transparent;
}}
QPushButton#iconBtn:checked {{
    background: #3a2614;
}}
QPushButton#navBtn {{
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 6px;
    padding: 8px 10px 8px 8px;
    text-align: left;
    color: {TEXT_DIM};
    font-weight: 600;
    font-size: 14px;
}}
QPushButton#navBtn:hover {{
    background: {SURFACE2};
    color: {TEXT};
}}
QPushButton#navBtn:checked {{
    background: {SURFACE3};
    border-left: 3px solid {ACCENT};
    color: {TEXT};
}}
QPushButton#tabBtn {{
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 7px 12px;
    color: {TEXT_DIM};
    font-weight: 600;
}}
QPushButton#tabBtn:hover {{
    color: {TEXT};
    background: {SURFACE2};
}}
QPushButton#tabBtn:checked {{
    color: {TEXT};
    border-bottom: 2px solid {ACCENT};
}}
QPushButton#emoteTabBtn {{
    background: {SURFACE3};
    border: 1px solid transparent;
    border-radius: 13px;
    padding: 4px 10px;
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#emoteTabBtn:hover {{
    background: #303038;
}}
QPushButton#emoteTabBtn:checked {{
    background: #3a2614;
    border-color: {ACCENT};
    color: #ffd5b0;
}}
QPushButton#unreadBtn {{
    background: {ACCENT};
    border: none;
    border-radius: 14px;
    color: {ACCENT_TEXT};
    font-weight: 700;
    padding: 6px 14px;
}}
QPushButton#unreadBtn:hover {{
    background: {ACCENT_HOVER};
}}
QPushButton#vitrineBtn {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    border-radius: 7px;
    padding: 8px 12px;
    text-align: left;
    color: {TEXT_DIM};
    font-weight: 600;
}}
QPushButton#vitrineBtn:hover {{
    background: #303038;
    color: {TEXT};
}}
QPushButton#vitrineBtn:checked {{
    background: #3a2614;
    border-color: {ACCENT};
    color: {TEXT};
}}
QLineEdit, QPlainTextEdit, QComboBox {{
    background: {SURFACE2};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 10px;
    color: {TEXT};
    font-size: 13px;
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border-color: {ACCENT};
}}
QLineEdit:disabled, QPlainTextEdit:disabled {{
    color: {MUTED_DIM};
}}
QComboBox {{
    padding-right: 24px;
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: url("@ARROW@");
    width: 11px;
    height: 11px;
    margin-right: 7px;
}}
QComboBox QAbstractItemView {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    selection-background-color: #3a2614;
    selection-color: {TEXT};
    outline: none;
    padding: 4px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollArea > QWidget {{
    background: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #3a3a42;
    border-radius: 4px;
    min-height: 26px;
}}
QScrollBar::handle:vertical:hover {{
    background: #4a4a55;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #3a3a42;
    border-radius: 4px;
    min-width: 26px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: #3a3a42;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #ffffff;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: {ACCENT_HOVER};
}}
QSlider::sub-page:horizontal:disabled {{
    background: #4a4a55;
}}
QSlider::handle:horizontal:disabled {{
    background: #7a7a85;
}}
#card {{
    background: transparent;
    border: none;
    border-radius: 12px;
}}
#card:hover {{
    background: #17171a;
}}
QTextBrowser#messageView {{
    background: transparent;
    border: none;
    padding: 0px;
    margin: 0px;
    color: {TEXT};
}}
QWidget#thumbActionBar {{
    background: transparent;
}}
QLabel#cardTitle {{
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
    background: transparent;
}}
QLabel#cardChannel {{
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}}
QLabel#cardMeta {{
    color: {MUTED_DIM};
    font-size: 11px;
    background: transparent;
}}
QLabel#cardVerified {{
    background: transparent;
}}
QLabel#followedName {{
    font-weight: 600;
    font-size: 13px;
    background: transparent;
    color: {TEXT};
}}
QLabel#followedNameOff {{
    font-weight: 600;
    font-size: 13px;
    background: transparent;
    color: {MUTED_DIM};
}}
QLabel#followedSub {{
    color: {TEXT_DIM};
    font-size: 11px;
    background: transparent;
}}
QLabel#followedLiveDot {{
    color: {LIVE};
    font-size: 10px;
    background: transparent;
}}
QLabel#followedViewers {{
    color: {TEXT_DIM};
    font-size: 12px;
    background: transparent;
}}
QPushButton#followedChannelBtn {{
    background: #26262c;
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 2px 7px;
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#followedChannelBtn[platform="twitch"]:hover {{
    background: {TWITCH};
    border-color: {TWITCH};
    color: #ffffff;
}}
QPushButton#followedChannelBtn[platform="kick"]:hover {{
    background: {KICK};
    border-color: {KICK};
    color: #ffffff;
}}
QPushButton#followedChannelBtn[platform="youtube"]:hover {{
    background: {YOUTUBE};
    border-color: {YOUTUBE};
    color: #ffffff;
}}
QPushButton#actionBtn {{
    background: {SURFACE3};
    border: 1px solid #3f3f46;
    border-radius: 7px;
    padding: 0px;
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#actionBtn:hover {{
    background: #34343c;
    border-color: #55555f;
}}
QPushButton#actionBtn:pressed {{
    background: #2c2c34;
}}
QPushButton#actionBtn[kind="bar"] {{
    background: transparent;
    border-color: transparent;
}}
QPushButton#actionBtn[kind="bar"]:hover {{
    background: #303038;
}}
QPushButton#actionBtn[kind="bar"][active="true"] {{
    background: #3a2614;
}}
QPushButton#actionBtn[kind="bar"][active="true"]:hover {{
    background: #4a3018;
}}
QPushButton#actionBtn[kind="thumb"] {{
    background: #0e0e10;
    border-color: #7a7a85;
}}
QPushButton#actionBtn[kind="thumb"]:hover {{
    background: #303038;
}}
QPushButton#actionBtn[kind="danger"] {{
    color: {RED};
}}
QPushButton#actionBtn[kind="primary"] {{
    background: {ACCENT};
    border-color: {ACCENT};
    color: {ACCENT_TEXT};
}}
QPushButton#actionBtn[kind="primary"]:hover {{
    background: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QPushButton#actionBtn[kind="primary"]:pressed {{
    background: #e8650a;
}}
QPushButton#actionBtn:focus {{
    border-color: {ACCENT};
}}
QPushButton#actionBtn[kind="primary"]:focus {{
    border-color: #ffffff;
}}
QPushButton#actionBtn:disabled {{
    background: transparent;
    color: {MUTED_DIM};
}}
#followedRow {{
    background: transparent;
    border: none;
    border-radius: 6px;
}}
#followedRow:hover {{
    background: {SURFACE3};
}}
#followedRowActive {{
    background: {SURFACE3};
    border: none;
    border-radius: 6px;
}}
#searchRow {{
    background: {SURFACE2};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}
#searchRow:hover {{
    background: {SURFACE3};
    border-color: {BORDER_HOVER};
}}
#vodRow {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
#vodRow:hover {{
    background: {CARD_HOVER};
    border-color: {BORDER_HOVER};
}}
#vodRowCurrent {{
    background: #201812;
    border: 1px solid {ACCENT};
    border-radius: 9px;
}}
#panel {{
    background: {SURFACE2};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
#topbar {{
    background: {SIDEBAR_BG};
    border-bottom: 1px solid {BORDER};
}}
#playerBar {{
    background: {SIDEBAR_BG};
    border-top: 1px solid {BORDER};
}}
#playerFrame {{
    background: #000000;
    border: none;
}}
#placeholder {{
    background: {BG};
}}
#chatPanel {{
    background: {SIDEBAR_BG};
    border-left: 1px solid {BORDER};
}}
#composer {{
    background: {SIDEBAR_BG};
    border-top: 1px solid {BORDER};
}}
#pinnedBar {{
    background: #1d1d21;
    border-bottom: 1px solid {BORDER};
}}
#emotePanel {{
    background: {SURFACE2};
    border-top: 1px solid {BORDER};
}}
#livePill {{
    background: {LIVE};
    color: #ffffff;
    font-size: 10px;
    font-weight: 800;
    border-radius: 4px;
    padding: 2px 7px;
}}
#offlinePill {{
    background: {SURFACE3};
    color: {TEXT_DIM};
    font-size: 10px;
    font-weight: 800;
    border-radius: 4px;
    padding: 2px 7px;
}}
#modePill {{
    background: transparent;
    border: 1px solid {BORDER};
    color: {TEXT_DIM};
    font-size: 10px;
    border-radius: 9px;
    padding: 2px 7px;
}}
#toast {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 10px 18px;
    color: {TEXT};
    font-size: 13px;
    font-weight: 600;
}}
#userBox {{
    background: {SURFACE2};
    border: 1px solid {BORDER};
    border-radius: 9px;
}}
#emptyState {{
    color: {TEXT_DIM};
    font-size: 16px;
}}
QToolTip {{
    background: {SURFACE3};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 4px 7px;
}}
QMenu {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 18px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background: #3a2614;
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}

/* ---- Superfícies consistentes ---- */
#browseHost, #playerPage, #playerLeft {{
    background: {BG};
}}
#playerTopBar {{
    background: {SIDEBAR_BG};
    border-bottom: 1px solid {BORDER};
}}
#chatHub, #chatPanel {{
    background: {SIDEBAR_BG};
}}
#chatHub, #chatPanel {{
    border-left: none;
}}
QSplitter#playerSplitter::handle {{
    background: #18181b;
    border-left: 1px solid {BORDER_HOVER};
    border-right: 1px solid {BORDER};
}}
QSplitter#playerSplitter::handle:hover {{
    background: {ACCENT};
    border-color: {ACCENT};
}}
#chatHub QStackedWidget {{
    background: {SIDEBAR_BG};
}}
#browseHost QStackedWidget {{
    background: {BG};
}}

/* ---- Multiview / Player ---- */
#mvTopBar {{
    background: {SIDEBAR_BG};
}}
QPushButton#mvLayoutBtn {{
    background: {SURFACE3};
    border: 1px solid {BORDER};
    border-radius: 5px;
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 700;
    padding: 0px;
}}
QPushButton#mvLayoutBtn:hover {{
    background: #303038;
}}
QPushButton#mvLayoutBtn:checked {{
    background: #3a2614;
    border-color: {ACCENT};
    color: #ffd5b0;
}}
#slotFrame, #slotFrameSelected {{
    background: #000000;
    border: none;
    border-radius: 0px;
}}
#slotPlaceholder {{
    background: #18181b;
}}

/* ---- ChatHub (abas de chat) ---- */
#chatHub {{
    background: {SIDEBAR_BG};
    border-left: 1px solid {BORDER};
}}
#chatTabsBar {{
    background: {SIDEBAR_BG};
    border-bottom: 1px solid {BORDER};
}}
#chatTab, #chatTabActive {{
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}}

/* ---- Abas de plataforma / páginas ---- */
QPushButton#platformTabBtn {{
    background: transparent;
    border: none;
    border-bottom: 3px solid transparent;
    border-radius: 0px;
    color: #adadb8;
    font-size: 13px;
    font-weight: 700;
    padding: 10px 16px;
}}
QPushButton#platformTabBtn:hover {{
    color: #efeff1;
    background: #1f1f23;
}}
QPushButton#platformTabBtn:checked {{
    color: #ffffff;
}}
QPushButton#pillTabBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 16px;
    color: #adadb8;
    font-size: 12px;
    font-weight: 700;
    padding: 6px 14px;
}}
QPushButton#pillTabBtn:hover {{
    background: #26262c;
    color: #efeff1;
}}
QPushButton#pillTabBtn:checked {{
    background: #3a2614;
    border-color: {ACCENT};
    color: #efeff1;
}}
#horizontalScroll, #horizontalScroll > QWidget > QWidget, #horizontalScrollHost {{
    background: transparent;
    border: none;
}}
#homeChipsBar, #homeChipsScroll, #homeChipsScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QPushButton#topicChipBtn {{
    background: #26262c;
    border: 1px solid #33333a;
    border-radius: 16px;
    color: #efeff1;
    font-size: 13px;
    font-weight: 600;
    padding: 0px 14px;
}}
QPushButton#topicChipBtn:hover {{
    background: #31313a;
    border-color: #4a4a55;
}}
QPushButton#topicChipBtn:checked {{
    background: #efeff1;
    border-color: #efeff1;
    color: #0e0e10;
    font-weight: 700;
}}
#shortCard {{
    background: transparent;
    border: none;
    border-radius: 12px;
    padding: 2px;
}}
#shortCard:hover {{
    background: #17171a;
}}
QPushButton#chipBtn {{
    background: #26262c;
    border: 1px solid #2f2f35;
    border-radius: 7px;
    color: #efeff1;
    font-size: 11px;
    font-weight: 700;
    padding: 4px 10px;
}}
QPushButton#chipBtn:hover {{
    background: #303038;
    border-color: #3f3f46;
}}
QPushButton#chipBtn:checked {{
    background: #3a2614;
    border-color: {ACCENT};
    color: #ffd5b0;
}}
QPushButton#dangerChipBtn {{
    background: #2a1518;
    border: 1px solid #5b2a30;
    border-radius: 7px;
    color: #ff9b9b;
    font-size: 11px;
    font-weight: 700;
    padding: 4px 10px;
}}
QPushButton#dangerChipBtn:hover {{
    background: #3a1c20;
}}
#sectionHeader {{
    font-size: 15px;
    font-weight: 800;
    color: #efeff1;
}}
#platformHeader {{
    background: #18181b;
    border-bottom: 1px solid #2f2f35;
}}

/* ---- Sidebar (estilo TeleSpec) ---- */
QPushButton#platTabBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0px;
    color: #efeff1;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#platTabBtn:hover {{
    background: #ffffff14;
}}
QPushButton#sideSearch {{
    background: #1f1f23;
    border: 1px solid #2f2f35;
    border-radius: 8px;
    padding: 8px 10px 8px 30px;
    color: #efeff1;
}}
QPushButton#sideChannelRow {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    text-align: left;
}}
QPushButton#sideChannelRow:hover {{
    background: #1f1f23;
}}
QPushButton#sideChannelRow:checked {{
    background: #26262c;
}}
QPushButton#sideAddBtn {{
    background: #26262c;
    border: none;
    border-radius: 5px;
    color: #efeff1;
    font-size: 15px;
    font-weight: 700;
    padding: 0px;
}}
QPushButton#sideAddBtn:hover {{
    background: {ACCENT};
}}
QPushButton#sideAddBtn[platform="twitch"]:hover {{
    background: {TWITCH};
    color: #ffffff;
}}
QPushButton#sideAddBtn[platform="kick"]:hover {{
    background: {KICK};
    color: #0e0e10;
}}
QPushButton#sideAddBtn[platform="youtube"]:hover {{
    background: {YOUTUBE};
    color: #ffffff;
}}
QPushButton#nowPlayingBtn {{
    background: #26262c;
    border: 1px solid {ACCENT};
    border-radius: 8px;
    padding: 8px;
    text-align: left;
}}
QPushButton#nowPlayingBtn:hover {{
    background: #303038;
}}
#sideAvatarBtn {{
    background: transparent;
    border: none;
    border-radius: 16px;
    padding: 0px;
}}
#sideAvatarBtn:hover {{
    background: #26262c;
}}

/* ---- Pop-up de estatísticas nerds ---- */
#statsPopup {{
    background: {SIDEBAR_BG};
    border: 1px solid {BORDER_HOVER};
    border-radius: 10px;
}}
#statsPopup QLabel {{
    background: transparent;
}}
#statsPopup QScrollArea, #statsPopup QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
"""

_ARROW_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
    '<path fill="#adadb8" d="M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z"/></svg>'
)


def build_qss() -> str:
    """Monta o QSS resolvendo a seta do QComboBox para um SVG em cache."""
    arrow_path = ""
    try:
        from .config import cache_dir

        p = cache_dir() / "arrow_down.svg"
        if not p.exists() or p.read_text(encoding="utf-8") != _ARROW_SVG:
            p.write_text(_ARROW_SVG, encoding="utf-8")
        arrow_path = p.as_posix()
    except Exception:  # noqa: BLE001
        arrow_path = ""
    css = QSS
    if arrow_path:
        css = css.replace("@ARROW@", arrow_path)
    else:
        css = css.replace("@ARROW@", "")
    return css
