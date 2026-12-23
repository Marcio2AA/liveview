"""Página "Categorias" compartilhada pela Kick e pela Twitch.

Duas visões: a grade de categorias (com busca) e as lives da categoria escolhida (com busca,
idioma e ordenação). As duas carregam a próxima página sozinhas quando a rolagem chega perto do
fim. Cada plataforma fornece só as funções de busca, num `CategorySource`.

As plataformas não têm busca de texto dentro de uma categoria; por isso o filtro de texto age
sobre as lives já carregadas e vai puxando mais páginas até encher a tela (com um limite por vez).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .cards import CardGrid, CategoryGrid, page_header
from .buttons import refresh_button
from .icons import icon
from .workers import run_async

LANGUAGES = (
    ("Todos os idiomas", ""), ("Português", "pt"), ("English", "en"), ("Español", "es"),
    ("Français", "fr"), ("Deutsch", "de"), ("Italiano", "it"), ("Polski", "pl"), ("Türkçe", "tr"),
    ("Русский", "ru"), ("العربية", "ar"), ("日本語", "ja"), ("한국어", "ko"), ("中文", "zh"),
)

PAGE_SIZE = 50
SEARCH_PAGE_SIZE = 100  # filtrando por texto, páginas maiores acham resultados mais rápido
SEARCH_PAGES = 10       # páginas puxadas sozinhas por busca antes de pedir confirmação

_COLORS = {"info": "#9a9aa5", "warn": "#ff9a1f", "error": "#ff8080"}


@dataclass(frozen=True)
class CategorySource:
    """Funções da plataforma. As paginadas devolvem {"items": [...], "cursor": str}."""

    platform_name: str
    sorts: tuple[tuple[str, str], ...]                 # (rótulo, valor da API)
    categories: Callable[[str], dict]                  # (cursor)
    search_categories: Callable[[str], list[dict]]     # (texto)
    streams: Callable[..., dict]                       # (categoria, cursor=, limit=, language=, sort=)
    to_item: Callable[[dict], dict]                    # live da API -> item de cartão


def fold_text(text: str) -> str:
    """Minúsculas e sem acentos, para comparar textos."""
    decomposed = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def matches_text(item: dict, query: str) -> bool:
    """True se todas as palavras da busca aparecem no canal, no título ou nas tags."""
    words = fold_text(query).split()
    if not words:
        return True
    haystack = fold_text(" ".join([
        str(item.get("channel") or ""), str(item.get("channel_slug") or ""),
        str(item.get("title") or ""), *(str(t) for t in item.get("tags") or []),
    ]))
    return all(w in haystack for w in words)


def _button(text: str, icon_name: str, slot: Callable) -> QPushButton:
    btn = QPushButton(text)
    btn.setIcon(icon(icon_name, "#efeff1", 16))
    btn.setIconSize(QSize(16, 16))
    btn.setCursor(Qt.PointingHandCursor)
    btn.clicked.connect(lambda _checked=False: slot())
    return btn


def _search_edit(placeholder: str, slot: Callable, delay_ms: int) -> tuple[QLineEdit, QTimer]:
    edit = QLineEdit()
    edit.setPlaceholderText(placeholder)
    edit.setClearButtonEnabled(True)
    timer = QTimer(edit)
    timer.setSingleShot(True)
    timer.setInterval(delay_ms)
    timer.timeout.connect(slot)
    edit.textChanged.connect(lambda _t: timer.start())
    edit.returnPressed.connect(lambda: timer.start(0))
    return edit, timer


def _set_status(label: QLabel, text: str, kind: str = "info") -> None:
    label.setText(text)
    label.setStyleSheet(f"color: {_COLORS[kind]}; font-size: 12px;")


class CategoriesPage(QWidget):
    playRequested = Signal(dict)
    multiRequested = Signal(dict)
    channelRequested = Signal(dict)

    def __init__(self, source: CategorySource, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.source = source
        self.loader = loader

        # categorias
        self._cat_gen = 0
        self._cat_loading = False
        self._cat_error = False
        self._cat_loaded = False
        self._cat_cursor = ""
        self._cat_query = ""
        self._cat_seen: set[str] = set()

        # lives da categoria aberta
        self._category: dict | None = None
        self._live_gen = 0
        self._live_loading = False
        self._live_error = False
        self._live_cursor = ""
        self._lives: list[dict] = []
        self._live_seen: set[str] = set()
        self._shown = 0
        self._search_budget = SEARCH_PAGES

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_categories())
        self.stack.addWidget(self._build_lives())
        lay.addWidget(self.stack, 1)

    # ======================================================================
    # Interface
    # ======================================================================
    def _build_categories(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.cat_search, self._cat_search_timer = _search_edit(
            "Procurar categoria…", self._on_category_search, 350)
        self.cat_search.setFixedWidth(240)
        self.cat_refresh = refresh_button("Atualizar a página")
        self.cat_refresh.clicked.connect(lambda _checked=False: self.reload_categories())
        head, _ = page_header("Categorias", f"Categorias mais vistas na {self.source.platform_name} agora",
                              right_widgets=[self.cat_search, self.cat_refresh])
        lay.addWidget(head)
        row = QHBoxLayout()
        self.cat_status = QLabel("")
        self.cat_status.setWordWrap(True)
        row.addWidget(self.cat_status, 1)
        self.cat_more = _button("Tentar de novo", "refresh", self._retry_categories)
        self.cat_more.setVisible(False)
        row.addWidget(self.cat_more)
        lay.addLayout(row)
        self.cat_grid = CategoryGrid(self.loader)
        self.cat_grid.categoryClicked.connect(self.open_category)
        self.cat_grid.nearEnd.connect(self._more_categories)
        lay.addWidget(self.cat_grid, 1)
        return host

    def _build_lives(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.back_btn = _button("  Categorias", "chevron_left", lambda: self.stack.setCurrentIndex(0))
        self.back_btn.setObjectName("ghostBtn")
        top.addWidget(self.back_btn)
        self.title = QLabel("Categoria")
        self.title.setStyleSheet("font-size: 18px; font-weight: 800; color: #efeff1;")
        top.addWidget(self.title, 1)
        self.live_refresh = refresh_button("Atualizar a página")
        self.live_refresh.clicked.connect(lambda _checked=False: self.reload_lives())
        top.addWidget(self.live_refresh)
        lay.addLayout(top)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.live_search, self._live_search_timer = _search_edit(
            "Procurar por canal, título ou tag…", self._on_live_search, 250)
        filters.addWidget(self.live_search, 1)
        self.language = QComboBox()
        for label, code in LANGUAGES:
            self.language.addItem(label, code)
        self.language.setToolTip("Idioma das lives")
        self.language.currentIndexChanged.connect(lambda _i: self._on_filter_changed())
        filters.addWidget(self.language)
        self.sort = QComboBox()
        for label, value in self.source.sorts:
            self.sort.addItem(label, value)
        self.sort.setToolTip("Ordem das lives")
        self.sort.currentIndexChanged.connect(lambda _i: self._on_filter_changed())
        filters.addWidget(self.sort)
        lay.addLayout(filters)

        row = QHBoxLayout()
        self.live_status = QLabel("")
        self.live_status.setWordWrap(True)
        row.addWidget(self.live_status, 1)
        self.live_more = _button("Procurar em mais lives", "search", self._continue_lives)
        self.live_more.setVisible(False)
        row.addWidget(self.live_more)
        lay.addLayout(row)
        self.live_grid = CardGrid(self.loader, show_channel_btn=True)
        self.live_grid.playRequested.connect(self.playRequested.emit)
        self.live_grid.multiRequested.connect(self.multiRequested.emit)
        self.live_grid.channelRequested.connect(self.channelRequested.emit)
        self.live_grid.nearEnd.connect(self._on_lives_near_end)
        lay.addWidget(self.live_grid, 1)
        return host

    def on_show(self) -> None:
        if not self._cat_loaded and not self._cat_loading:
            self.reload_categories()

    # ======================================================================
    # Categorias
    # ======================================================================
    def _on_category_search(self) -> None:
        query = self.cat_search.text().strip()
        if query != self._cat_query:
            self._cat_query = query
            self.reload_categories()

    def reload_categories(self) -> None:
        self._cat_gen += 1
        self._cat_loading = False
        self._cat_cursor = ""
        self._fetch_categories(first=True)

    def _more_categories(self) -> None:
        if self._cat_cursor and not self._cat_loading and not self._cat_error:
            self._fetch_categories(first=False)

    def _retry_categories(self) -> None:
        if self._cat_cursor:
            self._fetch_categories(first=False)
        else:
            self.reload_categories()

    def _fetch_categories(self, *, first: bool) -> None:
        gen, query, cursor = self._cat_gen, self._cat_query, self._cat_cursor
        self._cat_loading = True
        self._cat_error = False
        self.cat_more.setVisible(False)
        self.cat_refresh.setEnabled(False)
        _set_status(self.cat_status, f"Procurando “{query}”…" if query
                    else "Carregando categorias…" if first else "Carregando mais categorias…")

        def work() -> dict:
            if query:
                return {"items": self.source.search_categories(query), "cursor": ""}
            return self.source.categories(cursor)

        run_async(work,
                  on_done=lambda page: self._on_categories(page, gen, first),
                  on_error=lambda msg, _tb: self._on_categories_error(msg, gen))

    def _on_categories(self, page: dict, gen: int, first: bool) -> None:
        if gen != self._cat_gen:
            return
        self._cat_loading = False
        self._cat_loaded = True
        self._cat_cursor = page["cursor"]
        self.cat_refresh.setEnabled(True)
        if first:
            self._cat_seen = set()
        new = self._unseen(page["items"], self._cat_seen, "slug")
        if first:
            self.cat_grid.set_items(new, empty_text="Nenhuma categoria encontrada.")
            self.cat_grid.scroll_to_top()
        else:
            self.cat_grid.append_items(new)
        total = len(self._cat_seen)
        if not total:
            _set_status(self.cat_status, "Nenhuma categoria encontrada.", "warn")
        elif self._cat_query:
            _set_status(self.cat_status, f"{total} categoria(s) para “{self._cat_query}”")
        else:
            _set_status(self.cat_status, f"{total} categorias" + (
                " · role para ver mais" if self._cat_cursor else " · fim da lista"))
        # se a página não encheu a tela não há rolagem que peça a próxima
        if self.cat_grid.is_near_end():
            self._more_categories()

    def _on_categories_error(self, message: str, gen: int) -> None:
        if gen != self._cat_gen:
            return
        self._cat_loading = False
        self._cat_error = True
        self.cat_refresh.setEnabled(True)
        self.cat_more.setVisible(True)
        _set_status(self.cat_status, f"Não foi possível carregar as categorias: {message}", "error")

    # ======================================================================
    # Lives da categoria
    # ======================================================================
    def open_category(self, category: dict) -> None:
        self._category = category
        self.title.setText(str(category.get("name") or "Categoria"))
        self.live_search.blockSignals(True)
        self.live_search.clear()
        self.live_search.blockSignals(False)
        self._live_search_timer.stop()
        self.stack.setCurrentIndex(1)
        self._clear_lives()
        self.reload_lives()

    def _clear_lives(self) -> None:
        self._lives = []
        self._live_seen = set()
        self._shown = 0
        self.live_grid.set_items([], empty_text="Carregando lives…")

    def _on_filter_changed(self) -> None:
        if self._category is not None:
            self._clear_lives()
            self.reload_lives()

    def reload_lives(self) -> None:
        if self._category is None:
            return
        self._live_gen += 1
        self._live_loading = False
        self._live_cursor = ""
        self._search_budget = SEARCH_PAGES
        self._fetch_lives(first=True)

    def _query(self) -> str:
        return self.live_search.text().strip()

    def _on_live_search(self) -> None:
        if self._category is None:
            return
        self._search_budget = SEARCH_PAGES
        self._show_filtered()
        self._update_live_status()
        self._fill_lives()

    def _show_filtered(self) -> None:
        query = self._query()
        items = [it for it in self._lives if matches_text(it, query)]
        self._shown = len(items)
        if query:
            empty = "Nenhuma live carregada combina com a busca."
        else:
            empty = "Nenhuma live ao vivo com estes filtros agora."
        self.live_grid.set_items(items, empty_text=empty)
        self.live_grid.scroll_to_top()

    def _on_lives_near_end(self) -> None:
        self._fill_lives()

    def _continue_lives(self) -> None:
        """Botão ao lado do status: repete após erro ou estende a busca por texto."""
        self._search_budget = SEARCH_PAGES
        if self._live_error and not self._live_cursor:
            self.reload_lives()
        else:
            self._live_error = False
            self._fill_lives(force=True)

    def _fill_lives(self, *, force: bool = False) -> None:
        """Puxa a próxima página se a lista exibida está perto do fim."""
        if self._live_loading or self._live_error or not self._live_cursor:
            return
        if not force and not self.live_grid.is_near_end():
            return
        if self._query():
            if self._search_budget <= 0:
                self._update_live_status()
                return
            self._search_budget -= 1
        self._fetch_lives(first=False)

    def _fetch_lives(self, *, first: bool) -> None:
        gen, category, cursor = self._live_gen, self._category, self._live_cursor
        options = {
            "cursor": cursor, "limit": SEARCH_PAGE_SIZE if self._query() else PAGE_SIZE,
            "language": self.language.currentData() or "", "sort": self.sort.currentData() or "",
        }
        self._live_loading = True
        self._live_error = False
        self.live_refresh.setEnabled(False)
        self._update_live_status()
        run_async(lambda: self.source.streams(category, **options),
                  on_done=lambda page: self._on_lives(page, gen, first),
                  on_error=lambda msg, _tb: self._on_lives_error(msg, gen))

    def _on_lives(self, page: dict, gen: int, first: bool) -> None:
        if gen != self._live_gen:
            return
        self._live_loading = False
        self._live_cursor = page["cursor"]
        self.live_refresh.setEnabled(True)
        if first:
            self._lives = []
            self._live_seen = set()
        new = self._unseen([self.source.to_item(it) for it in page["items"]], self._live_seen, "channel_slug")
        self._lives.extend(new)
        if first:
            self._show_filtered()
        else:
            query = self._query()
            matching = [it for it in new if matches_text(it, query)]
            self._shown += len(matching)
            self.live_grid.append_items(matching)
        self._fill_lives()
        self._update_live_status()

    def _on_lives_error(self, message: str, gen: int) -> None:
        if gen != self._live_gen:
            return
        self._live_loading = False
        self._live_error = True
        self.live_refresh.setEnabled(True)
        self.live_more.setText("Tentar de novo")
        self.live_more.setVisible(True)
        if not self._lives:
            self.live_grid.set_items([], empty_text="")
        _set_status(self.live_status, f"Não foi possível carregar as lives: {message}", "error")

    def _update_live_status(self) -> None:
        if self._live_error:
            return
        query, total = self._query(), len(self._lives)
        more, loading = bool(self._live_cursor), self._live_loading
        self.live_more.setText("Procurar em mais lives")
        self.live_more.setVisible(bool(query and more and not loading and self._search_budget <= 0))
        if query:
            text = f"{self._shown} resultado(s) para “{query}” em {total} lives"
            text += " · procurando…" if loading else "" if more else " · categoria inteira verificada"
            _set_status(self.live_status, text, "info" if self._shown or loading else "warn")
        elif loading:
            _set_status(self.live_status, f"{total} lives · carregando mais…" if total else "Carregando lives…")
        elif total:
            _set_status(self.live_status, f"{total} lives" + (" · role para ver mais" if more else " · fim da lista"))
        else:
            _set_status(self.live_status, "Nenhuma live ao vivo com estes filtros agora.", "warn")

    # ======================================================================
    @staticmethod
    def _unseen(items: list[dict], seen: set[str], key: str) -> list[dict]:
        """Tira repetidos: as listas mudam de ordem entre uma página e outra."""
        out: list[dict] = []
        for it in items:
            value = str(it.get(key) or "")
            if value and value not in seen:
                seen.add(value)
                out.append(it)
        return out
