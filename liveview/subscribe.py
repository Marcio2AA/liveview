"""Botão “Inscrever-se” do YouTube (player, página do vídeo e página do canal).

- laranja cheio enquanto não inscrito; depois fica neutro, com o sino laranja;
- com o mouse sobre “Inscrito”, vira “Cancelar” em tom de alerta, deixando a ação
  destrutiva clara antes do clique;
- carregamento e envio têm texto próprio e desabilitam o clique, evitando duplo envio;
- a largura considera o maior rótulo, então o layout não “pula” entre estados.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from .buttons import ActionButton


class SubscribeButton(ActionButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        self._subscribed = False
        self._logged = True
        self._busy = False
        self._loading = False
        self._available = True
        self._hover = False
        self._channel = ""
        super().__init__("notifications", "Inscrever-se", parent=parent,
                         labels=("Inscrito", "Cancelar", "Inscrevendo…", "Cancelando…", "Carregando…"))
        self.setCheckable(True)
        self._sync()

    def set_subscription(self, subscribed: bool = False, *, logged: bool = True, busy: bool = False,
                         loading: bool = False, enabled: bool = True, channel: str = "") -> None:
        """Atualiza todos os estados visuais do botão de uma só vez."""
        subscribed = bool(subscribed)
        if subscribed != self._subscribed:
            # recém-inscrito: mantém "Inscrito" até o mouse sair e voltar,
            # evitando que o botão vire "Cancelar" debaixo do cursor
            self._hover = False
        self._subscribed = subscribed
        self._logged = bool(logged)
        self._busy = bool(busy)
        self._loading = bool(loading)
        self._available = bool(enabled)
        self._channel = str(channel or "").strip()
        self._sync()

    def _set_hover(self, hover: bool) -> None:
        if bool(hover) != self._hover:
            self._hover = bool(hover)
            self._sync()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._set_hover(False)
        super().leaveEvent(event)

    def nextCheckState(self) -> None:  # noqa: N802
        """O clique não marca o botão sozinho: quem decide é ``set_subscription``."""

    def _sync(self) -> None:
        subscribed = self._subscribed
        where = f" em {self._channel}" if self._channel else ""
        idle = self._available and not self._loading and not self._busy
        cancel = subscribed and idle and self._hover
        if self._loading:
            label, tip = "Carregando…", f"Verificando se você já é inscrito{where}…"
        elif self._busy:
            label, tip = ("Inscrevendo…" if subscribed else "Cancelando…"), f"Atualizando inscrição{where}…"
        elif subscribed:
            label = "Cancelar" if cancel else "Inscrito"
            tip = (f"Inscrito{where} — clique para cancelar a inscrição" if self._logged
                   else f"Inscrito{where} — entre na sua conta para gerenciar")
        else:
            label = "Inscrever-se"
            tip = f"Inscrever-se{where}" if self._logged else f"Entre na sua conta Google para se inscrever{where}"
        self.setChecked(subscribed)
        self.setEnabled(idle)
        self.set_state(
            icon_name="refresh" if self._loading or self._busy else "notifications_off" if cancel else "notifications",
            label=label, tip=tip, active=subscribed,
            kind="danger" if cancel else "primary" if idle and not subscribed else "",
        )
        if label == "Inscrever-se" and not self._logged:
            self.setAccessibleName("Inscrever-se (requer login)")
