"""Emotes/emojis do Kick: normalização, seletor (picker) e botões com imagens."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .api import emote_url
from .emote_providers import provider_order, provider_title
from .icons import icon
from .widgets import ClickableFrame


@dataclass
class Emote:
    id: str
    name: str
    url: str
    section: str  # "emoji" | "global" | "channel" | "unicode" | "7tv" | "bttv" | "ffz"
    subscribers_only: bool = False
    insert_text: str = ""  # texto inserido no compositor (vazio = token do Kick)
    match_text: bool = False  # código externo reconhecido no texto da mensagem
    animated: bool = False
    provider: str = ""

    @property
    def token(self) -> str:
        if self.insert_text:
            return self.insert_text
        return f"[emote:{self.id}:{self.name}]"


# Emojis Unicode clássicos (inseridos como texto; o Kick e o Qt renderizam coloridos)
_UNICODE_EMOJIS = (
    "😀 😃 😄 😁 😆 😅 😂 🤣 😊 😇 🙂 🙃 😉 😌 😍 🥰 😘 😗 😙 😚 😋 😛 😝 😜 🤪 🤨 🧐 🤓 😎 🥸 🤩 🥳 😏 😒 😞 😔 😟 😕 🙁 ☹️ 😣 😖 😫 😩 "
    "🥺 😢 😭 😤 😠 😡 🤬 🤯 😳 🥵 🥶 😱 😨 😰 😥 😓 🤗 🤔 🤭 🤫 🤥 😶 😐 😑 😬 🙄 😯 😦 😧 😮 😲 🥱 😴 🤤 😪 😵 🤐 🥴 🤢 🤮 🤧 😷 🤒 🤕 🤠 😈 👿 👻 💀 👽 🤖 💩 "
    "👍 👎 👊 ✊ 🤛 👏 🙌 👐 🤲 🤝 🙏 ✌️ 🤞 🤟 🤘 👌 🤌 👈 👉 👆 👇 ☝️ ✋ 🤚 🖐️ 🖖 💪 🦾 🖕 👋 🤙 💅 💯 🔥 ⭐ ✨ ⚡ 💥 💫 💦 💨 🎉 🎊 🎁 🏆 🥇 🎯 ❤️ 🧡 💛 💚 💙 💜 🖤 🤍 🤎 💔 ❣️ 💕 💞 💓 💗 💖 💘 💝 "
    "👀 👁️ 🧠 🗣️ 👑 💎 💰 💸 🪙 🎮 🕹️ 🎧 🎵 🎶 📢 📣 💬 💭 ✅ ❌ ❓ ❗ ⚠️ 🚀 🛑 ⏰ ⏳ 🕐 ☕ 🍕 🍔 🍟 🌭 🍿 🧂 🥤 🍺 🍻 🥂 🍷 🍸 🎂 🍪 🍫 🍬 🍭 🍎 🍌 🍇 🍓 🍒 🥑 🌶️ "
    "🌹 🌸 🌻 🌈 ☀️ 🌙 ⭐ 🌍 🌊 🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🙈 🙉 🙊 🐔 🐧 🐦 🦅 🦆 🦉 🦄 🐝 🦋 🐌 🐞 🐢 🐍 🐙 🦑 🦀 🐬 🐳 🐟 🦈"
)

_SECTION_TITLES = {
    "emoji": "Emojis", "global": "Globais", "channel": "Canal",
    "7tv": "7TV", "bttv": "BTTV", "ffz": "FFZ", "unicode": "Unicode",
}
_SECTION_ORDER = {
    "emoji": 0, "global": 1, "channel": 2,
    "7tv": 3, "bttv": 4, "ffz": 5, "unicode": 9,
}
_PAGE_SIZE = 240  # botões renderizados por vez em abas com muitos emotes


def unicode_emotes() -> list[Emote]:
    return [Emote(id=ch, name=ch, url="", section="unicode") for ch in _UNICODE_EMOJIS.split() if ch]


def external_extras(externals) -> dict[str, tuple[str, list[Emote]]]:
    """Agrupa emotes externos (7TV/BTTV/FFZ) em ``extras`` para o EmotesPanel."""
    grouped: dict[str, list[Emote]] = {}
    for ext in externals or ():
        code = str(getattr(ext, "code", "") or getattr(ext, "name", "") or "").strip()
        url = str(getattr(ext, "url", "") or "")
        if not code or not url:
            continue
        provider = str(getattr(ext, "provider", "") or getattr(ext, "section", "") or "externo").lower()
        grouped.setdefault(provider, []).append(Emote(
            id=code,
            name=code,
            url=url,
            section=provider,
            insert_text=f"{code}",
            match_text=True,
            animated=bool(getattr(ext, "animated", False)),
            provider=provider,
        ))
    ordered = sorted(grouped.items(), key=lambda kv: (provider_order(kv[0]), kv[0]))
    return {key: (provider_title(key), items) for key, items in ordered}


def external_sections(externals) -> list[dict]:
    """Seções prontas (formato do EmotesPanel) para os emotes externos."""
    extras = external_extras(externals)
    return [{"key": key, "title": title, "emotes": items} for key, (title, items) in extras.items()]


def external_map_from_sections(sections) -> dict[str, Emote]:
    """Extrai ``{código: Emote}`` dos emotes externos presentes nas seções do seletor."""
    out: dict[str, Emote] = {}
    for sec in sections or []:
        if not isinstance(sec, dict):
            continue
        for e in sec.get("emotes") or []:
            if getattr(e, "match_text", False) and getattr(e, "url", ""):
                out[e.name] = e
    return out


def build_emote_sections(global_items: list[Emote], channel_items: list[Emote],
                         channel_title: str = "Canal", *, include_unicode: bool = True,
                         extras: dict[str, tuple[str, list[Emote]]] | None = None) -> list[dict]:
    """Monta seções para o EmotesPanel a partir de listas de Emote já prontas.

    Usado por Twitch/YouTube (em que o emote é inserido como texto/emoji, não
    como token do Kick). `extras` permite seções adicionais {key: (título, emotes)}.
    """
    sections: list[dict] = []
    if global_items:
        sections.append({"key": "global", "title": _SECTION_TITLES["global"], "emotes": list(global_items)})
    for key, (title, items) in (extras or {}).items():
        if items:
            sections.append({"key": key, "title": title, "emotes": list(items)})
    if channel_items:
        sections.append({"key": "channel", "title": channel_title or "Canal", "emotes": list(channel_items)})
    if include_unicode:
        sections.append({"key": "unicode", "title": _SECTION_TITLES["unicode"], "emotes": unicode_emotes()})
    return sections


def normalize_emote_sections(raw) -> list[dict]:
    """Normaliza a resposta de /emotes/{slug} em seções: Emojis, Globais, Canal.

    A resposta é uma lista com: [objeto do canal (com 'emotes'), {name:'Global'...}, {name:'Emojis'...}].
    """
    raw_sections: list[dict] = []
    if isinstance(raw, dict):
        if isinstance(raw.get("sections"), list):
            raw_sections = [s for s in raw["sections"] if isinstance(s, dict)]
        elif isinstance(raw.get("emotes"), list):
            raw_sections = [raw]
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("sections"), list):
                raw_sections.extend(s for s in item["sections"] if isinstance(s, dict))
            else:
                raw_sections.append(item)

    keys_order = ("emoji", "global", "channel")
    buckets: dict[str, list[Emote]] = {k: [] for k in keys_order}
    titles: dict[str, str] = {}
    for sec in raw_sections:
        name = str(sec.get("name") or "").strip()
        sid = str(sec.get("id") or "").strip()
        low_name, low_id = name.lower(), sid.lower()
        if low_name in ("emojis", "emoji") or low_id in ("emoji", "emojis"):
            key = "emoji"
        elif low_name == "global" or low_id == "global":
            key = "global"
        elif isinstance(sec.get("emotes"), list):
            key = "channel"
            title = sec.get("display_name") or sec.get("name") or "Canal"
            if isinstance(title, str) and title.strip() and title.strip().lower() not in ("emojis", "global"):
                titles[key] = title.strip()
        else:
            continue
        raw_emotes = sec.get("emotes")
        if not isinstance(raw_emotes, list):
            continue
        for e in raw_emotes:
            if not isinstance(e, dict):
                continue
            eid = e.get("id")
            ename = e.get("name")
            if eid is None or not ename:
                continue
            buckets[key].append(Emote(
                id=str(eid),
                name=str(ename),
                url=emote_url(eid),
                section=key,
                subscribers_only=bool(e.get("subscribers_only")),
            ))

    result: list[dict] = []
    seen_ids: set[str] = set()
    for key in keys_order:
        uniq: list[Emote] = []
        for e in buckets[key]:
            if e.id in seen_ids:
                continue
            seen_ids.add(e.id)
            uniq.append(e)
        if uniq:
            result.append({
                "key": key,
                "title": titles.get(key) or _SECTION_TITLES[key],
                "emotes": uniq,
            })
    return result


class EmoteButton(ClickableFrame):
    """Botão do seletor: imagem (ou emoji Unicode) + nome."""

    picked = Signal(object)

    def __init__(self, emote: Emote, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.emote = emote
        self._loader = loader
        self.setFixedSize(66, 72)
        self.setObjectName("emoteBtn")
        self.setStyleSheet("#emoteBtn { border-radius: 8px; background: transparent; } #emoteBtn:hover { background: #26262c; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 5, 3, 3)
        lay.setSpacing(2)
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.icon_label.setFixedHeight(38)
        self.icon_label.setStyleSheet("background: transparent;")
        lay.addWidget(self.icon_label)
        self.name_label = QLabel()
        self.name_label.setAlignment(Qt.AlignCenter)
        self.name_label.setFixedHeight(18)
        self.name_label.setStyleSheet("color: #9aa3b2; font-size: 10px; background: transparent;")
        fm = self.name_label.fontMetrics()
        self.name_label.setText(fm.elidedText(emote.name, Qt.ElideRight, 60))
        lay.addWidget(self.name_label)
        tip = emote.name
        if emote.section not in ("unicode",):
            tip = f"{emote.name}  ·  :{emote.name}:"
        if emote.subscribers_only:
            tip += "  (apenas inscritos)"
        self.setToolTip(tip)
        if emote.section == "unicode":
            self.icon_label.setStyleSheet("background: transparent; font-size: 26px;")
            self.icon_label.setText(emote.name)
            self.name_label.setText("")
        else:
            img = loader.get(emote.url) if loader is not None else None
            if img is not None:
                self._set_image(img)
            elif loader is not None:
                loader.loaded.connect(self._on_loaded)
            self.clicked.connect(self._emit_picked)

    def _emit_picked(self) -> None:
        self.picked.emit(self.emote)

    def _set_image(self, image: QImage) -> None:
        pix = QPixmap.fromImage(image)
        if not pix.isNull():
            pix = pix.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.icon_label.setPixmap(pix)

    def _on_loaded(self, url: str, image: QImage) -> None:
        if url == self.emote.url:
            self._set_image(image)


class EmotesPanel(QWidget):
    """Seletor de emotes/emojis com abas (Emojis, Globais, Canal, Unicode) e busca."""

    emotePicked = Signal(object)
    closeRequested = Signal()

    def __init__(self, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.loader = loader
        self.setObjectName("emotePanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(300)
        self._sections: list[dict] = []
        self._current = "emoji"
        self._query = ""
        self._columns = 0
        self._grid_widget: QWidget | None = None
        self._shown_limit: dict[str, int] = {}
        self._message = ""
        self._dirty = False  # grade por montar (o painel está oculto)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 8, 8)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar emoji ou emote…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search)
        top.addWidget(self.search_edit, 1)
        close_btn = QPushButton()
        close_btn.setObjectName("iconBtn")
        close_btn.setIcon(icon("close", "#9a9aa5", 16))
        close_btn.setIconSize(QSize(16, 16))
        close_btn.setFixedSize(30, 30)
        close_btn.setToolTip("Fechar emotes")
        close_btn.clicked.connect(self.closeRequested.emit)
        top.addWidget(close_btn)
        root.addLayout(top)

        self._tabs_wrap = QWidget()
        self._tabs_layout = QHBoxLayout(self._tabs_wrap)
        self._tabs_layout.setContentsMargins(0, 0, 0, 0)
        self._tabs_layout.setSpacing(4)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self._tab_buttons: dict[str, QPushButton] = {}
        root.addWidget(self._tabs_wrap)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_host = QWidget()
        self._host_layout = QVBoxLayout(self._scroll_host)
        self._host_layout.setContentsMargins(0, 0, 4, 0)
        self._host_layout.setSpacing(0)
        self._scroll_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.scroll.setWidget(self._scroll_host)
        root.addWidget(self.scroll, 1)

        # estado inicial: apenas Unicode (antes de carregar os emotes do canal)
        self._set_sections_data([])

    # -- dados -------------------------------------------------------------
    def set_loading(self, channel_name: str = "") -> None:
        txt = "Carregando emotes…"
        if channel_name:
            txt = f"Carregando emotes de {channel_name}…"
        self._set_sections_data([], extra_message=txt)

    def set_sections(self, server_sections: list[dict]) -> None:
        self._set_sections_data(server_sections)

    def _set_sections_data(self, server_sections: list[dict], extra_message: str = "") -> None:
        sections = [dict(s) for s in server_sections if s.get("emotes")]
        sections.append({"key": "unicode", "title": _SECTION_TITLES["unicode"], "emotes": unicode_emotes()})
        sections.sort(key=lambda s: _SECTION_ORDER.get(s["key"], 9))
        self._sections = sections
        self._message = extra_message
        keys = [s["key"] for s in sections]
        if self._current not in keys:
            self._current = "emoji" if "emoji" in keys else keys[0]
        elif self._current == "unicode":
            # Assim que os emotes do Kick chegam, sai da aba Unicode (que é só o estado inicial)
            for k in ("emoji", "global", "channel"):
                if k in keys:
                    self._current = k
                    break
        self._rebuild_tabs()
        self._rebuild_grid()

    def _rebuild_tabs(self) -> None:
        for btn in self._tab_buttons.values():
            self._tab_group.removeButton(btn)
            btn.setParent(None)
            btn.deleteLater()
        self._tab_buttons = {}
        for sec in self._sections:
            key = sec["key"]
            btn = QPushButton(f"{sec['title']} ({len(sec['emotes'])})")
            btn.setObjectName("emoteTabBtn")
            btn.setCheckable(True)
            btn.setChecked(key == self._current)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=key: self._select_tab(k))
            self._tab_group.addButton(btn)
            self._tabs_layout.addWidget(btn)
            self._tab_buttons[key] = btn
        self._tabs_layout.addStretch(1)

    def _select_tab(self, key: str) -> None:
        self._current = key
        for k, btn in self._tab_buttons.items():
            btn.setChecked(k == key)
        if self._query:
            self.search_edit.clear()  # dispara _on_search
        else:
            self._rebuild_grid()

    def _on_search(self, text: str) -> None:
        self._query = (text or "").strip().lower()
        self._rebuild_grid()

    # -- grade -------------------------------------------------------------
    def _columns_for_width(self) -> int:
        w = max(200, self.width() - 30)
        return max(3, w // 68)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cols = self._columns_for_width()
        if cols != self._columns:
            self._columns = cols
            self._rebuild_grid()

    def _clear_grid(self) -> None:
        if self._grid_widget is not None:
            self._grid_widget.setParent(None)
            self._grid_widget.deleteLater()
            self._grid_widget = None

    def _show_more(self, key: str) -> None:
        self._shown_limit[key] = self._shown_limit.get(key, _PAGE_SIZE) + _PAGE_SIZE
        self._rebuild_grid()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._dirty:
            self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        cols = self._columns_for_width()
        self._columns = cols
        self._clear_grid()
        # São centenas de widgets: montá-los com o painel fechado travava a interface por
        # segundos ao abrir o chat, com o vídeo já tocando por trás do "Carregando…".
        self._dirty = not self.isVisible()
        if self._dirty:
            return
        extra_message = self._message
        host = QWidget()
        vbox = QVBoxLayout(host)
        vbox.setContentsMargins(0, 2, 0, 2)
        vbox.setSpacing(6)

        query = self._query
        emotes: list[Emote] = []
        total_emotes = 0
        current_key = self._current
        if query:
            for sec in self._sections:
                for e in sec["emotes"]:
                    hay = e.name.lower()
                    if e.section == "unicode":
                        if query in e.name:
                            emotes.append(e)
                    elif query in hay or hay in query:
                        emotes.append(e)
            if not emotes:
                msg = QLabel(f'Nenhum emote encontrado para "{self._query}".')
                msg.setObjectName("muted")
                msg.setAlignment(Qt.AlignCenter)
                msg.setStyleSheet("padding: 24px;")
                vbox.addWidget(msg)
        else:
            for sec in self._sections:
                if sec["key"] == self._current:
                    emotes = list(sec["emotes"])
                    total_emotes = len(emotes)
                    break
            if extra_message and (not emotes or self._current != "unicode"):
                note = QLabel(extra_message)
                note.setObjectName("muted")
                note.setWordWrap(True)
                note.setAlignment(Qt.AlignCenter)
                note.setStyleSheet("padding: 8px;")
                vbox.addWidget(note)
            if total_emotes > _PAGE_SIZE:
                limit = max(_PAGE_SIZE, self._shown_limit.get(current_key, _PAGE_SIZE))
                self._shown_limit[current_key] = limit
                emotes = emotes[:limit]

        if emotes:
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(4)
            grid.setVerticalSpacing(4)
            grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            for idx, emote in enumerate(emotes):
                btn = EmoteButton(emote, self.loader)
                btn.picked.connect(self.emotePicked.emit)
                grid.addWidget(btn, idx // cols, idx % cols)
            vbox.addLayout(grid)
        if not query and total_emotes > len(emotes):
            remaining = total_emotes - len(emotes)
            more = QPushButton(f"Mostrar mais ({remaining} restantes)")
            more.setObjectName("emoteTabBtn")
            more.setCursor(Qt.PointingHandCursor)
            more.clicked.connect(lambda _checked=False, k=current_key: self._show_more(k))
            vbox.addWidget(more)
        vbox.addStretch(1)
        self._grid_widget = host
        self._host_layout.addWidget(host)
