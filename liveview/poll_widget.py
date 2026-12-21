"""Cartão de enquete do chat (UI) — usado pelo ``ChatPanel``.

Decisões de UI/UX:
- a enquete fica **acima do compositor**, no contexto do chat, sem roubar o foco de quem digita;
- pergunta completa sempre visível (sem truncar), contexto discreto (autor • tempo) e contagem de votos;
- cada opção é um botão de largura total (alvo ≥ 34 px) com **barra de resultado** que só aparece depois
  que há votos; percentual em fonte tabular (largura fixa) para o layout não "pular" ao atualizar;
- estados claros: aguardando login (CTA "Entrar para votar"), enviando (spinner, opções desabilitadas),
  voto registrado (✓ na opção, realce), erro inline com "Tentar de novo" e enquete encerrada
  (resultado final em destaque, sem ação);
- o voto é otimista: a opção marca na hora e reverte com aviso se o YouTube recusar;
- botão "Ocultar" discreto (4 em 5 usuários ignoram a enquete; quem ignora não quer vê-la para sempre);
- teclado: Tab/Espaço/Enter votam; rótulos acessíveis com a pergunta e o percentual.
"""

from __future__ import annotations

import html

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .polls import poll_subtitle

ACCENT = "#ff7a1a"
ACCENT_SOFT = "#3a2614"
BORDER = "#2f2f35"
TEXT = "#efeff1"
TEXT_SOFT = "#adadb8"
MUTED = "#7a7a85"
GREEN = "#00c48c"
WARN = "#ff9a1f"
RED = "#ff8080"

_CARD_QSS = f"""
#pollCard {{
    background: #1c1c21;
    border: 1px solid {BORDER};
    border-top: 2px solid {ACCENT};
    border-radius: 0px;
}}
#pollKicker {{ color: {ACCENT}; font-size: 10px; font-weight: 800; letter-spacing: 0.8px; }}
#pollHideBtn {{
    background: transparent; border: none; padding: 2px 4px; margin: 0px;
    color: {MUTED}; font-size: 11px; font-weight: 600;
}}
#pollHideBtn:hover {{ color: {TEXT}; }}
#pollQuestion {{ color: {TEXT}; font-size: 13px; font-weight: 700; }}
#pollMeta {{ color: {MUTED}; font-size: 11px; }}
#pollStatus {{ color: {TEXT_SOFT}; font-size: 11px; }}
#pollError {{ color: {RED}; font-size: 11px; }}
#pollRetryBtn {{
    background: transparent; border: 1px solid #5b2a30; border-radius: 6px;
    padding: 2px 8px; color: {RED}; font-size: 11px; font-weight: 700;
}}
#pollRetryBtn:hover {{ background: #3a1c20; }}
#pollHint {{ color: {MUTED}; font-size: 11px; }}
"""

_CHOICE_QSS = f"""
QPushButton#pollChoice {{
    background: #24242a;
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 0px 10px;
    text-align: left;
    color: {TEXT};
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#pollChoice:hover {{ background: #2c2c34; border-color: #3f3f46; }}
QPushButton#pollChoice:pressed {{ background: #26262c; }}
QPushButton#pollChoice:focus {{ border: 1px solid {ACCENT}; }}
QPushButton#pollChoice:disabled {{ color: {TEXT_SOFT}; }}
QPushButton#pollChoice:checked {{
    background: {ACCENT_SOFT};
    border: 1px solid {ACCENT};
    color: #ffffff;
    font-weight: 800;
}}
"""


class _ChoiceButton(QPushButton):
    """Botão de opção com barra de resultado (desenhada em ``paintEvent``, atrás do conteúdo).

    O conteúdo é um par ``QLabel`` HTML + percentual em ``QLabel`` de largura fixa (fonte tabular):
    emotes/imagens das opções aparecem de verdade e o percentual não "pula" quando muda.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pollChoice")
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(_CHOICE_QSS)
        self._ratio = 0.0
        self._show_bar = False
        self._closed = False
        self._selected = False
        self._clicking = False   # ignora o toggle automático durante o clique do usuário
        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 5, 9, 5)
        lay.setSpacing(8)
        self.label = QLabel("")
        self.label.setTextFormat(Qt.RichText)
        self.label.setTextInteractionFlags(Qt.NoTextInteraction)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet("background: transparent; font-size: 12px; font-weight: 700; color: #efeff1;")
        self.label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.label.setWordWrap(False)
        lay.addWidget(self.label, 1)
        self.pct = QLabel("")
        self.pct.setTextInteractionFlags(Qt.NoTextInteraction)
        self.pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pct.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pct.setStyleSheet("background: transparent; font-size: 12px; font-weight: 700; color: #cfcfd6;")
        font = self.pct.font()
        font.setStyleHint(font.StyleHint.Monospace)
        self.pct.setFont(font)
        self.pct.setMinimumWidth(40)
        lay.addWidget(self.pct, 0)
        self.check = QLabel("")
        self.check.setTextInteractionFlags(Qt.NoTextInteraction)
        self.check.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.check.setFixedWidth(14)
        self.check.setAlignment(Qt.AlignCenter)
        self.check.setStyleSheet(f"background: transparent; color: {ACCENT}; font-size: 13px; font-weight: 800;")
        lay.addWidget(self.check, 0)

    def nextCheckState(self) -> None:  # noqa: N802
        # o estado marcado é controlado pelo modelo (set_content), não pelo toggle do Qt
        if self._clicking:
            return
        super().nextCheckState()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._clicking = True
        try:
            super().mousePressEvent(event)
        finally:
            self._clicking = False

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._clicking = True
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._clicking = False

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Space, Qt.Key_Select):
            # Espaço ativa o botão sem alternar o check (o modelo decide)
            self._clicking = True
            try:
                self.click()
            finally:
                self._clicking = False
            event.accept()
            return
        super().keyPressEvent(event)

    def set_content(self, label_html: str, *, percent: int | None, selected: bool, show_bar: bool,
                    ratio: float, closed: bool) -> None:
        self._ratio = max(0.0, min(1.0, float(ratio or 0.0)))
        self._show_bar = bool(show_bar)
        self._closed = bool(closed)
        self._selected = bool(selected)
        self.label.setText(label_html)
        self.pct.setText(f"{int(percent)}%" if (show_bar and percent is not None) else "")
        self.check.setText("✓" if selected else "")
        self.check.setVisible(selected)
        self.setChecked(selected)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        try:
            from PySide6.QtCore import QRectF
            from PySide6.QtGui import QColor, QPainter

            if self._show_bar and self._ratio > 0:
                p = QPainter(self)
                p.setRenderHint(QPainter.Antialiasing, True)
                w = max(0.0, self.width() * self._ratio)
                rect = QRectF(1, 1, max(0.0, w - 2), max(0.0, self.height() - 2))
                if self._selected:
                    fill = QColor(255, 122, 26, 96)
                elif self._closed:
                    fill = QColor(255, 255, 255, 44)
                else:
                    fill = QColor(255, 255, 255, 28)
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(rect, 7, 7)
                p.end()
        except Exception:  # noqa: BLE001
            pass
        super().paintEvent(event)


class PollCard(QFrame):
    """Cartão da enquete ativa. Emite ``voteRequested(poll_id, índice)`` e ``dismissed(poll_id)``."""

    voteRequested = Signal(str, int)
    dismissed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pollCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(_CARD_QSS)
        self._poll: dict | None = None
        self._logged_in = True
        self._vote_pending = False
        self._error = ""

        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(90)
        self._spinner_timer.timeout.connect(self._tick_spinner)
        self._spinner_frames = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(11, 8, 9, 9)
        root.setSpacing(6)

        # cabeçalho: rótulo + ocultar
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.kicker = QLabel("ENQUETE")
        self.kicker.setObjectName("pollKicker")
        top.addWidget(self.kicker, 0)
        self.meta = QLabel("")
        self.meta.setObjectName("pollMeta")
        self.meta.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top.addWidget(self.meta, 1)
        self.hide_btn = QPushButton("Ocultar")
        self.hide_btn.setObjectName("pollHideBtn")
        self.hide_btn.setCursor(Qt.PointingHandCursor)
        self.hide_btn.setFocusPolicy(Qt.TabFocus)
        self.hide_btn.setToolTip("Ocultar enquetes desta live (elas aparecem de novo na próxima live)")
        self.hide_btn.setAccessibleName("Ocultar enquete")
        self.hide_btn.clicked.connect(self._on_hide)
        top.addWidget(self.hide_btn, 0)
        root.addLayout(top)

        # pergunta completa (com quebra de linha; nunca truncada)
        self.question = QLabel("")
        self.question.setObjectName("pollQuestion")
        self.question.setTextFormat(Qt.RichText)
        self.question.setWordWrap(True)
        self.question.setTextInteractionFlags(Qt.NoTextInteraction)
        self.question.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        root.addWidget(self.question)

        # opções
        self.choices_box = QVBoxLayout()
        self.choices_box.setContentsMargins(0, 0, 0, 0)
        self.choices_box.setSpacing(5)
        root.addLayout(self.choices_box)
        self._choice_btns: list[_ChoiceButton] = []

        # linha de estado/erro
        self.status_row = QHBoxLayout()
        self.status_row.setContentsMargins(0, 0, 0, 0)
        self.status_row.setSpacing(6)
        self.status = QLabel("")
        self.status.setObjectName("pollStatus")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.NoTextInteraction)
        self.status.setStyleSheet("background: transparent;")
        self.status_row.addWidget(self.status, 1)
        self.retry_btn = QPushButton("Tentar de novo")
        self.retry_btn.setObjectName("pollRetryBtn")
        self.retry_btn.setCursor(Qt.PointingHandCursor)
        self.retry_btn.setVisible(False)
        self.retry_btn.clicked.connect(self._on_retry)
        self.status_row.addWidget(self.retry_btn, 0)
        self.login_btn = QPushButton("Entrar para votar")
        self.login_btn.setObjectName("pollRetryBtn")
        self.login_btn.setStyleSheet(
            f"QPushButton {{ background: {ACCENT}; border: none; border-radius: 6px; padding: 3px 10px;"
            " color: #ffffff; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: #ff963f; }"
        )
        self.login_btn.setCursor(Qt.PointingHandCursor)
        self.login_btn.setVisible(False)
        self.login_btn.clicked.connect(self._on_login)
        self.status_row.addWidget(self.login_btn, 0)
        root.addLayout(self.status_row)
        self._last_failed_index: int | None = None
        self._login_cb = None
        self._choices_sig: list | None = None
        self.setVisible(False)

    # -- API -----------------------------------------------------------------
    def set_login_callback(self, cb) -> None:
        self._login_cb = cb

    def current_poll(self) -> dict | None:
        return self._poll

    def set_logged_in(self, logged: bool) -> None:
        self._logged_in = bool(logged)
        if self._poll is not None:
            self._render()

    def set_poll(self, poll: dict | None, *, error: str | None = None, clear_error: bool = False) -> None:
        """Atualiza o cartão com o modelo normalizado (``liveview.polls``). ``None`` oculta.

        ``error=None`` preserva o erro atual (uma atualização de votos não apaga o aviso de
        falha do voto); ``clear_error=True`` limpa; ``error="..."`` mostra a mensagem.
        """
        if not poll or not poll.get("id"):
            self.clear()
            return
        self._poll = dict(poll)
        self._vote_pending = bool(poll.get("vote_pending"))
        self._logged_in = bool(poll.get("logged_in", self._logged_in))
        if error:
            self._error = error
        elif clear_error or (error == "" and not self._vote_pending):
            self._error = ""
        self._render()

    def set_error(self, message: str) -> None:
        self._error = str(message or "")
        self._render()

    def set_vote_pending(self, pending: bool) -> None:
        self._vote_pending = bool(pending)
        self._render()

    def clear(self) -> None:
        self._poll = None
        self._error = ""
        self._vote_pending = False
        self._spinner_timer.stop()
        self.setVisible(False)

    # -- render --------------------------------------------------------------
    def _render(self) -> None:
        poll = self._poll
        if not poll:
            self.setVisible(False)
            return
        closed = bool(poll.get("closed"))
        self.kicker.setText("RESULTADO" if closed else "ENQUETE")
        sub = poll_subtitle(poll)
        total = int(poll.get("total_votes") or 0)
        if total <= 0:
            votes_txt = "sem votos ainda"
        else:
            votes_txt = f"{total} voto{'s' if total != 1 else ''}"
        meta_bits = [b for b in (sub, votes_txt) if b]
        self.meta.setText(" · ".join(meta_bits))
        self.meta.setToolTip(str(poll.get("meta_text") or ""))
        q_html = str(poll.get("question_html") or html.escape(str(poll.get("question") or "")))
        self.question.setText(q_html)
        self.question.setAccessibleName("Pergunta da enquete: " + str(poll.get("question") or ""))

        choices = list(poll.get("choices") or [])
        any_selected = any(bool(c.get("selected")) for c in choices)
        show_bar = closed or any_selected or total > 0
        enabled = not closed and not self._vote_pending and self._logged_in
        # recria os botões somente quando as opções mudam
        sig = [(int(c.get("index") or 0), str(c.get("text") or ""), str(c.get("html") or "")) for c in choices]
        if self._choices_sig != sig:
            self._choices_sig = sig
            while self.choices_box.count():
                item = self.choices_box.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
            self._choice_btns = []
            for ch in choices:
                btn = _ChoiceButton(self)
                idx = int(ch.get("index") or 0)
                # `clicked` dispara depois do toggle automático do botão checkável: o estado visual
                # é SEMPRE redesenhado a partir do modelo (via `set_poll` do painel), nunca pelo toggle.
                btn.setAutoExclusive(False)
                btn.clicked.connect(lambda _c=False, b=btn, i=idx: self._on_click(i, b))
                self.choices_box.addWidget(btn)
                self._choice_btns.append(btn)

        for btn, ch in zip(self._choice_btns, choices):
            idx = int(ch.get("index") or 0)
            selected = bool(ch.get("selected"))
            pct = int(ch.get("percent") or 0)
            ratio = float(ch.get("ratio") or (pct / 100.0))
            label = str(ch.get("html") or html.escape(str(ch.get("text") or "")))
            btn.set_content(label, percent=pct, selected=selected, show_bar=show_bar, ratio=ratio, closed=closed)
            btn.setEnabled(enabled)
            btn.setProperty("result", show_bar)
            btn.setProperty("selected", selected)
            state = []
            if selected:
                state.append("sua escolha")
            if show_bar:
                state.append(f"{pct} por cento")
            btn.setAccessibleName(f"{ch.get('text') or ''}" + (f" — {', '.join(state)}" if state else ""))
            btn.setToolTip("")
            btn.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)

        # linha de estado
        self.retry_btn.setVisible(False)
        self.login_btn.setVisible(False)
        if closed:
            self.status.setText("Enquete encerrada — resultado final." if show_bar else "Enquete encerrada.")
            self.status.setObjectName("pollStatus")
        elif self._error:
            self.status.setText(self._error)
            self.status.setObjectName("pollError")
            self.retry_btn.setVisible(self._last_failed_index is not None and self._logged_in)
        elif not self._logged_in:
            self.status.setText("Entre na sua conta do YouTube para votar.")
            self.status.setObjectName("pollStatus")
            self.login_btn.setVisible(True)
        elif self._vote_pending:
            self.status.setText("Registrando seu voto…")
            self.status.setObjectName("pollStatus")
        elif any_selected:
            self.status.setText("Você votou — o resultado atualiza sozinho.")
            self.status.setObjectName("pollStatus")
        else:
            self.status.setText("Escolha uma opção para votar")
            self.status.setObjectName("pollHint")
        self.status.setStyleSheet("")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        if self._vote_pending:
            if not self._spinner_timer.isActive():
                self._spinner_frames = 0
                self._spinner_timer.start()
        else:
            self._spinner_timer.stop()
        self.setVisible(True)

    def _tick_spinner(self) -> None:
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        self._spinner_frames = (self._spinner_frames + 1) % len(frames)
        self.status.setText(f"{frames[self._spinner_frames]} Registrando seu voto…")

    # -- interação -----------------------------------------------------------
    def _on_click(self, index: int, btn: "_ChoiceButton | None" = None) -> None:
        poll = self._poll
        if btn is not None:
            # desfaz o toggle automático do QPushButton: quem manda no visual é o modelo
            selected = next((bool(c.get("selected")) for c in (poll or {}).get("choices") or []
                             if int(c.get("index") or 0) == index), False)
            btn.setChecked(selected)
            btn.check.setText("✓" if selected else "")
            btn.check.setVisible(selected)
        if not poll or poll.get("closed") or self._vote_pending:
            return
        if not self._logged_in:
            self._on_login()
            return
        if any(int(c.get("index") or 0) == index and c.get("selected") for c in poll.get("choices") or []):
            return  # já é a escolha atual
        self._error = ""
        self._last_failed_index = index
        self.voteRequested.emit(str(poll.get("id") or ""), int(index))

    def _on_retry(self) -> None:
        if self._last_failed_index is None or not self._poll:
            return
        self._error = ""
        self._last_failed_index = None
        self.voteRequested.emit(str(self._poll.get("id") or ""), int(self._last_failed_index))

    def _on_login(self) -> None:
        cb = self._login_cb
        if callable(cb):
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def _on_hide(self) -> None:
        poll = self._poll
        if not poll:
            return
        self.dismissed.emit(str(poll.get("id") or ""))
        self.clear()
