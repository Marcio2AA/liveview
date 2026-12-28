"""Diálogo de login genérico do LiveView (Kick, Twitch, YouTube).

Fluxo recomendado (leve, sem embutir navegador): o app abre o site no navegador
de verdade do usuário e lê os cookies de sessão direto do banco de cookies
desse navegador (Firefox/Zen/LibreWolf, Chrome/Chromium/Brave/Edge, GNOME Web…),
enquanto ele navega. Cada sessão encontrada é validada pela plataforma em
segundo plano e aparece numa lista; a janela só fecha quando o usuário clica na
conta que quer usar, e então entrega `(credentials, account)`.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .browsers import access_hints, all_profiles, is_unreadable, monitored_summary, retry_access
from .icons import icon
from .platforms.base import LoginCandidate, LoginSpec
from .theme import ACCENT_TEXT, build_qss
from .widgets import AvatarWidget, ClickableFrame, ElidedLabel
from .workers import run_async


class _ChoiceRow(ClickableFrame):
    """Linha da lista de contas (quando há mais de uma conta válida)."""

    def __init__(self, candidate: LoginCandidate, account: dict, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self.account = account
        self.setObjectName("searchRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(64)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(11)
        avatar = AvatarWidget(40)
        name = str(candidate.label or account.get("username") or "Conta")
        avatar.set_avatar(candidate.avatar or account.get("avatar") or "", name, loader)
        lay.addWidget(avatar)
        col = QVBoxLayout()
        col.setSpacing(1)
        top = ElidedLabel(name)
        top.setStyleSheet("font-size: 13px; font-weight: 700; color: #efeff1;")
        col.addWidget(top)
        sub_bits = []
        if candidate.sublabel:
            sub_bits.append(str(candidate.sublabel))
        acc_user = str(account.get("username") or "")
        if acc_user and acc_user.lower() not in name.lower():
            sub_bits.append(f"canal: {acc_user}")
        sub = ElidedLabel(" · ".join(sub_bits))
        sub.setObjectName("mutedSmall")
        col.addWidget(sub)
        lay.addLayout(col, 1)
        pick = QLabel("Usar esta conta →")
        pick.setStyleSheet("color: #ff7a1a; font-weight: 700; font-size: 12px;")
        lay.addWidget(pick)


class LoginDialog(QDialog):
    """Janela de login genérica guiada por um `LoginSpec`."""

    authenticated = Signal(str, object, object)  # platform, credentials(dict), account(dict)

    def __init__(self, spec: LoginSpec, parent: QWidget | None = None, *, notice: str = "", loader=None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.loader = loader
        self._finished = False
        self._validating = False
        self._validating_key = ""
        self._tried: set[str] = set()
        self._adiados: dict[str, int] = {}  # falhas de rede por candidato: os outros passam na frente
        self._procurando = False
        self._procura_de_novo = False
        self._processed: set[str] = set()   # candidatos (perfis) já expandidos com sucesso
        self._valid: "dict[str, tuple[LoginCandidate, dict]]" = {}
        self._retry_after = 0.0
        self._summary: list[tuple[str, int]] | None = None
        self._choices_sig: tuple | None = None
        self._browser_filter: tuple[str, str] | None = None   # (navegador, perfil) escolhido, ou None = todos

        name = spec.platform_name or spec.platform.title()
        site = spec.site_label or (QUrl(spec.login_url).host() if spec.login_url else name)
        self._site = site
        self.setWindowTitle(f"Entrar no {name} — LiveView")
        self.setModal(True)
        self.resize(800, 640)
        self.setStyleSheet(build_qss())

        self._poll = QTimer(self)
        self._poll.setInterval(1500)
        self._poll.timeout.connect(self._check_candidates)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        self.notice_label = QLabel(notice or "")
        self.notice_label.setObjectName("errorLabel")
        self.notice_label.setWordWrap(True)
        self.notice_label.setVisible(bool(notice))
        root.addWidget(self.notice_label)

        intro = QLabel(spec.intro or (
            f"Entre na sua conta {name} pelo seu navegador de sempre. O LiveView detecta a sessão "
            "automaticamente — sem embutir outro navegador."
        ))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        root.addWidget(intro)

        self.status = QLabel("")
        self.status.setObjectName("mutedSmall")
        self.status.setWordWrap(True)
        self._set_status(f"Procurando sessões do {site} nos seus navegadores…")
        root.addWidget(self.status)

        system_page = QWidget()
        sp = QVBoxLayout(system_page)
        sp.setContentsMargins(0, 4, 0, 0)
        sp.setSpacing(10)

        card = QFrame()
        card.setObjectName("panel")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(10)
        steps_text = spec.steps_html or (
            "<div style='line-height:150%'>"
            "<b>Como entrar (leva menos de 1 minuto):</b><br>"
            f"<b>1.</b> Clique em <b>Abrir {site} no navegador</b> — abre no seu navegador padrão "
            "(Firefox, Zen, Chrome, Brave, Edge…), onde o login funciona normalmente.<br>"
            f"<b>2.</b> Entre na sua conta {name} e conclua o login.<br>"
            "<b>3.</b> Volte para esta janela: assim que o login terminar, a conta aparece na lista abaixo. "
            "Clique nela para conectar. Pode deixar o navegador aberto."
            "</div>"
        )
        steps = QLabel(steps_text)
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.RichText)
        steps.setStyleSheet("font-size: 13px; color: #dcdce0;")
        cl.addWidget(steps)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.open_btn = QPushButton(f"Abrir {site} no navegador")
        self.open_btn.setObjectName("accentBtn")
        self.open_btn.setIcon(icon("external", ACCENT_TEXT, 16))
        self.open_btn.setIconSize(QSize(16, 16))
        self.open_btn.setMinimumHeight(38)
        self.open_btn.setCursor(Qt.PointingHandCursor)
        self.open_btn.clicked.connect(self._open_browser)
        btn_row.addWidget(self.open_btn)

        self.check_btn = QPushButton("Já fiz login — verificar agora")
        self.check_btn.setIcon(icon("refresh", "#efeff1", 16))
        self.check_btn.setIconSize(QSize(16, 16))
        self.check_btn.setMinimumHeight(38)
        self.check_btn.setCursor(Qt.PointingHandCursor)
        self.check_btn.clicked.connect(lambda: self._check_candidates(force=True))
        btn_row.addWidget(self.check_btn)
        btn_row.addStretch(1)
        cl.addLayout(btn_row)

        # Escolha manual do navegador: por padrão olhamos todos, mas o usuário pode
        # apontar exatamente de qual navegador/perfil ler a sessão.
        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        pick_label = QLabel("Ler a sessão de:")
        pick_label.setObjectName("mutedSmall")
        pick_row.addWidget(pick_label)
        self.browser_combo = QComboBox()
        self.browser_combo.setMinimumHeight(34)
        self.browser_combo.setCursor(Qt.PointingHandCursor)
        self.browser_combo.setToolTip("Escolha um navegador instalado, ou deixe em “Todos”.")
        self._fill_browser_combo()
        self.browser_combo.currentIndexChanged.connect(self._on_browser_picked)
        pick_row.addWidget(self.browser_combo, 1)
        cl.addLayout(pick_row)

        self.browser_hint = QLabel("")
        self.browser_hint.setObjectName("mutedSmall")
        self.browser_hint.setWordWrap(True)
        cl.addWidget(self.browser_hint)
        sp.addWidget(card)

        # lista de escolha de conta (quando a plataforma tem várias contas válidas)
        self.choice_frame = QFrame()
        self.choice_frame.setObjectName("panel")
        chl = QVBoxLayout(self.choice_frame)
        chl.setContentsMargins(14, 12, 14, 12)
        chl.setSpacing(6)
        self.choice_title = QLabel(spec.choice_title or "Escolha a conta que deseja usar")
        self.choice_title.setObjectName("sectionHeader")
        chl.addWidget(self.choice_title)
        self.choice_subtitle = QLabel(spec.choice_subtitle or "")
        self.choice_subtitle.setWordWrap(True)
        self.choice_subtitle.setObjectName("mutedSmall")
        self.choice_subtitle.setVisible(bool(spec.choice_subtitle))
        chl.addWidget(self.choice_subtitle)
        self.choice_scroll = QScrollArea()
        self.choice_scroll.setWidgetResizable(True)
        self.choice_scroll.setFrameShape(QFrame.NoFrame)
        self.choice_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.choice_scroll.setMaximumHeight(210)
        self.choice_host = QWidget()
        self.choice_rows_layout = QVBoxLayout(self.choice_host)
        self.choice_rows_layout.setContentsMargins(0, 2, 4, 2)
        self.choice_rows_layout.setSpacing(6)
        self.choice_rows_layout.addStretch(1)
        self.choice_scroll.setWidget(self.choice_host)
        chl.addWidget(self.choice_scroll)
        self.choice_frame.setVisible(False)
        sp.addWidget(self.choice_frame)

        why = QLabel(
            "Por que assim funciona? O que as plataformas bloqueiam é o navegador interno de apps "
            "(fingerprint de app). A sessão do seu navegador de verdade é a mesma que o site usa; "
            "o LiveView só lê os cookies do perfil (cópia temporária do banco de cookies, sem alterar "
            "nada) e guarda a sessão protegida no seu computador."
        )
        why.setWordWrap(True)
        why.setObjectName("mutedSmall")
        sp.addWidget(why)
        self.why_label = why
        sp.addStretch(1)
        root.addWidget(system_page, 1)

        # ---- rodapé ----------------------------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addStretch(1)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(cancel_btn)
        root.addLayout(bottom)

        self._poll.start()
        QTimer.singleShot(120, self._check_candidates)

    # ------------------------------------------------------------------ UI
    def _set_status(self, text: str, tone: str = "muted", *, sticky: bool = False) -> None:
        colors = {"muted": "#9a9aa5", "ok": "#ff7a1a", "warn": "#ff9a1f", "error": "#ff8080"}
        self.status.setStyleSheet(f"color: {colors.get(tone, '#9a9aa5')}; font-size: 12px;")
        self.status.setText(text)
        self._sticky_status = sticky

    def _fill_browser_combo(self) -> None:
        """Navegadores com perfil neste computador; o perfil só aparece no nome quando há mais de um."""
        try:
            found = list(dict.fromkeys((p.browser, p.profile) for p in all_profiles()))
        except Exception:  # noqa: BLE001
            found = []
        names = [browser for browser, _profile in found]
        self.browser_combo.addItem("Todos os navegadores", None)
        for browser, profile in sorted(found, key=lambda bp: (bp[0].lower(), bp[1].lower())):
            label = f"{browser} · {profile}" if names.count(browser) > 1 else browser
            self.browser_combo.addItem(label, (browser, profile))

    def _on_browser_picked(self, index: int) -> None:
        data = self.browser_combo.itemData(index)
        self._browser_filter = tuple(data) if data else None
        # recomeça a busca só com o navegador escolhido (inclui sessões recusadas antes)
        retry_access()
        self._tried.clear()
        self._processed.clear()
        self._valid.clear()
        self._retry_after = 0.0
        self._sticky_status = False
        self._rebuild_choices()
        self._check_candidates(force=True)

    def _matches_browser(self, cand: LoginCandidate) -> bool:
        return self._browser_filter is None or (cand.browser, cand.profile) == self._browser_filter

    def _update_browser_hint(self) -> None:
        if self._summary is None:
            try:
                self._summary = monitored_summary()
            except Exception:  # noqa: BLE001
                self._summary = []
        if self._summary:
            names = ", ".join(f"{name} ({n} perfil{'s' if n > 1 else ''})" for name, n in self._summary)
            text = f"Navegadores monitorados: {names}."
        else:
            text = (
                "Não encontrei perfis de Firefox/Zen/LibreWolf/Chrome/Chromium/Brave/Edge "
                "neste computador. Instale um deles e entre na sua conta por lá."
            )
        extra = self._access_hint_text()
        if extra:
            text = f"{text} {extra}"
        self.browser_hint.setText(text)

    def _access_hint_text(self) -> str:
        """Orientação específica quando a leitura do cookie esbarra em proteção do SO."""
        try:
            hints = access_hints()
        except Exception:  # noqa: BLE001
            return ""
        parts: list[str] = []
        if "windows-appbound" in hints:
            parts.append(
                "O Chrome/Edge/Brave recentes protegem os cookies (App-Bound); se a sessão não "
                "for detectada, entre pelo Firefox ou pelo Zen."
            )
        if "safari-locked" in hints:
            parts.append(
                "Encontrei cookies do Safari, mas falta Acesso Total ao Disco: libere o LiveView "
                "em Ajustes do Sistema → Privacidade e Segurança → Acesso Total ao Disco, ou "
                "entre por outro navegador."
            )
        if "macos-keychain" in hints:
            parts.append(
                "O macOS pediu a senha do Keychain para liberar os cookies do Chrome: autorize o "
                "pedido (clique em “Sempre Permitir”) e tente de novo."
            )
        return " ".join(parts)

    # ------------------------------------------------- navegador do sistema
    def _open_browser(self) -> None:
        url = self.spec.login_url
        if not url and self.spec.platform == "kick":
            url = "https://kick.com/login"
        QDesktopServices.openUrl(QUrl(url))
        self._set_status(
            f"Navegador aberto em {self._site}. Entre na sua conta e volte para esta janela — "
            "a sessão é detectada automaticamente em alguns segundos.",
            "muted",
        )
        self._retry_after = 0.0
        QTimer.singleShot(800, self._check_candidates)

    def _check_candidates(self, force: bool = False) -> None:
        if self._finished:
            return
        self._update_browser_hint()
        if self._validating:
            return
        if not force and time.monotonic() < self._retry_after:
            return
        if self._procurando:
            self._procura_de_novo = self._procura_de_novo or force
            return
        self._procurando = True

        # o chaveiro do sistema pode demorar a responder: a janela não espera por ele
        def achou(cands) -> None:
            self._procurando = False
            de_novo, self._procura_de_novo = self._procura_de_novo, False
            if de_novo:
                self._check_candidates(force=True)
            else:
                self._usa_candidatos([c for c in cands or [] if self._matches_browser(c)])

        run_async(self.spec.candidates, on_done=achou, on_error=lambda *_a: achou([]))

    def _usa_candidatos(self, cands: list[LoginCandidate]) -> None:
        if self._finished or self._validating:
            return
        pending = [
            c for c in cands
            if c.key not in self._tried and c.key not in self._processed and c.key not in self._valid
        ]
        pending.sort(key=lambda c: self._adiados.get(c.key, 0))
        if pending:
            self._rebuild_choices()
            self._validate(pending[0])
            return
        if self._valid:
            # nunca entra sozinho: fechar a janela sem um clique parecia defeito e impedia trocar de conta
            self._rebuild_choices()
            n = len(self._valid)
            found = "1 conta encontrada" if n == 1 else f"{n} contas encontradas"
            self._set_status(
                f"{found} no navegador. Clique abaixo na conta que o LiveView deve usar.",
                "ok",
            )
            return
        # nenhum candidato novo
        if getattr(self, "_sticky_status", False) and not force:
            return
        if cands and not pending:
            names = ", ".join(sorted({c.label for c in cands}))
            self._set_status(
                f"A sessão encontrada ({names}) não é mais aceita pelo {self.spec.platform_name} "
                "(expirou ou foi encerrada). Entre novamente pelo seu navegador — a sessão nova é "
                "capturada sozinha.",
                "warn", sticky=True,
            )
        elif not cands and self._browser_filter is not None:
            browser, profile = self._browser_filter
            if is_unreadable(browser, profile):
                self._set_status(
                    f"O {browser} tem cookies do {self._site}, mas o sistema não deixou o LiveView lê-los. "
                    "Entre na conta por outro navegador e escolha-o na lista.", "warn")
            else:
                self._set_status(
                    f"Nenhuma sessão do {self._site} no {browser}. Abra o {self._site} nele, entre na sua "
                    "conta e volte para cá — estou monitorando.")
        elif not cands:
            self._set_status(
                f"Nenhuma sessão do {self._site} encontrada ainda. Clique em “Abrir {self._site} no "
                "navegador” e faça login — estou monitorando.",
                "muted",
            )

    # ---------------------------------------------------------- validação
    def _set_busy(self, busy: bool) -> None:
        self.open_btn.setEnabled(not busy)
        self.check_btn.setEnabled(not busy)

    def _validate(self, cand: LoginCandidate) -> None:
        if self._finished or not cand:
            return
        if self._validating:
            return
        self._validating = True
        self._validating_key = cand.key
        self._set_busy(True)
        where = cand.label or "navegador"
        if cand.browser and cand.browser != cand.label:
            where = f"{cand.label} ({cand.browser})"
        self._set_status(f"Sessão encontrada ({where}). Validando sua conta no {self.spec.platform_name}…")
        creds = dict(cand.credentials or {})

        def done(result) -> None:
            self._validating = False
            self._validating_key = ""
            self._set_busy(False)
            if self._finished:
                return
            if not self._matches_browser(cand):          # o usuário trocou de navegador no meio
                QTimer.singleShot(0, self._check_candidates)
                return
            pairs: list[tuple[dict, dict]] = []
            if isinstance(result, list):
                for item in result:
                    if (isinstance(item, (tuple, list)) and len(item) == 2
                            and isinstance(item[1], dict) and item[1]):
                        pairs.append((dict(item[0] or {}), item[1]))
            elif isinstance(result, dict) and result:
                pairs.append((creds, result))
            if pairs:
                # registra cada conta como uma escolha da lista
                for i, (creds_i, account_i) in enumerate(pairs):
                    base_key = str(account_i.get("unique_key") or account_i.get("username") or account_i.get("handle") or cand.key)
                    key = f"{self.spec.platform}:{base_key}"
                    if key in self._valid:
                        # mesma conta em outro perfil ou com sessão renovada: fica a mais recente
                        if (cand.last_used or 0) <= (self._valid[key][0].last_used or 0):
                            continue
                        del self._valid[key]
                    if self._valid and any(k.startswith(f"{self.spec.platform}:{base_key}") for k in self._valid):
                        key = f"{key}#{cand.key[:6]}:{i}"
                    display = str(account_i.get("account_label") or account_i.get("name") or account_i.get("username") or cand.label)
                    sub_parts = []
                    if cand.browser:
                        sub_parts.append(cand.browser)
                    if account_i.get("account_sublabel"):
                        sub_parts.append(str(account_i.get("account_sublabel")))
                    sublabel = " · ".join(sub_parts) or cand.sublabel
                    sub_cand = LoginCandidate(
                        key=key, label=display, sublabel=sublabel, browser=cand.browser,
                        profile=cand.profile, last_used=cand.last_used, credentials=creds_i,
                        avatar=str(account_i.get("avatar") or cand.avatar or ""),
                    )
                    self._valid[key] = (sub_cand, account_i)
                self._processed.add(cand.key)
                self._rebuild_choices()
                # continua validando os demais candidatos (outras contas/perfis)
                QTimer.singleShot(0, self._check_candidates)
                return
            self._tried.add(cand.key)
            self._set_status(
                f"A sessão do {cand.label} não é mais aceita pelo {self.spec.platform_name} (expirou ou "
                "foi encerrada). Entre novamente pelo seu navegador — a sessão nova é capturada sozinha.",
                "warn", sticky=True,
            )
            QTimer.singleShot(0, self._check_candidates)

        def fail(message: str, _tb: str) -> None:
            self._validating = False
            self._validating_key = ""
            self._set_busy(False)
            if self._finished:
                return
            self._adiados[cand.key] = self._adiados.get(cand.key, 0) + 1
            self._retry_after = time.monotonic() + 5.0
            self._set_status(
                f"Não foi possível validar a sessão agora ({message}). Tentando novamente em instantes…",
                "warn",
            )
            QTimer.singleShot(5200, self._check_candidates)

        run_async(lambda: self.spec.expand(creds), on_done=done, on_error=fail)

    def _finish(self, cand: LoginCandidate, account: dict) -> None:
        if self._finished:
            return
        self._finished = True
        self._poll.stop()
        self.authenticated.emit(self.spec.platform, dict(cand.credentials or {}), account)
        self.accept()

    # --------------------------------------------------- lista de contas
    def _clear_choices(self) -> None:
        lay = self.choice_rows_layout
        while lay.count() > 1:
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._choices_sig = None

    def _rebuild_choices(self) -> None:
        sig = tuple(sorted((k, c.last_used or 0) for k, (c, _a) in self._valid.items()))
        if sig == self._choices_sig and (self.choice_rows_layout.count() > 1 or not self._valid):
            self.choice_frame.setVisible(bool(self._valid))
            return
        self._clear_choices()
        items = sorted(self._valid.values(), key=lambda ca: (ca[0].last_used or 0), reverse=True)
        for cand, account in items:
            row = _ChoiceRow(cand, account, self.loader, self.choice_host)
            row.clicked.connect(lambda c=cand, a=account: self._finish(c, a))
            self.choice_rows_layout.insertWidget(self.choice_rows_layout.count() - 1, row)
        # até 3 contas à vista: a explicação dá lugar à lista e a janela cresce se precisar
        self.choice_scroll.setMinimumHeight(min(210, 70 * len(items)))
        self.why_label.setVisible(not items)
        self.resize(self.width(), max(self.height(), 570 + 70 * min(3, len(items))))
        self._choices_sig = sig
        self.choice_frame.setVisible(bool(items))
        if items and getattr(self, "_sticky_status", False):
            self._sticky_status = False

    # ------------------------------------------------------------ fechar
    def reject(self) -> None:  # noqa: D401
        self._finished = True
        self._poll.stop()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._finished = True
        self._poll.stop()
        super().closeEvent(event)
