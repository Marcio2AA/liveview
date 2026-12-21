"""Botão “Inscrever-se” reutilizável (player e página do vídeo do YouTube).

Decisões de UI/UX:
- ação principal em destaque (pílula clara com ícone de “+”); depois de inscrito vira
  um estado secundário discreto com sino laranja, para não competir com o vídeo;
- ao passar o mouse sobre “Inscrito”, o rótulo vira “Cancelar inscrição” com tom de
  alerta, deixando explícita a ação destrutiva antes do clique;
- a largura mínima considera o maior rótulo, então o layout não “pula” entre estados;
- estados de carregamento e envio mostram texto próprio e desabilitam o clique,
  evitando duplo envio e mantendo o feedback visível;
- foco de teclado evidente, nomes/tooltips acessíveis e alvo de 30–34 px de altura.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QPushButton, QWidget

from .icons import icon
from .theme import ACCENT, BORDER, MUTED_DIM, SURFACE2, TEXT

_FG_IDLE = "#0e0e10"
_HOVER_FG = "#ffb3b3"
_HOVER_BG = "#3a1c20"
_HOVER_BORDER = "#6b3038"
_SUB_BG = "#27272a"
_SUB_BORDER = "#3f3f46"


def _stylesheet(compact: bool) -> str:
    radius = 15 if compact else 17
    pad = 12 if compact else 14
    return f"""
QPushButton#subscribeBtn {{
    background: {TEXT};
    border: 1px solid {TEXT};
    border-radius: {radius}px;
    color: {_FG_IDLE};
    font-size: 12px;
    font-weight: 700;
    padding: 0px {pad}px;
}}
QPushButton#subscribeBtn:hover {{
    background: #ffffff;
    border-color: #ffffff;
}}
QPushButton#subscribeBtn:pressed {{
    background: #d9d9de;
    border-color: #d9d9de;
}}
QPushButton#subscribeBtn[subscribed="true"] {{
    background: {_SUB_BG};
    border: 1px solid {_SUB_BORDER};
    color: {TEXT};
}}
QPushButton#subscribeBtn[subscribed="true"]:hover {{
    background: #303038;
    border-color: {BORDER};
}}
QPushButton#subscribeBtn[subscribed="true"]:pressed {{
    background: #2a2a31;
}}
QPushButton#subscribeBtn[subscribed="true"][cancelHint="true"] {{
    background: {_HOVER_BG};
    border: 1px solid {_HOVER_BORDER};
    color: {_HOVER_FG};
}}
QPushButton#subscribeBtn[busy="true"],
QPushButton#subscribeBtn[loading="true"],
QPushButton#subscribeBtn:disabled {{
    background: {SURFACE2};
    border: 1px solid {BORDER};
    color: {MUTED_DIM};
}}
QPushButton#subscribeBtn:focus {{
    border: 2px solid {ACCENT};
    padding: 0px {pad - 1}px;
}}
"""


class SubscribeButton(QPushButton):
    """Pílula “Inscrever-se / Inscrito” com estado controlado por ``set_state``."""

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False) -> None:
        super().__init__("Inscrever-se", parent)
        self._compact = bool(compact)
        self._subscribed = False
        self._logged = True
        self._busy = False
        self._loading = False
        self._available = True
        self._hover = False
        self._channel = ""

        self.setObjectName("subscribeBtn")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(30 if self._compact else 34)
        self.setIconSize(QSize(14 if self._compact else 15, 14 if self._compact else 15))
        self.setStyleSheet(_stylesheet(self._compact))
        self.setProperty("subscribed", False)
        self.setProperty("cancelHint", False)
        self.setProperty("busy", False)
        self.setProperty("loading", False)
        self._compute_min_width()
        self._refresh()

    # ------------------------------------------------------------------ API
    def set_state(self, subscribed: bool = False, *, logged: bool = True,
                  busy: bool = False, loading: bool = False,
                  enabled: bool = True, channel: str = "") -> None:
        """Atualiza todos os estados visuais do botão de uma só vez."""
        subscribed = bool(subscribed)
        changed = subscribed != self._subscribed
        self._subscribed = subscribed
        self._logged = bool(logged)
        self._busy = bool(busy)
        self._loading = bool(loading)
        self._available = bool(enabled)
        self._channel = str(channel or "").strip()
        if changed:
            # recém-inscrito: mantém "Inscrito" até o mouse sair e voltar,
            # evitando que o botão vire "Cancelar" debaixo do cursor
            self._hover = False
        self.blockSignals(True)
        self.setChecked(subscribed)
        self.blockSignals(False)
        self._refresh()

    # --------------------------------------------------------------- interno
    def _compute_min_width(self) -> None:
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        fm = QFontMetrics(font)
        labels = ("Inscrever-se", "Inscrito", "Cancelar inscrição", "Inscrevendo…",
                  "Cancelando…", "Carregando…")
        text_w = max(fm.horizontalAdvance(t) for t in labels)
        pad = 12 if self._compact else 14
        icon_w = 14 if self._compact else 15
        self.setMinimumWidth(text_w + icon_w + 8 + pad * 2 + 2)

    def _repolish(self) -> None:
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _set_hover(self, hover: bool) -> None:
        hover = bool(hover)
        if hover == self._hover:
            return
        self._hover = hover
        if self._subscribed and not self._busy and not self._loading and self._available:
            self._refresh()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._set_hover(False)
        super().leaveEvent(event)

    def _refresh(self) -> None:
        subscribed = self._subscribed
        busy = self._busy
        loading = self._loading
        active = self._available and not loading and not busy
        cancel_hint = bool(subscribed and active and self._hover)
        channel = self._channel
        where = f" em {channel}" if channel else ""

        if loading:
            text = "Carregando…"
        elif busy:
            text = "Inscrevendo…" if subscribed else "Cancelando…"
        elif cancel_hint:
            text = "Cancelar inscrição"
        elif subscribed:
            text = "Inscrito"
        else:
            text = "Inscrever-se"

        size = 14 if self._compact else 15
        if loading or busy:
            ic = icon("refresh", MUTED_DIM, size)
        elif subscribed:
            ic = icon("notifications_off" if cancel_hint else "notifications_active",
                      _HOVER_FG if cancel_hint else ACCENT, size)
        else:
            ic = icon("plus", _FG_IDLE, size)

        if loading:
            tip = "Verificando se você já é inscrito" + where + "…"
            acc = "Carregando inscrição"
        elif busy:
            tip = "Atualizando inscrição" + where + "…"
            acc = "Atualizando inscrição"
        elif subscribed:
            tip = (f"Cancelar inscrição{where}" if cancel_hint else
                   (f"Inscrito{where} — clique para cancelar a inscrição" if self._logged else
                    f"Inscrito{where} — entre na sua conta para gerenciar"))
            acc = f"Inscrito{where} — clique para cancelar inscrição"
        elif not self._logged:
            tip = (f"Entre na sua conta Google para se inscrever{where}" if where else
                   "Entre na sua conta Google para se inscrever")
            acc = "Inscrever-se (requer login)"
        else:
            tip = f"Inscrever-se{where}"
            acc = f"Inscrever-se{where}"

        old = (self.text(), self.property("subscribed"), self.property("cancelHint"),
               self.property("busy"), self.property("loading"), self.isEnabled())
        new = (text, subscribed, cancel_hint, busy, loading, active)

        self.blockSignals(True)
        self.setChecked(subscribed)
        self.setText(text)
        self.setIcon(ic)
        self.setEnabled(active)
        self.blockSignals(False)

        self.setToolTip(tip)
        self.setAccessibleName(acc)
        self.setAccessibleDescription("Atualizando inscrição…" if (busy or loading) else "")

        if old != new:
            self.setProperty("subscribed", subscribed)
            self.setProperty("cancelHint", cancel_hint)
            self.setProperty("busy", busy)
            self.setProperty("loading", loading)
            self._repolish()
