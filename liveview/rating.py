"""Controle segmentado de avaliação (curtir / não gostar) dos vídeos do YouTube.

O mesmo componente é usado no overlay do player e na página do vídeo para manter
linguagem visual, estados e acessibilidade idênticos nos dois lugares.

Decisões de UI/UX:
- like e não gostar formam um controle segmentado (escolha mutuamente exclusiva),
  no padrão de avaliação do YouTube;
- o like mostra o ícone + contagem (ou o rótulo da ação quando ainda não há contagem);
  o não gostar é só ícone, com tooltip e nome acessível, para não competir com a ação principal;
- alvo de 34 px de altura e ícones de 16 px, com estados claros de hover, pressed,
  checked, disabled e foco de teclado;
- a cor ativa é o laranja do app (ACCENT), em vez de misturar azul/vermelho/rosa;
- o texto do like não alterna "Gostar"/"Gostei" quando há contagem, evitando pulo de largura;
- o estado ocupado desabilita os dois botões sem alterar o layout.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QWidget

from .icons import icon
from .theme import ACCENT, BORDER, MUTED_DIM, SURFACE3, TEXT

_ICON_IDLE = TEXT
_ICON_DISABLED = "#6f6f7a"


def _stylesheet(variant: str) -> str:
    overlay = variant == "overlay"
    background = "rgba(14, 14, 16, 210)" if overlay else SURFACE3
    border = "rgba(255, 255, 255, 38)" if overlay else BORDER
    hover = "rgba(255, 255, 255, 28)" if overlay else "#34343c"
    pressed = "rgba(255, 255, 255, 44)" if overlay else "#2c2c34"
    checked_bg = "rgba(255, 122, 26, 48)" if overlay else "#3a2614"
    checked_hover = "rgba(255, 122, 26, 70)" if overlay else "#4a3018"
    divider = "rgba(255, 255, 255, 30)" if overlay else BORDER
    return f"""
QFrame#ratingControl {{
    background: {background};
    border: 1px solid {border};
    border-radius: 17px;
}}
QFrame#ratingDivider {{
    background: {divider};
    border: none;
}}
QPushButton#ratingLike, QPushButton#ratingDislike {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 15px;
    margin: 0px;
    padding: 0px 10px;
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#ratingLike:hover, QPushButton#ratingDislike:hover {{
    background: {hover};
}}
QPushButton#ratingLike:pressed, QPushButton#ratingDislike:pressed {{
    background: {pressed};
}}
QPushButton#ratingLike:checked, QPushButton#ratingDislike:checked {{
    background: {checked_bg};
    color: {ACCENT};
}}
QPushButton#ratingLike:checked:hover, QPushButton#ratingDislike:checked:hover {{
    background: {checked_hover};
}}
QPushButton#ratingLike:focus, QPushButton#ratingDislike:focus {{
    border: 1px solid {ACCENT};
}}
QPushButton#ratingLike:disabled, QPushButton#ratingDislike:disabled {{
    background: transparent;
    color: {MUTED_DIM};
}}
"""


class RatingControl(QFrame):
    """Par segmentado “Gostar | Não gostei” com estado controlado por ``set_state``."""

    likeRequested = Signal()
    dislikeRequested = Signal()

    HEIGHT = 34
    ICON_SIZE = 16

    def __init__(self, parent: QWidget | None = None, *, variant: str = "surface",
                 focusable: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("ratingControl")
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setStyleSheet(_stylesheet(variant))
        self._focusable = focusable
        self._count = ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)

        self.like_btn = self._make_button("ratingLike", like=True)
        self.like_btn.clicked.connect(self.likeRequested.emit)
        lay.addWidget(self.like_btn)

        self.divider = QFrame(self)
        self.divider.setObjectName("ratingDivider")
        self.divider.setFixedSize(1, 16)
        lay.addWidget(self.divider, 0, Qt.AlignVCenter)

        self.dislike_btn = self._make_button("ratingDislike", like=False)
        self.dislike_btn.clicked.connect(self.dislikeRequested.emit)
        lay.addWidget(self.dislike_btn)

    def _make_button(self, name: str, *, like: bool) -> QPushButton:
        btn = QPushButton(self)
        btn.setObjectName(name)
        btn.setCheckable(True)
        btn.setFixedHeight(self.HEIGHT - 4)
        btn.setIconSize(QSize(self.ICON_SIZE, self.ICON_SIZE))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.StrongFocus if self._focusable else Qt.NoFocus)
        if like:
            btn.setMinimumWidth(52)
        else:
            btn.setFixedWidth(38)
        return btn

    def set_state(self, liked: bool, disliked: bool, count: str = "", *, busy: bool = False) -> None:
        liked = bool(liked)
        # like e não gostar são mutuamente exclusivos: o like tem prioridade
        disliked = bool(disliked) and not liked
        count = str(count or "").strip()
        self._count = count

        idle = _ICON_DISABLED if busy else _ICON_IDLE
        for btn, active in ((self.like_btn, liked), (self.dislike_btn, disliked)):
            btn.blockSignals(True)
            btn.setChecked(active)
            btn.blockSignals(False)
            btn.setEnabled(not busy)
        self.like_btn.setIcon(icon("thumb_up_filled" if liked else "thumb_up", ACCENT if liked else idle, self.ICON_SIZE))
        self.dislike_btn.setIcon(icon("thumb_down_filled" if disliked else "thumb_down", ACCENT if disliked else idle, self.ICON_SIZE))

        # Com contagem, o like exibe só o número (rótulo curto e estável);
        # sem contagem, exibe o texto da ação.
        self.like_btn.setText(count or ("Gostei" if liked else "Gostar"))

        like_name = "Gostei" if liked else "Gostar"
        if count:
            like_name = f"{like_name} — {count} curtidas"
        self.like_btn.setAccessibleName(like_name)
        self.like_btn.setToolTip(
            ("Remover gostei" if liked else "Gostar deste vídeo") + (f" · {count} curtidas" if count else "")
        )
        self.dislike_btn.setAccessibleName("Não gostei")
        self.dislike_btn.setToolTip(
            "Remover não gostei" if disliked else "Não gostei deste vídeo"
        )
        if busy:
            self.like_btn.setAccessibleDescription("Atualizando avaliação…")
            self.dislike_btn.setAccessibleDescription("Atualizando avaliação…")
        else:
            self.like_btn.setAccessibleDescription("")
            self.dislike_btn.setAccessibleDescription("")
        self.updateGeometry()
