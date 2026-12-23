"""Botão padrão do LiveView, no formato do “Assistir”: ícone de 16 px com o nome ao lado.

Regras de uso:
- ``primary`` (laranja cheio) para Assistir e para Seguir/Inscrever-se enquanto não segue;
- depois de ligado (seguindo, salvo…) usa ``active``: fundo neutro e ícone laranja;
- ``icon_only`` na barra do player e sobre a miniatura, onde o nome fica na dica;
- listas e cabeçalhos estreitos escondem os nomes com ``fit_buttons``/``auto_fit``.
"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QIcon
from PySide6.QtWidgets import QLayout, QPushButton, QWidget

from .icons import icon, pixmap
from .theme import ACCENT, ACCENT_TEXT, MUTED_DIM, RED, TEXT, TEXT_SOFT

HEIGHT = 34
ICON_SIZE = 16          # ao lado do nome
ICON_ONLY_SIZE = 20     # sozinho
ICON_GAP = 4            # somado aos 4 px que o Qt já deixa entre ícone e texto


def label_width(labels: Iterable[str]) -> int:
    """Largura do botão para caber o maior dos nomes."""
    font = QFont()
    font.setPixelSize(13)
    font.setWeight(QFont.Bold)
    fm = QFontMetrics(font)
    return max((fm.horizontalAdvance(t) for t in labels), default=0) + ICON_SIZE + 8 + 30


class ActionButton(QPushButton):
    """Botão com ícone e nome.

    ``labels`` lista os outros nomes que o botão pode mostrar: a largura já nasce para o
    maior deles e o layout não “pula” quando o estado muda.
    """

    def __init__(self, icon_name: str, label: str, tip: str = "", parent: QWidget | None = None, *,
                 kind: str = "", labels: Iterable[str] = (), icon_only: bool = False, size: int = HEIGHT) -> None:
        super().__init__(parent)
        self.setObjectName("actionBtn")
        self._icon_name = icon_name
        self._label = label
        self._kind = kind
        self._active = False
        self._color = ""
        self._size = size
        self._icon_only = icon_only
        self.full_width = label_width((label, *labels))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self._apply_shape()
        self.set_state(tip=tip or label)

    @property
    def label(self) -> str:
        return self._label

    @property
    def is_icon_only(self) -> bool:
        return self._icon_only

    def set_state(self, *, icon_name: str | None = None, label: str | None = None, tip: str | None = None,
                  active: bool | None = None, kind: str | None = None, color: str | None = None) -> None:
        """Atualiza ícone, nome, dica e destaque de uma só vez (None mantém o atual)."""
        if icon_name is not None:
            self._icon_name = icon_name
        if color is not None:
            self._color = color
        if active is not None:
            self._active = bool(active)
        if kind is not None:
            self._kind = kind
        if tip is not None:
            self.setToolTip(tip)
        if label is not None:
            self._label = label
            self.full_width = max(self.full_width, label_width((label,)))
            self._apply_shape()
        self._refresh()

    def set_icon_only(self, icon_only: bool) -> None:
        if bool(icon_only) != self._icon_only:
            self._icon_only = bool(icon_only)
            self._apply_shape()
            self._refresh()

    def _apply_shape(self) -> None:
        self.setText("" if self._icon_only else self._label)
        self.setFixedSize(self._size if self._icon_only else self.full_width, self._size)

    def _refresh(self) -> None:
        color = self._color or (ACCENT_TEXT if self._kind == "primary" else RED if self._kind == "danger"
                                else ACCENT if self._active else TEXT)
        size, gap = (ICON_ONLY_SIZE, 0) if self._icon_only else (ICON_SIZE, ICON_GAP)
        self.setIconSize(QSize(size + gap, size))
        self.setIcon(icon(self._icon_name, color, size, disabled=MUTED_DIM, gap=gap))
        self.setAccessibleName(self._label)
        self.setAccessibleDescription(self.toolTip())
        style = {"kind": self._kind, "active": self._active, "iconOnly": self._icon_only}
        if any(self.property(k) != v for k, v in style.items()):
            for key, value in style.items():
                self.setProperty(key, value)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()


def nav_icon(name: str) -> QIcon:
    """Ícone do menu lateral: cinza no normal e laranja no item aberto."""
    ic = QIcon(icon(name, TEXT_SOFT, ICON_ONLY_SIZE))
    ic.addPixmap(pixmap(name, ACCENT, ICON_ONLY_SIZE), QIcon.Normal, QIcon.On)
    return ic


def refresh_button(tip: str = "Atualizar") -> ActionButton:
    return ActionButton("refresh", "Atualizar", tip)


def set_follow_state(btn: ActionButton, following: bool, *, logged: bool, busy: bool) -> None:
    """Estado do botão Seguir, igual na Kick e na Twitch."""
    if following:
        btn.set_state(label="Seguindo", active=True, kind="",
                      tip="Você segue este canal. Clique para deixar de seguir.")
        btn.setEnabled(logged and not busy)
    else:
        btn.set_state(label="Seguir", active=False, kind="primary",
                      tip="Seguir este canal" if logged else "Entre na sua conta para seguir canais")
        btn.setEnabled(not busy)


def fit_buttons(layout: QLayout, buttons: Iterable[ActionButton], width: int) -> bool:
    """Esconde os nomes se ``layout`` não couber em ``width``. Retorna se ficaram só os ícones."""
    shown = [b for b in buttons if not b.isHidden()]
    layout.invalidate()
    full = layout.minimumSize().width() + sum(b.full_width - b.width() for b in shown)
    for b in buttons:
        b.set_icon_only(full > width)
    return full > width


class _AutoFit(QObject):
    def __init__(self, host: QWidget, layout: QLayout, buttons: list[ActionButton], reserve: int) -> None:
        super().__init__(host)
        self._args = (host, layout, buttons, reserve)
        host.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            host, layout, buttons, reserve = self._args
            fit_buttons(layout, buttons, host.width() - reserve)
        return False


def auto_fit(host: QWidget, layout: QLayout, buttons: list[ActionButton], *, reserve: int = 180) -> None:
    """Ajusta os botões sempre que ``host`` muda de largura; ``reserve`` é o espaço do nome do canal."""
    _AutoFit(host, layout, buttons, reserve)
