"""Botão padrão do LiveView: ícone de 20 px com o nome sempre visível embaixo.

Regras de uso:
- só a ação principal de cada área usa ``primary`` (laranja cheio);
- estado ligado (seguindo, chat aberto…) usa ``active``: ícone e nome em laranja;
- o nome fica visível porque poucos ícones são reconhecidos sozinhos. Só quando não há
  largura o botão vira ``compact`` (apenas ícone, com dica ao passar o mouse).
"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QIcon
from PySide6.QtWidgets import QLayout, QToolButton, QWidget

from .icons import icon, pixmap
from .theme import ACCENT, ACCENT_TEXT, MUTED_DIM, RED, TEXT, TEXT_SOFT

ICON_SIZE = 20
TILE_HEIGHT = 50
COMPACT_SIZE = 34


def tile_text_width(labels: Iterable[str]) -> int:
    font = QFont()
    font.setPixelSize(12)
    font.setWeight(QFont.DemiBold)
    fm = QFontMetrics(font)
    return max((fm.horizontalAdvance(t) for t in labels), default=0)


class TileButton(QToolButton):
    """Botão com ícone em cima e nome embaixo.

    ``labels`` lista os outros nomes que o botão pode mostrar: a largura já nasce para o
    maior deles e o layout não “pula” quando o estado muda.
    """

    def __init__(self, icon_name: str, label: str, tip: str = "", parent: QWidget | None = None, *,
                 kind: str = "", labels: Iterable[str] = (), min_width: int = 56) -> None:
        super().__init__(parent)
        self.setObjectName("tileBtn")
        self._icon_name = icon_name
        self._active = False
        self._compact = False
        self._color = ""
        self.setProperty("kind", kind)
        self.setProperty("active", False)
        self.setProperty("compact", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.full_width = max(int(min_width), tile_text_width((label, *labels)) + 14)
        self.set_compact(False, force=True)
        self.set_state(label=label, tip=tip or label)

    def set_state(self, *, icon_name: str | None = None, label: str | None = None, tip: str | None = None,
                  active: bool | None = None, color: str | None = None) -> None:
        """Atualiza ícone, nome, dica e destaque de uma só vez (None mantém o atual)."""
        if icon_name is not None:
            self._icon_name = icon_name
        if color is not None:
            self._color = color
        if label is not None:
            self.setText(label)
        if tip is not None:
            self.setToolTip(tip)
        if active is not None and bool(active) != self._active:
            self._active = bool(active)
            self.setProperty("active", self._active)
            self._repolish()
        kind = self.property("kind")
        color = self._color or (ACCENT_TEXT if kind == "primary" else RED if kind == "danger"
                                else ACCENT if self._active else TEXT)
        self.setIcon(icon(self._icon_name, color, ICON_SIZE, disabled=MUTED_DIM))
        self.setAccessibleName(self.text())
        self.setAccessibleDescription(self.toolTip())

    def set_compact(self, compact: bool, *, force: bool = False) -> None:
        compact = bool(compact)
        if compact == self._compact and not force:
            return
        self._compact = compact
        self.setToolButtonStyle(Qt.ToolButtonIconOnly if compact else Qt.ToolButtonTextUnderIcon)
        self.setFixedSize(COMPACT_SIZE if compact else self.full_width, COMPACT_SIZE if compact else TILE_HEIGHT)
        self.setProperty("compact", compact)
        self._repolish()

    @property
    def is_compact(self) -> bool:
        return self._compact

    def _repolish(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()


def nav_icon(name: str) -> QIcon:
    """Ícone do menu lateral: cinza no normal e laranja no item aberto."""
    ic = QIcon(icon(name, TEXT_SOFT, ICON_SIZE))
    selected = "heart_filled" if name == "heart" else name
    ic.addPixmap(pixmap(selected, ACCENT, ICON_SIZE), QIcon.Normal, QIcon.On)
    return ic


def refresh_button(tip: str = "Atualizar") -> TileButton:
    return TileButton("refresh", "Atualizar", tip)


def set_follow_state(btn: TileButton, following: bool, *, logged: bool, busy: bool) -> None:
    """Estado do botão Seguir, igual na Kick e na Twitch."""
    if following:
        btn.set_state(icon_name="heart_filled", label="Seguindo", active=True,
                      tip="Você segue este canal. Clique para deixar de seguir.")
        btn.setEnabled(logged and not busy)
    else:
        btn.set_state(icon_name="heart", label="Seguir", active=False,
                      tip="Seguir este canal" if logged else "Entre na sua conta para seguir canais")
        btn.setEnabled(not busy)


def fit_tiles(layout: QLayout, tiles: Iterable[TileButton], width: int) -> tuple[bool, int]:
    """Esconde os nomes se ``layout`` não couber em ``width``. Retorna (compacto?, largura mínima)."""
    shown = [t for t in tiles if not t.isHidden()]
    extra = sum(t.full_width - COMPACT_SIZE for t in shown)
    layout.invalidate()
    smallest = layout.minimumSize().width() - sum(t.width() - COMPACT_SIZE for t in shown)
    compact = smallest + extra > width
    for t in tiles:
        t.set_compact(compact)
    return compact, smallest
