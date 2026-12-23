"""Botão “Inscrever-se” reutilizável (player e página do vídeo do YouTube).

Decisões de UI/UX:
- mesmo botão do resto do app (ícone com nome embaixo); no topo do player usa a forma
  ``compact``, com o nome ao lado; o sino é contorno antes e laranja cheio depois de inscrito;
- ao passar o mouse sobre “Inscrito”, o rótulo vira “Cancelar inscrição” com tom de
  alerta, deixando explícita a ação destrutiva antes do clique;
- a largura mínima considera o maior rótulo, então o layout não “pula” entre estados;
- estados de carregamento e envio mostram texto próprio e desabilitam o clique,
  evitando duplo envio e mantendo o feedback visível;
- foco de teclado evidente, nomes/tooltips acessíveis e alvo de 30–50 px de altura.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton, QWidget

from .buttons import TILE_HEIGHT, tile_text_width
from .icons import icon
from .theme import ACCENT, MUTED_DIM, SURFACE2, TEXT

_HOVER_FG = "#ffb3b3"
_HOVER_BG = "#3a1c20"
_HOVER_BORDER = "#6b3038"
_SUB_BG = "#27272a"
_SUB_BORDER = "#3f3f46"


def _stylesheet(compact: bool) -> str:
    """Compacto: ícone ao lado do nome, com fundo. Normal: ícone com o nome embaixo."""
    bg, border = (_SUB_BG, _SUB_BORDER) if compact else ("transparent", "transparent")
    padding = "0px 8px" if compact else "5px 0px 3px 0px"
    return f"""
QToolButton#subscribeBtn {{
    background: {bg};
    border: 1px solid {border};
    border-radius: {7 if compact else 8}px;
    color: {TEXT};
    font-size: 12px;
    font-weight: 600;
    padding: {padding};
}}
QToolButton#subscribeBtn:hover {{
    background: #303038;
}}
QToolButton#subscribeBtn:pressed {{
    background: #2a2a31;
}}
QToolButton#subscribeBtn[subscribed="true"] {{
    color: #ffb066;
}}
QToolButton#subscribeBtn[subscribed="true"][cancelHint="true"] {{
    background: {_HOVER_BG};
    border: 1px solid {_HOVER_BORDER};
    color: {_HOVER_FG};
}}
QToolButton#subscribeBtn[busy="true"],
QToolButton#subscribeBtn[loading="true"],
QToolButton#subscribeBtn:disabled {{
    background: {SURFACE2 if compact else "transparent"};
    color: {MUTED_DIM};
}}
QToolButton#subscribeBtn:focus {{
    border: 1px solid {ACCENT};
}}
"""


class SubscribeButton(QToolButton):
    """Pílula “Inscrever-se / Inscrito” com estado controlado por ``set_state``."""

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False) -> None:
        super().__init__(parent)
        self.setText("Inscrever-se")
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
        self._icon_px = 16 if self._compact else 20
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if self._compact else Qt.ToolButtonTextUnderIcon)
        self.setFixedHeight(30 if self._compact else TILE_HEIGHT)
        self.setIconSize(QSize(self._icon_px, self._icon_px))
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
        text_w = tile_text_width(("Inscrever-se", "Inscrito", "Cancelar inscrição", "Inscrevendo…",
                                  "Cancelando…", "Carregando…"))
        self.setMinimumWidth(text_w + (self._icon_px + 8 + 20 if self._compact else 14))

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

        size = self._icon_px
        if loading or busy:
            ic = icon("refresh", MUTED_DIM, size)
        elif subscribed:
            ic = icon("notifications_off" if cancel_hint else "notifications_filled",
                      _HOVER_FG if cancel_hint else ACCENT, size)
        else:
            ic = icon("notifications", TEXT, size)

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
