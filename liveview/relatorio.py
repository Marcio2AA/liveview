"""Relatório de bugs: o app anota as próprias falhas e a pessoa confere o texto antes de enviar.

Nada sai do computador sozinho. As falhas ficam em ``relatorio.json`` (pasta de cache), já sem
senhas, tokens, contas nem o nome do usuário. O envio vai para o servidor do projeto (pasta
``servidor`` do repositório) e não pede conta em lugar nenhum.
"""

from __future__ import annotations

import faulthandler
import json
import os
import platform
import re
import socket
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import __version__, config
from . import platform_support as ps

# endereço do servidor que recebe os relatórios (servidor/LEIAME.md explica como publicar o seu)
SERVIDOR = os.environ.get("LIVEVIEW_RELATORIOS") or "https://liveview-relatorios.pages.dev"
GUARDADAS = 20
MAX_TEXTO = 50000
DETALHE_TEXTO = 1500          # o fim do rastro é o que interessa; mais que isso só atrapalha a leitura
# erros de programação; os demais já viram mensagem na tela (sem internet, canal que não existe…)
DE_PROGRAMA = (TypeError, AttributeError, LookupError, NameError, AssertionError, ArithmeticError, RecursionError, ImportError)
# avisos esperados: sessão, internet e canal fora do ar não são defeito do app
ESPERADO = re.compile(r"entre na sua conta|sess[aã]o|expir|login|internet|falha de rede|conex[aã]o|timed? ?out|tempo esgotado|max retries|name resolution"
                      r"|not[ _]found|mais dispon[ií]ve|n[aã]o encontrad|offline|ainda n[aã]o come[cç]ou|terminou|encerrad", re.I)
_trava = threading.RLock()
_falhas: list[dict] | None = None
_arquivo_queda = None
_anterior = None
queda_nova = False            # a última vez que o app abriu terminou em queda


class _Sino(QObject):
    novo = Signal()


sino = _Sino()


# ---- limpeza --------------------------------------------------------------------
def _segredos() -> list[str]:
    achados: set[str] = set()

    def anda(v, chave="") -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                anda(x, str(k))
        elif isinstance(v, list):
            for x in v:
                anda(x, chave)
        elif isinstance(v, (str, int)) and not isinstance(v, bool) and chave not in ("browser", "profile") and len(str(v)) > 4:
            achados.add(str(v))

    try:
        anda(config.load_all_auth())
    except Exception:  # noqa: BLE001
        pass
    return sorted(achados, key=len, reverse=True)


def limpa(texto: str) -> str:
    """Tira do texto o que identifica a pessoa ou dá acesso à conta."""
    t = str(texto or "").encode("utf-8", "replace").decode("utf-8")
    for s in _segredos():
        t = t.replace(s, "[conta]").replace(urllib.parse.quote(s, safe=""), "[conta]")
    for casa in {str(Path.home()), os.path.expanduser("~")}:
        if len(casa) > 3:
            t = t.replace(casa, "~").replace(casa.replace("\\", "\\\\"), "~")
    t = re.sub(r"(?i)([/\\](?:home|users)[/\\]+)[^/\\\s\"']+", r"\1[usuário]", t)
    t = re.sub(r"(https?://[^\s\"'<>?#]+)[?#][^\s\"'<>]*", r"\1?[…]", t)
    t = re.sub(r"(?im)\b((?:set-)?cookie['\"]?\s*[:=]\s*)(?!\[)[^\r\n]+", r"\1[segredo]", t)
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[e-mail]", t)
    t = re.sub(r"(?i)\b(bearer|oauth)([:\s]+)[\w.~+/=-]{6,}", r"\1\2[segredo]", t)
    t = re.sub(r"(?i)\b([\w-]*(?:token|cookie|password|senha|secret|authorization|session|sapisid|api_?key)[\w-]*)"
               r"(['\"]?\s*[:=]\s*['\"]?)(?!\[)[^\s'\",;&)]+", r"\1\2[segredo]", t)
    return re.sub(r"\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{32,}\b", "[código]", t)


# ---- registro -------------------------------------------------------------------
def _caminho() -> Path:
    return config.cache_dir() / "relatorio.json"


def falhas() -> list[dict]:
    global _falhas
    with _trava:
        if _falhas is None:
            try:
                lido = json.loads(_caminho().read_text(encoding="utf-8"))
                _falhas = [{"origem": "?", "quando": "?", "versao": "?", **f, "erro": str(f["erro"])}
                           for f in lido if isinstance(f, dict) and f.get("erro")]
            except (OSError, ValueError, TypeError):
                _falhas = []
        return list(_falhas)


def _grava() -> None:
    try:
        _caminho().parent.mkdir(parents=True, exist_ok=True)
        config._write_private(_caminho(), _falhas)
    except Exception:  # noqa: BLE001 - o registro nunca pode atrapalhar o app
        pass


def registra(origem: str, erro, detalhe: str = "", toca: bool = True) -> None:
    global _falhas
    try:
        if isinstance(erro, BaseException):
            erro = f"{type(erro).__name__}: {erro}"
        erro, detalhe = limpa(erro)[:500], limpa(detalhe)[-3500:]
        with _trava:
            falhas()
            antiga = next((f for f in _falhas if f["origem"] == origem and f["erro"] == erro), None)
            nova = {"origem": origem, "erro": erro, "detalhe": detalhe, "versao": __version__,
                    "quando": time.strftime("%Y-%m-%d %H:%M"), "vezes": 1 + (antiga or {}).get("vezes", 0)}
            _falhas = [f for f in _falhas if f is not antiga][-(GUARDADAS - 1):] + [nova]
            if antiga is None or nova["vezes"] in (10, 100, 1000):      # um erro em laço não fica gravando em disco
                _grava()
        if antiga is None and toca:
            sino.novo.emit()
    except Exception:  # noqa: BLE001
        pass


def e_da_rede(exc: BaseException) -> bool:
    """Internet fora do ar ou servidor ocupado não é bug do app; certificado recusado é."""
    import requests
    if isinstance(exc, (ssl.SSLError, requests.exceptions.SSLError)):
        return False
    return (isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError, requests.exceptions.ConnectionError,
                             requests.exceptions.Timeout)) or type(exc).__name__.startswith("ConnectionClosed"))


def registra_conexao(origem: str, exc: BaseException, seguidas: int) -> None:
    """O chat tenta de novo sozinho: só a terceira falha seguida vira registro."""
    if seguidas == 3 and not e_da_rede(exc):
        registra(origem, exc)


def registra_tarefa(exc: BaseException) -> None:
    if isinstance(exc, DE_PROGRAMA):
        registra("Tarefa em segundo plano", exc, "".join(traceback.format_exception(exc)))


def registra_tela(origem: str, mensagem: str, detalhe: str = "") -> bool:
    """Anota um erro que a pessoa está vendo na tela. Diz se vale oferecer o relatório."""
    mensagem = str(mensagem or "").strip()
    if not mensagem or (ESPERADO.search(mensagem) and "certificate" not in mensagem.lower()):
        return False
    if not any(f["erro"].endswith(limpa(mensagem)[:400]) for f in falhas()[-3:]):      # a tarefa já pode ter anotado
        registra(origem, mensagem, detalhe, toca=False)
    return True


def apaga(so: list[dict] | None = None) -> None:
    """Apaga o registro inteiro ou, com `so`, apenas as falhas que já foram enviadas."""
    global _falhas
    with _trava:
        _falhas = [f for f in falhas() if so is not None and f not in so]
        _grava()


# ---- captura automática -----------------------------------------------------------
def instala() -> None:
    global _arquivo_queda, _anterior, queda_nova
    _anterior = sys.excepthook

    def erro_geral(tipo, exc, tb) -> None:
        if not issubclass(tipo, KeyboardInterrupt):
            registra("Interface", exc, "".join(traceback.format_exception(tipo, exc, tb)))
        if sys.stderr is not None:
            _anterior(tipo, exc, tb)

    def erro_de_thread(a) -> None:
        if a.exc_type is not SystemExit:
            erro_geral(a.exc_type, a.exc_value or a.exc_type(), a.exc_traceback)

    sys.excepthook, threading.excepthook = erro_geral, erro_de_thread
    try:
        caminho = config.cache_dir() / "queda.log"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        texto = caminho.read_text(encoding="utf-8", errors="replace") if caminho.exists() else ""
        # no Windows o arquivo também recebe avisos que não fecharam o app
        if "Fatal Python error" in texto or "access violation" in texto:
            queda_nova = True
            registra("O app fechou sozinho", texto.strip().splitlines()[0], texto[:3500])
        _arquivo_queda = caminho.open("w", encoding="utf-8")
        faulthandler.enable(_arquivo_queda)
    except Exception:  # noqa: BLE001
        pass


# ---- texto ------------------------------------------------------------------------
def _pacote() -> str:
    if os.environ.get("LIVEVIEW_APPIMAGE") or os.environ.get("APPIMAGE"):
        return "AppImage"
    return "app instalado" if ps.is_frozen() else "código ou pacote do sistema"


def texto(interface: str = "") -> str:
    from PySide6 import __version__ as qt
    sistema = platform.platform()
    if sys.platform == "darwin":
        sistema = f"macOS {platform.mac_ver()[0]} {platform.machine()}"
    lista = falhas()[::-1]
    resumo = (f"O app anotou este erro: `{lista[0]['erro'].replace('`', chr(39))}` ({lista[0]['origem']})." if lista
              else "(o app não anotou nenhum erro: escreva aqui o que aconteceu)")
    linhas = ["### O que aconteceu", "", resumo, "", "### Sistema", "",
              f"- LiveView {__version__} ({_pacote()})" + (f", interface {interface}" if interface else ""),
              f"- {sistema}", f"- Python {platform.python_version()}, Qt {qt}"]
    if sys.platform.startswith("linux"):
        linhas.append(f"- Sessão {os.environ.get('XDG_SESSION_TYPE') or '?'}, {os.environ.get('XDG_CURRENT_DESKTOP') or '?'}")
    linhas += ["", "### Falhas anotadas pelo app", ""]
    if not lista:
        linhas.append("Nenhuma.")
    for f in lista:
        vezes = f", {f['vezes']} vezes" if f.get("vezes", 1) > 1 else ""
        linhas.append(f"**{f['origem']}** ({f['quando']}, versão {f['versao']}{vezes}): `{f['erro'].replace('`', chr(39))}`")
        if f.get("detalhe"):
            linhas += ["```", f["detalhe"].strip()[-DETALHE_TEXTO:].replace("```", "'''"), "```"]
        linhas.append("")
    return "\n".join(linhas).strip() + "\n"


def _sem_registro(atual: str, antes: str, novo: str) -> str:
    """Tira as falhas do relatório aberto na tela e mantém o que a pessoa escreveu."""
    marca = "### Falhas anotadas pelo app"
    cabeca, tem, resto = atual.partition(marca)
    cabeca = cabeca.replace(antes.splitlines()[2], novo.splitlines()[2])
    if not tem:
        return cabeca
    velhas = set(antes.partition(marca)[2].splitlines())
    dela = [linha for linha in resto.splitlines() if linha not in velhas]
    return cabeca + marca + novo.partition(marca)[2] + ("\n" + "\n".join(dela) + "\n" if dela else "")


# ---- envio ------------------------------------------------------------------------
def _titulo() -> str:
    ultimas = falhas()
    return f"{ultimas[-1]['origem']}: {ultimas[-1]['erro']}"[:180] if ultimas else "Problema no LiveView"


def envia(corpo: str, contato: str = "", titulo: str = "") -> None:
    """Manda o relatório (em segundo plano: espera a rede). Levanta erro com a mensagem para a tela."""
    import requests
    if not SERVIDOR:
        raise RuntimeError("Esta versão ainda não tem o envio de relatórios configurado.")
    corpo = corpo.encode("utf-8", "replace").decode("utf-8")[:MAX_TEXTO]
    try:
        r = requests.post(SERVIDOR.rstrip("/") + "/relatorio", timeout=(8, 20), allow_redirects=False, json={
            "titulo": titulo, "texto": corpo, "contato": contato.strip()[:200], "versao": __version__, "sistema": ps.platform_name()})
    except requests.RequestException as exc:
        raise RuntimeError("Não foi possível enviar agora. Confira a internet e tente de novo.") from exc
    if r.status_code != 201:
        try:
            erro = str(r.json().get("erro") or "")
        except (ValueError, AttributeError):
            erro = ""
        raise RuntimeError(erro or f"O servidor de relatórios respondeu com erro {r.status_code}. Tente mais tarde.")


def _rascunho() -> Path:
    return config.cache_dir() / "relatorio-nao-enviado.json"


def _guarda_rascunho(corpo: str, contato: str, gerado: str) -> bool:
    """`gerado`: a parte escrita pelo app, para "Apagar registro" saber o que não é da pessoa."""
    try:
        _rascunho().parent.mkdir(parents=True, exist_ok=True)
        config._write_private(_rascunho(), {"texto": corpo[:MAX_TEXTO], "contato": contato, "gerado": gerado})
        return True
    except Exception:  # noqa: BLE001
        return False


def _le_rascunho() -> tuple[str, str, str]:
    try:
        d = json.loads(_rascunho().read_text(encoding="utf-8"))
        return str(d.get("texto") or ""), str(d.get("contato") or ""), str(d.get("gerado") or "")
    except (OSError, ValueError, AttributeError):
        return "", "", ""


def _apaga_rascunho() -> None:
    try:
        _rascunho().unlink(missing_ok=True)
    except OSError:
        pass


# ---- janela -------------------------------------------------------------------------
def abre(pai, interface: str):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout

    from .workers import run_async

    d = QDialog(pai)
    d.setAttribute(Qt.WA_DeleteOnClose, True)
    d.setWindowTitle("Relatar problema")
    d.resize(680, 580)
    caixa_texto = "background: #0d0b0b; color: #f4f1ee; border: 1px solid #4a413b; border-radius: 10px; padding: 8px; font-size: 12px;"
    d.setStyleSheet("QDialog { background: #1a1716; } QLabel { color: #f4f1ee; font-size: 13px; }"
                    f"QPlainTextEdit, QLineEdit {{ {caixa_texto} }}"
                    "QPushButton { background: #2a2522; color: #f4f1ee; border: 0; border-radius: 10px; padding: 10px 16px; font-weight: 600; }"
                    "QPushButton:hover { background: #3a322d; } QPushButton#envia { background: #ff7a1a; color: #1c0d02; }"
                    "QPushButton#envia:hover { background: #ff963f; } QPushButton:disabled, QPushButton#envia:disabled { background: #2a2522; color: #8a817a; }")
    antigo, contato_antigo, gerado = _le_rascunho()
    sobre = QLabel(("O relatório anterior não foi enviado e está aqui para tentar de novo. " if antigo else "")
                   + "O relatório já está pronto, com o erro que o app anotou e sem senhas, tokens ou dados da sua conta. "
                   "Confira e clique em Enviar: ele vai só para quem desenvolve o LiveView. Se quiser, escreva mais detalhes antes.")
    sobre.setWordWrap(True)
    # o texto da tentativa anterior já traz as falhas daquele momento; só junta de novo se houver outras
    atual = texto(interface)
    if antigo and not antigo.startswith(atual):
        antigo = f"{atual}\n### Relatório anterior, não enviado\n\n{antigo}"
    campo = QPlainTextEdit(antigo or atual)
    inicial = [f"{atual}\n### Relatório anterior, não enviado\n{gerado}" if gerado else atual]
    contato = QLineEdit(contato_antigo)
    contato.setPlaceholderText("Contato, se quiser resposta: e-mail, Discord… (opcional)")
    contato.setMaxLength(200)
    copia, manda, limpar, fecha = QPushButton("Copiar"), QPushButton("Enviar"), QPushButton("Apagar registro"), QPushButton("Fechar")
    manda.setObjectName("envia")
    manda.setDefault(True)

    def copiar() -> None:
        QGuiApplication.clipboard().setText(campo.toPlainText())
        copia.setText("Copiado")

    def trava(sim: bool) -> None:
        for w in (campo, contato):
            w.setReadOnly(sim)
        for b in (manda, limpar):
            b.setEnabled(not sim)

    def enviar() -> None:
        corpo, quem = campo.toPlainText(), contato.text()
        enviadas = falhas()
        trava(True)
        manda.setText("Enviando…")
        _guarda_rascunho(corpo, quem, inicial[0])            # fechar a janela ou ficar sem internet não perde o que foi escrito

        def faz() -> None:
            envia(corpo, quem, _titulo())
            _apaga_rascunho()                    # aqui, para valer mesmo com a janela já fechada
            apaga(enviadas)

        def foi(_r) -> None:
            manda.setText("Enviado")
            sobre.setText("Relatório enviado. Obrigado por ajudar a melhorar o LiveView!")

        def falhou(erro: str, _tb: str) -> None:
            trava(False)
            manda.setText("Tentar de novo")
            sobre.setText(f"{erro} O relatório ficou guardado neste computador.")

        run_async(faz, on_done=foi, on_error=falhou)

    def limpa_registro() -> None:
        apaga()
        _apaga_rascunho()
        novo = texto(interface)
        campo.setPlainText(_sem_registro(campo.toPlainText(), inicial[0], novo))
        inicial[0] = novo

    for b, fn in ((copia, copiar), (manda, enviar), (limpar, limpa_registro), (fecha, d.reject)):
        b.clicked.connect(fn)
    botoes = QHBoxLayout()
    botoes.addWidget(limpar)
    botoes.addStretch(1)
    for b in (fecha, copia, manda):
        botoes.addWidget(b)
    caixa = QVBoxLayout(d)
    caixa.setContentsMargins(18, 18, 18, 18)
    caixa.setSpacing(12)
    caixa.addWidget(sobre)
    caixa.addWidget(campo, 1)
    caixa.addWidget(contato)
    caixa.addLayout(botoes)
    d.open()
    return d
