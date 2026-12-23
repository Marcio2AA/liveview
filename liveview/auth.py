"""Diálogo de login genérico do LiveView (Kick, Twitch, YouTube).

Fluxo recomendado (leve, sem embutir navegador): o app abre o site no navegador
de verdade do usuário e lê os cookies de sessão direto do banco de cookies
desse navegador (Firefox/Zen/LibreWolf, Chrome/Chromium/Brave/Edge, GNOME Web…),
enquanto ele navega. Cada candidato encontrado é validado pela plataforma em
segundo plano; quando a sessão é aceita, o diálogo fecha e entrega
`(credentials, account)`.

- Plataformas com várias contas no mesmo navegador (YouTube: várias contas
  Google) usam `choose_among_multiple=True`: todos os candidatos são validados
  e uma lista é mostrada para o usuário escolher qual conta usar.
- Alternativas: aba “Navegador integrado” (QtWebEngine, criado só sob demanda)
  e “Colar token manualmente”, que também valida antes de entrar.
"""

from __future__ import annotations

import time
from urllib.parse import unquote

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .browsers import access_hints, monitored_summary
from .icons import icon
from .platforms.base import LoginCandidate, LoginSpec
from .theme import ACCENT_TEXT, build_qss
from .widgets import AvatarWidget, ClickableFrame, ElidedLabel
from .workers import run_async

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/132.0.0.0 Safari/537.36"
)


def _cookie_text(raw) -> str:
    if isinstance(raw, (bytes, bytearray)):
        return raw.decode("utf-8", "replace")
    return str(raw or "")


def _clean_cookie_value(value: str) -> str:
    value = unquote(value or "").strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return value.strip()


def parse_cookie_header(text: str) -> dict[str, str]:
    """Interpreta um cabeçalho `Cookie: a=1; b=2` (ou só `a=1; b=2`) em um dicionário."""
    text = (text or "").strip()
    if not text:
        return {}
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    out: dict[str, str] = {}
    for part in text.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        if k:
            out[k] = _clean_cookie_value(v)
    return out


def parse_token_input(text: str) -> tuple[str, str]:
    """Compatibilidade: aceita token puro, 'session_token=...' ou Cookie completo (Kick)."""
    text = (text or "").strip()
    if not text:
        return "", ""
    cookies = parse_cookie_header(text)
    token = cookies.get("session_token", "")
    xsrf = cookies.get("XSRF-TOKEN", "")
    if not token:
        token = _clean_cookie_value(text)
    return token, xsrf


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
        self._mode = "system"
        self._validating = False
        self._validating_key = ""
        self._tried: set[str] = set()
        self._processed: set[str] = set()   # candidatos (perfis) já expandidos com sucesso
        self._valid: "dict[str, tuple[LoginCandidate, dict]]" = {}
        self._retry_after = 0.0
        self._summary: list[tuple[str, int]] | None = None
        self._embedded_built = False
        self._embedded_cookies: dict[str, str] = {}
        self._embedded_tried: set[str] = set()
        self._choices_sig: tuple | None = None

        self._profile = None
        self._page = None
        self._view = None
        self._cookie_store = None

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

        # ---- seletor de modo ------------------------------------------------
        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons: dict[str, QPushButton] = {}
        for key, label in (
            ("system", "Navegador do sistema (recomendado)"),
            ("embedded", "Navegador integrado"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("tabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._set_mode(k))
            self.mode_group.addButton(btn)
            mode_row.addWidget(btn)
            self.mode_buttons[key] = btn
        mode_row.addStretch(1)
        root.addLayout(mode_row)

        self.status = QLabel("")
        self.status.setObjectName("mutedSmall")
        self.status.setWordWrap(True)
        self._set_status(f"Procurando sessões do {site} nos seus navegadores…")
        root.addWidget(self.status)

        # ---- páginas ---------------------------------------------------------
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # página 0: navegador do sistema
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
            "<b>3.</b> Volte para esta janela: assim que o login terminar, o LiveView captura a sessão "
            "sozinho, valida e fecha esta janela. Pode deixar o navegador aberto."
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
        sp.addStretch(1)
        self.stack.addWidget(system_page)

        # página 1: navegador integrado (preenchida sob demanda)
        self.embedded_holder = QWidget()
        el = QVBoxLayout(self.embedded_holder)
        el.setContentsMargins(0, 0, 0, 0)
        self.embedded_layout = el
        self.stack.addWidget(self.embedded_holder)

        # ---- rodapé ----------------------------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.manual_btn = QPushButton(spec.manual_title or "Colar token manualmente")
        self.manual_btn.setCursor(Qt.PointingHandCursor)
        self.manual_btn.clicked.connect(self._ask_manual)
        bottom.addWidget(self.manual_btn)
        bottom.addStretch(1)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(cancel_btn)
        root.addLayout(bottom)

        self._set_mode("system")
        QTimer.singleShot(120, self._check_candidates)

    # ------------------------------------------------------------------ UI
    def _set_status(self, text: str, tone: str = "muted", *, sticky: bool = False) -> None:
        colors = {"muted": "#9a9aa5", "ok": "#ff7a1a", "warn": "#ff9a1f", "error": "#ff8080"}
        self.status.setStyleSheet(f"color: {colors.get(tone, '#9a9aa5')}; font-size: 12px;")
        self.status.setText(text)
        self._sticky_status = sticky

    def _set_mode(self, mode: str) -> None:
        if mode not in ("system", "embedded"):
            return
        self._mode = mode
        btn = self.mode_buttons.get(mode)
        if btn is not None:
            btn.setChecked(True)
        self.stack.setCurrentIndex(0 if mode == "system" else 1)
        if mode == "embedded":
            self._poll.stop()
            self._ensure_embedded()
            self.resize(1120, 800)
            self.status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.resize(800, 640)
            if not self._finished:
                self._poll.start()
                QTimer.singleShot(0, self._check_candidates)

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
                "neste computador. Se o seu navegador for outro (ex.: Safari), use “Colar token "
                "manualmente” ou a aba “Navegador integrado”."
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
                "for detectada, use Firefox/Zen ou “Colar token manualmente”."
            )
        if "safari-locked" in hints:
            parts.append(
                "Encontrei cookies do Safari, mas falta Acesso Total ao Disco: libere o LiveView "
                "em Ajustes do Sistema → Privacidade e Segurança → Acesso Total ao Disco, ou use "
                "“Colar token manualmente”."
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
        if self._finished or self._mode != "system":
            return
        self._update_browser_hint()
        if self._validating:
            return
        if not force and time.monotonic() < self._retry_after:
            return
        try:
            cands = list(self.spec.candidates() or [])
        except Exception:  # noqa: BLE001
            cands = []
        pending = [
            c for c in cands
            if c.key not in self._tried and c.key not in self._processed and c.key not in self._valid
        ]
        if pending:
            if self.spec.choose_among_multiple:
                self._rebuild_choices()
            self._validate(pending[0], manual=False)
            return
        if self.spec.choose_among_multiple and self._valid:
            self._rebuild_choices()
            if len(self._valid) == 1:
                cand, account = next(iter(self._valid.values()))
                self._finish(cand, account)
                return
            self._set_status(
                f"{len(self._valid)} contas encontradas no navegador. Escolha abaixo qual conta do "
                f"{self.spec.platform_name} o LiveView deve usar.",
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
        self.manual_btn.setEnabled(not busy)

    def _validate(self, cand: LoginCandidate, *, manual: bool) -> None:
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
            pairs: list[tuple[dict, dict]] = []
            if isinstance(result, list):
                for item in result:
                    if (isinstance(item, (tuple, list)) and len(item) == 2
                            and isinstance(item[1], dict) and item[1]):
                        pairs.append((dict(item[0] or {}), item[1]))
            elif isinstance(result, dict) and result:
                pairs.append((creds, result))
            if pairs:
                if not self.spec.choose_among_multiple:
                    creds0, account0 = pairs[0]
                    self._finish(LoginCandidate(
                        key=cand.key, label=cand.label, sublabel=cand.sublabel, browser=cand.browser,
                        profile=cand.profile, last_used=cand.last_used, credentials=creds0,
                        avatar=cand.avatar,
                    ), account0)
                    return
                # várias contas possíveis (ex.: YouTube): registra cada uma como uma escolha
                for i, (creds_i, account_i) in enumerate(pairs):
                    base_key = str(account_i.get("unique_key") or account_i.get("username") or account_i.get("handle") or cand.key)
                    key = f"{self.spec.platform}:{base_key}"
                    if key in self._valid:
                        continue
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
            if manual:
                self._set_status(f"O {self.spec.platform_name} não reconheceu os dados informados (inválidos ou expirados).", "error", sticky=True)
                QMessageBox.warning(
                    self, "Dados não aceitos",
                    f"O {self.spec.platform_name} não reconheceu os dados informados — a sessão pode ter "
                    "expirado ou sido encerrada.\n\nEntre novamente pelo navegador e use a captura "
                    "automática (ou cole um token novo).",
                )
                return
            self._set_status(
                f"A sessão do {cand.label} não é mais aceita pelo {self.spec.platform_name} (expirou ou "
                "foi encerrada). Entre novamente pelo seu navegador — a sessão nova é capturada sozinha.",
                "warn", sticky=True,
            )
            if self.spec.choose_among_multiple and self._valid:
                self._rebuild_choices()
            QTimer.singleShot(0, self._check_candidates)

        def fail(message: str, _tb: str) -> None:
            self._validating = False
            self._validating_key = ""
            self._set_busy(False)
            if self._finished:
                return
            self._retry_after = time.monotonic() + 5.0
            self._set_status(
                f"Não foi possível validar a sessão agora ({message}). Tentando novamente em instantes…",
                "warn", sticky=manual,
            )
            if manual:
                QMessageBox.warning(
                    self, "Falha ao validar",
                    f"Não foi possível falar com o {self.spec.platform_name} para validar a sessão:\n\n{message}",
                )
            else:
                QTimer.singleShot(5200, self._check_candidates)

        run_async(lambda: self.spec.expand(creds), on_done=done, on_error=fail)

    def _finish(self, cand: LoginCandidate, account: dict) -> None:
        if self._finished:
            return
        self._finished = True
        self._poll.stop()
        try:
            if self._view is not None:
                self._view.stop()
        except Exception:  # noqa: BLE001
            pass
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
        if not self.spec.choose_among_multiple:
            return
        sig = tuple(sorted(self._valid.keys()))
        if sig == self._choices_sig and (self.choice_rows_layout.count() > 1 or not self._valid):
            self.choice_frame.setVisible(bool(self._valid))
            return
        self._clear_choices()
        items = sorted(self._valid.values(), key=lambda ca: (ca[0].last_used or 0), reverse=True)
        for cand, account in items:
            row = _ChoiceRow(cand, account, self.loader, self.choice_host)
            row.clicked.connect(lambda c=cand, a=account: self._finish(c, a))
            self.choice_rows_layout.insertWidget(self.choice_rows_layout.count() - 1, row)
        self._choices_sig = sig
        self.choice_frame.setVisible(bool(items))
        if items and getattr(self, "_sticky_status", False):
            self._sticky_status = False

    # ------------------------------------------------ navegador integrado
    def _ensure_embedded(self) -> None:
        if self._embedded_built:
            return
        self._embedded_built = True
        lay = self.embedded_layout
        try:
            from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
            from PySide6.QtWebEngineWidgets import QWebEngineView
        except Exception as exc:  # noqa: BLE001
            err = QLabel(
                "Não foi possível carregar o navegador integrado (QtWebEngine): "
                f"{exc}\n\nUse a aba “Navegador do sistema (recomendado)” ou “{self.spec.manual_title}”."
            )
            err.setWordWrap(True)
            err.setObjectName("errorLabel")
            lay.addWidget(err)
            lay.addStretch(1)
            return

        self._profile = QWebEngineProfile(self)
        self._profile.setHttpUserAgent(BROWSER_UA)
        self._profile.setHttpAcceptLanguage("pt-BR,pt;q=0.9,en;q=0.8")
        self._page = QWebEnginePage(self._profile, self)
        self._view = QWebEngineView(self.embedded_holder)
        self._view.setPage(self._page)
        lay.addWidget(self._view, 1)

        self._cookie_store = self._profile.cookieStore()
        self._cookie_store.cookieAdded.connect(self._on_cookie_added)
        self._page.loadStarted.connect(
            lambda: self._set_status(f"Carregando {self._site}… (o navegador integrado pode ser bloqueado)")
        )
        self._page.loadFinished.connect(self._on_load_finished)
        self._page.loadProgress.connect(self._on_load_progress)
        url = self.spec.login_url or "https://kick.com/"
        self._view.load(QUrl(url))
        QTimer.singleShot(300, self._cookie_store.loadAllCookies)
        self._set_status(
            "Navegador integrado: faça login. Se aparecer bloqueio (“muitas tentativas”), use a aba "
            "“Navegador do sistema (recomendado)”."
        )

    def _on_load_progress(self, value: int) -> None:
        if self._mode == "embedded" and 0 <= value < 100 and self._view is not None:
            try:
                host = self._view.url().host() or self._site
            except Exception:  # noqa: BLE001
                host = self._site
            self._set_status(f"Carregando {host}… {value}%")

    def _on_load_finished(self, ok: bool) -> None:
        if self._mode != "embedded" or self._view is None:
            return
        if ok:
            url = self._view.url()
            self._set_status(
                f"Página carregada ({url.host()}). Conclua o login; o LiveView detecta a sessão automaticamente."
            )
        else:
            self._set_status(
                "A página não carregou completamente (rede, bloqueador ou desafio anti-bot). "
                "Recarregue ou use a aba “Navegador do sistema (recomendado)”.",
                "warn",
            )

    def _on_cookie_added(self, cookie) -> None:
        if self._finished or self._mode != "embedded":
            return
        try:
            name = _cookie_text(cookie.name())
            value = _clean_cookie_value(_cookie_text(cookie.value()))
        except Exception:  # noqa: BLE001
            return
        if not name:
            return
        if value:
            self._embedded_cookies[name] = value
        try:
            creds = self.spec.embedded_credentials(dict(self._embedded_cookies))
        except Exception:  # noqa: BLE001
            creds = None
        if not creds or self._validating:
            return
        key = "embedded:" + str(sorted(creds.items()))[:400]
        if key in self._embedded_tried:
            return
        self._embedded_tried.add(key)
        cand = LoginCandidate(key=key, label="Navegador integrado", sublabel=self._site, credentials=creds)
        self._validate(cand, manual=False)

    # -------------------------------------------------------- token manual
    def _ask_manual(self) -> None:
        if self._validating:
            return
        text, ok = QInputDialog.getText(self, self.spec.manual_title, self.spec.manual_prompt)
        if not ok:
            return
        creds = None
        try:
            creds = self.spec.parse_manual(text)
        except Exception:  # noqa: BLE001
            creds = None
        if not isinstance(creds, dict) or not creds:
            QMessageBox.warning(
                self, "Dados inválidos",
                "Não foi possível reconhecer uma sessão válida no texto informado.",
            )
            return
        key = "manual:" + str(sorted(creds.items()))[:400]
        self._tried.discard(key)
        cand = LoginCandidate(key=key, label="Token informado", sublabel="manual", credentials=creds)
        self._validate(cand, manual=True)

    # ------------------------------------------------------------ fechar
    def reject(self) -> None:  # noqa: D401
        self._finished = True
        self._poll.stop()
        try:
            if self._view is not None:
                self._view.stop()
        except Exception:  # noqa: BLE001
            pass
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._finished = True
        self._poll.stop()
        try:
            if self._view is not None:
                self._view.stop()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)
