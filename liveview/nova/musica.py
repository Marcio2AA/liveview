"""Aba YouTube Music: o tocador (só áudio, com fila própria) e os comandos que a página chama.

O tocador não usa as telas de vídeo: a música segue tocando enquanto a pessoa navega em qualquer aba.
Os comandos são os métodos `m_mus_*`; a `Ponte` os encontra pelo nome.
"""

from __future__ import annotations

import random
import re
import time

from PySide6.QtCore import QObject, QTimer

from .. import config, relatorio
from ..platforms.base import StreamRequest
from ..platforms.ytmusic import ALEATORIO, FILTROS, MIX, MusicClient, ler_link
from ..video import create_mpv_controller
from ..workers import run_async

LINK_VALE_S = 3 * 3600         # os links de áudio valem cerca de 6 h
ADIANTA_S = 10                 # segundos de música ouvida antes de preparar a próxima: o YouTube só libera um link novo uns 5 s depois de gerá-lo
DEBOUNCE_S = 0.25              # quem pula várias faixas em seguida só busca o link da última
FALHAS_SEGUIDAS = 3            # faixas com erro em sequência antes de parar
CAMPOS = ("tipo", "id", "titulo", "sub", "capa", "artista", "artistas", "album", "dur", "explicito", "gostei", "curte", "video", "par", "ref", "salvo", "fichas")


def segundos(texto: str) -> int:
    total = 0
    for p in str(texto or "").split(":"):
        if not p.isdigit():
            return 0
        total = total * 60 + int(p)
    return total


class Tocador(QObject):
    """Fila e reprodução. Avisa a dona por `mudou` (estado), `fila_mudou` e `comecou`/`andou`/`acabou` (histórico)."""

    def __init__(self, dona) -> None:
        super().__init__(dona)
        self.dona = dona
        s = config.load_settings()
        try:
            self.volume = max(0, min(100, int(s.get("music_volume", 80))))
        except (TypeError, ValueError, OverflowError):
            self.volume = 80
        self.continuar = bool(s.get("music_autoplay", True))
        self.junto = bool(s.get("music_with_live", False))   # toca com o som da live ou do vídeo, em vez de um som por vez
        self.qualidade = "baixa" if s.get("music_quality") == "baixa" else "alta"
        self.mudo = False
        self.velocidade = 1.0
        self.fila: list[dict] = []
        self.i = -1
        self.tocando = False           # o que a pessoa quer; o som pode ainda estar carregando
        self.carregando = False
        self.erro = ""
        self.aleatorio = False
        self.repetir = "nao"           # nao | tudo | uma
        self.origem = ""               # playlist, álbum ou rádio de onde a fila veio
        self.mais = ""
        self.radio: dict | None = None
        self.gen = 0                   # muda a cada faixa carregada
        self.gen_fila = 0              # muda a cada fila nova
        self._uid = 0
        self._pedindo = self._seguir = False
        self._links: dict[tuple[str, str], tuple[float, dict]] = {}
        self._preparando: set[tuple[str, str]] = set()
        self._falhas = 0
        self._tentou = -1              # geração em que o link já foi renovado
        self._pos_pausada = 0.0
        self._player = None

    # ---- player --------------------------------------------------------------------
    @property
    def player(self):
        if self._player is None:
            p = self._player = create_mpv_controller(self)
            p.fileLoaded.connect(self._carregou)
            p.endOfFile.connect(self._fim)
            p.errorOccurred.connect(self._deu_erro)
            p.processDied.connect(lambda: self._deu_erro("O player de áudio foi encerrado."))
            p.positionChanged.connect(self._andou)
        return self._player

    @property
    def atual(self) -> dict | None:
        return self.fila[self.i] if 0 <= self.i < len(self.fila) else None

    def posicao(self) -> tuple[float, float]:
        f = self.atual
        if not f:
            return 0.0, 0.0
        p = self._player
        pronto = p is not None and p.has_media and not self.carregando
        return (float(p.time_pos) if pronto else self._pos_pausada), (float(p.duration or 0) if pronto else 0) or float(segundos(f.get("dur")))

    # ---- fila ----------------------------------------------------------------------
    def _faixa(self, f: dict, ordem: float) -> dict:
        self._uid += 1
        return {**{k: f[k] for k in CAMPOS if k in f}, "uid": self._uid, "ordem": ordem}

    def toca(self, faixa: dict | None, faixas: list[dict], *, origem: str = "", mais: str = "", radio=None, indice: int = 0, vem_mais: bool = False) -> None:
        """Fila nova; começa por `indice`. `vem_mais`: a fila completa já foi pedida e chega por `completa`."""
        self.gen_fila += 1
        self.fila = [self._faixa(f, n) for n, f in enumerate(faixas or ([faixa] if faixa else []))]
        self.origem, self.mais, self.radio = origem, mais, radio
        self.aleatorio = self._seguir = False
        self._pedindo = vem_mais                    # sem isto, o rádio seria pedido junto e as duas filas se misturariam
        self._falhas = 0
        self.vai(indice)
        self.dona.fila_mudou()

    def completa(self, r: dict) -> None:
        """A fila do servidor chegou com a música já tocando: entra em volta dela, sem interromper."""
        agora = self.atual
        if agora is None:
            return
        if not r["faixas"]:
            return self._chegou()
        extras = [f for f in self.fila if f is not agora]                 # postas à mão enquanto a fila carregava
        novas = [self._faixa(f, n) for n, f in enumerate(r["faixas"])]
        k = r["atual"] if r["atual"] < len(novas) and novas[r["atual"]]["id"] == agora["id"] else next((n for n, f in enumerate(novas) if agora["id"] in (f["id"], f.get("par"))), -1)
        if k < 0:
            novas = [{**agora, "ordem": -1}, *novas]
            k = 0
        else:
            novas[k] = {**agora, **{c: v for c, v in novas[k].items() if v not in ("", None, [])}, "uid": agora["uid"], "id": agora["id"]}
        for n, f in enumerate(extras):
            f["ordem"] = novas[k]["ordem"] + (n + 1) / 1000
        self.fila = novas[:k + 1] + extras + novas[k + 1:]
        self.i, self.mais, self.radio = k, r["mais"], r["radio"]
        self.origem = r["lista"] or self.origem
        if self.aleatorio:
            self._embaralha()
        self.dona.fila_mudou()
        self._chegou()

    def _chegou(self) -> None:
        """A fila pedida chegou (ou falhou): atende quem pediu "próxima" enquanto ela vinha."""
        self._pedindo = False
        if self._seguir and self.i + 1 < len(self.fila):
            self._seguir = self.carregando = False
            self.vai(self.i + 1)
        else:
            self._pede_mais()

    def poe(self, faixas: list[dict], a_seguir: bool) -> None:
        if not self.fila:
            return self.toca(None, faixas)
        onde = self.i + 1 if a_seguir else len(self.fila)
        base = self.fila[self.i]["ordem"] if a_seguir else max(f["ordem"] for f in self.fila) + 1
        self.fila[onde:onde] = [self._faixa(f, base + (n + 1) / 1000 if a_seguir else base + n) for n, f in enumerate(faixas)]
        self.dona.fila_mudou()

    def _onde(self, uid: int) -> int:
        return next((n for n, f in enumerate(self.fila) if f["uid"] == uid), -1)

    def tira(self, uid: int) -> None:
        n = self._onde(uid)
        if n < 0:
            return
        era_a_atual = n == self.i
        del self.fila[n]
        if n < self.i:
            self.i -= 1
        elif era_a_atual:
            if not self.fila:
                return self.limpa()
            tocava = self.tocando
            self.vai(min(self.i, len(self.fila) - 1), tocar=tocava)
        self.dona.fila_mudou()

    def move(self, uid: int, para: int) -> None:
        n = self._onde(uid)
        if n < 0:
            return
        agora = self.atual
        f = self.fila.pop(n)
        self.fila.insert(max(0, min(len(self.fila), para)), f)
        self.i = self.fila.index(agora)
        if not self.aleatorio:
            for k, x in enumerate(self.fila):        # a ordem feita à mão passa a ser a original
                x["ordem"] = k
        self.dona.fila_mudou()

    def limpa(self) -> None:
        self.dona.acabou()
        self.gen += 1
        self.gen_fila += 1
        self.fila, self.i, self.mais, self.radio, self.origem = [], -1, "", None, ""
        self.carregando = self._pedindo = self._seguir = False
        self.erro = ""
        if self._player is not None:
            self._player.shutdown()
        self._quer(False)
        self.dona.fila_mudou()

    def _embaralha(self) -> None:
        resto = self.fila[self.i + 1:]
        random.shuffle(resto)
        self.fila[self.i + 1:] = resto

    def embaralha(self, sim: bool) -> None:
        self.aleatorio = sim
        if sim:
            antes = self.fila[:self.i]                 # o que já tocou volta para o sorteio, como no site
            agora = self.atual
            if agora is not None:
                self.fila = [agora, *antes, *self.fila[self.i + 1:]]
                self.i = 0
                self._embaralha()
        else:
            agora = self.atual
            self.fila.sort(key=lambda f: f["ordem"])
            self.i = self.fila.index(agora) if agora is not None else -1
        self.dona.fila_mudou()

    # ---- tocar ---------------------------------------------------------------------
    def _quer(self, sim: bool) -> None:
        if sim != self.tocando:
            self.tocando = sim
            self.dona.tocando_mudou(sim)
        self.dona.mudou()

    def vai(self, n: int, *, tocar: bool = True, pos: float = 0.0) -> None:
        if not 0 <= n < len(self.fila):
            return
        self.dona.acabou()
        self.i = n
        self._carrega(pos)
        self._quer(tocar)
        self._pede_mais()

    def _carrega(self, pos: float = 0.0) -> None:
        self.gen += 1
        self.carregando, self.erro, self._pos_pausada = True, "", pos
        if self._player is not None:
            self._player.set_pause(True)
        gen, chave = self.gen, (self.atual["id"], self.qualidade)
        link = self._link(chave)
        if link:
            return self._abre(gen, link, pos)

        def resolve():
            time.sleep(DEBOUNCE_S)
            return self.dona.resolve(*chave) if gen == self.gen else None

        def veio(plano) -> None:
            if plano is not None:
                self._guarda(chave, plano)
                self._abre(gen, plano, pos)
        run_async(resolve, on_done=veio, on_error=lambda m, _tb: self._falhou(gen, m))

    def _link(self, chave) -> dict | None:
        quando, link = self._links.get(chave, (0.0, None))
        return link if link and time.monotonic() - quando < LINK_VALE_S else None

    def _guarda(self, chave, plano) -> None:
        self._links[chave] = (time.monotonic(), plano)
        while len(self._links) > 12:
            self._links.pop(next(iter(self._links)))

    def _abre(self, gen: int, plano, pos: float) -> None:
        if gen != self.gen or self.atual is None:
            return
        try:
            p = self.player
            p.start(0, user_agent=plano.user_agent or "Mozilla/5.0", referrer=plano.referrer or "", headers=plano.headers or None, so_audio=True)
            p.set_volume(self.volume)
            p.set_mute(self.mudo)
            p.set_speed(self.velocidade)
            p.load(plano.url, start=pos, pause=not self.tocando)
        except Exception as exc:  # noqa: BLE001
            self._falhou(gen, str(exc))

    def _carregou(self) -> None:
        if not self.carregando or self.atual is None:
            return
        self.carregando = False
        self._falhas = 0
        self._player.set_pause(not self.tocando)
        self.dona.comecou(self.atual)
        self.dona.mudou()

    def _deu_erro(self, motivo: str) -> None:
        if self.atual is None:
            return
        if "audio output" in motivo:                 # outro link ou outra música daria no mesmo
            self._falhas = FALHAS_SEGUIDAS
            return self._falhou(self.gen, "nenhuma saída de som está disponível neste computador.")
        if self._tentou != self.gen:                 # o link pode ter vencido: um novo resolve
            self._links.pop((self.atual["id"], self.qualidade), None)
            pos = self.posicao()[0]
            self._carrega(pos)
            self._tentou = self.gen
            return self.dona.mudou()
        self._falhou(self.gen, motivo)

    def _falhou(self, gen: int, motivo: str) -> None:
        if gen != self.gen or self.atual is None:
            return
        self.carregando, self.erro = False, motivo or "Não foi possível tocar esta música."
        self._falhas += 1
        nome = self.atual["titulo"]
        if self.tocando and self._falhas < FALHAS_SEGUIDAS and self.i + 1 < len(self.fila):
            self.dona.aviso(f"“{nome}” não tocou. Pulando para a próxima.")
            return self.vai(self.i + 1)
        self.dona.aviso(f"“{nome}” não tocou: {self.erro}", "erro")
        self._quer(False)

    def _fim(self) -> None:
        p = self._player
        if p is None or not p.eof or self.carregando or self.atual is None:
            return
        pos, dur = float(p.time_pos or 0), float(p.duration or 0)
        if dur and pos < dur - 8 and self._tentou != self.gen:       # a conexão caiu no meio: continua de onde parou
            return self._deu_erro("A conexão caiu.")
        if self.dona.para_no_fim():
            self._pos_pausada = 0.0
            self.dona.acabou()
            return self._quer(False)
        self.proxima(sozinha=True)

    def _andou(self, pos: float, dur: float) -> None:
        if self.carregando or self.atual is None:
            return
        self.dona.andou(pos)
        if dur and (pos > ADIANTA_S or dur - pos < ADIANTA_S * 2) and self.repetir != "uma":
            self._prepara()

    def _prepara(self) -> None:
        """Busca o link da próxima faixa antes da hora, para não haver espera entre as duas."""
        n = self.i + 1 if self.i + 1 < len(self.fila) else 0 if self.repetir == "tudo" else -1
        if n < 0:
            return
        chave = (self.fila[n]["id"], self.qualidade)
        if self._link(chave) or chave in self._preparando:
            return
        self._preparando.add(chave)
        run_async(lambda: self.dona.resolve(*chave), on_done=lambda r: (self._preparando.discard(chave), self._guarda(chave, r)),
                  on_error=lambda *_a: QTimer.singleShot(15000, lambda: self._preparando.discard(chave)))

    def proxima(self, sozinha: bool = False) -> None:
        if self.atual is None:
            return
        if sozinha and self.repetir == "uma":
            self.dona.acabou()
            self._player.replay()
            self.dona.comecou(self.atual)
        elif self.i + 1 < len(self.fila):
            self.vai(self.i + 1)
        elif self.repetir == "tudo":
            self.vai(0)
        elif self.continuar or self.mais:
            self._seguir = True
            self.carregando = True
            self._pede_mais()
            self.dona.mudou()
        elif sozinha:
            self.dona.acabou()
            self._quer(False)
        else:
            self.dona.aviso("Esta é a última música da fila.")

    def anterior(self) -> None:
        if self.atual is None:
            return
        if self.posicao()[0] > 4 or self.i == 0:
            self.busca(0)
        else:
            self.vai(self.i - 1)

    def alterna(self) -> None:
        self.pausa() if self.tocando else self.segue()

    def pausa(self) -> None:
        if self.tocando:
            self._pos_pausada = self.posicao()[0]
            if self._player is not None:
                self._player.set_pause(True)
            self._quer(False)

    def segue(self) -> None:
        if self.atual is None or self.tocando:
            return
        p = self._player
        if self.erro or (not self.carregando and (p is None or not p.is_running() or not (p.has_media or p.eof))):
            self._falhas = 0
            self._carrega(self._pos_pausada)
        elif not self.carregando:
            if p.eof:
                p.replay()
                self.dona.comecou(self.atual)
            else:
                p.set_pause(False)
        self._quer(True)

    def busca(self, seg: float) -> None:
        if self.atual is None or self.carregando or self._player is None or self.erro:
            return
        dur = self.posicao()[1]
        seg = max(0.0, min(seg, dur - 1) if dur > 1 else seg)
        self._pos_pausada = seg
        self._player.eof = False
        self._player.seek(seg)

    # ---- continuar a fila ------------------------------------------------------------
    def _pede_mais(self) -> None:
        """Perto do fim, busca a próxima página da playlist ou o rádio que continua a fila."""
        if self._pedindo or not self.fila or len(self.fila) - self.i > 4 and not self._seguir:
            return
        if not self.mais and (not self.continuar or self.repetir == "tudo"):
            return
        ultima = self.fila[-1]
        pede = {"ficha": self.mais} if self.mais else self.radio or {"video": ultima["id"], "lista": "RDAMVM" + ultima["id"], "params": MIX}
        self._pedindo = True
        gen = self.gen_fila

        def veio(r: dict) -> None:
            if gen != self.gen_fila:
                return
            self._pedindo = False
            ja = {f["id"] for f in self.fila} if not self.mais or self.origem.startswith("RD") else set()       # a playlist pode repetir música
            novas = [f for f in r["faixas"] if f["id"] not in ja]
            self.mais, self.radio = r["mais"], r["radio"] if not self.radio else None
            base = max(f["ordem"] for f in self.fila) + 1
            self.fila += [self._faixa(f, base + n) for n, f in enumerate(novas)]
            self.dona.fila_mudou()
            seguia, self._seguir = self._seguir, False
            if seguia:
                self.carregando = False
                if novas:
                    self.vai(self.i + 1)
                else:
                    self._quer(False)

        def falhou(msg: str, _tb: str) -> None:
            if gen != self.gen_fila:
                return
            self._pedindo = False
            if self._seguir:
                self._seguir = self.carregando = False
                self.dona.aviso(f"A fila não continuou: {msg}", "erro")
                self._quer(False)

        run_async(lambda: self.dona.cliente.fila(**pede), on_done=veio, on_error=falhou)

    # ---- ajustes ---------------------------------------------------------------------
    def muda_volume(self, v: int) -> None:
        self.volume = max(0, min(100, v))
        self.mudo = False if self.volume else self.mudo
        if self._player is not None:
            self._player.set_volume(self.volume)
            self._player.set_mute(self.mudo)
        self.dona.mudou()

    def alterna_mudo(self) -> None:
        self.mudo = not self.mudo
        if self._player is not None:
            self._player.set_mute(self.mudo)
        self.dona.mudou()

    def muda_velocidade(self, v: float) -> None:
        self.velocidade = max(0.25, min(2.0, v))
        if self._player is not None:
            self._player.set_speed(self.velocidade)
        self.dona.mudou()

    def muda_qualidade(self, q: str) -> None:
        if q in ("alta", "baixa") and q != self.qualidade:
            pos = self.posicao()[0]
            self.qualidade = q
            if self.atual is not None and not self.erro:
                self._carrega(pos)
            self.dona.mudou()

    def encerra(self) -> None:
        self.gen += 1
        if self._player is not None:
            self._player.shutdown()


class Musica(QObject):
    def __init__(self, ponte) -> None:
        super().__init__(ponte)
        self.ponte = ponte
        self._cliente: MusicClient | None = None
        self._sessao: dict | None = None        # registro no histórico da conta: {"id", "dados", "ouvido", "pos", "envio"}
        self._abas: dict[str, dict] = {}         # música -> endereços da letra e dos relacionados
        self._ate = 0.0                          # temporizador: hora de parar (monotonic)
        self._escolha = 0
        self._no_fim = False                     # temporizador: parar quando a faixa acabar
        self._tempo_ant = ""
        self.t = Tocador(self)
        self._junta = QTimer(self)
        self._junta.setSingleShot(True)
        self._junta.setInterval(30)
        self._junta.timeout.connect(self._envia)
        self._relogio = QTimer(self)
        self._relogio.setInterval(250)
        self._relogio.timeout.connect(self._envia_tempo)

    @property
    def ad(self):
        return self.ponte.adaptadores["youtube"]

    @property
    def cliente(self) -> MusicClient:
        if self._cliente is None:
            self._cliente = MusicClient(self.ad.client)
        return self._cliente

    @property
    def tocando(self) -> bool:
        return self.t.tocando

    def titulo(self) -> str:
        f = self.t.atual
        return " · ".join(p for p in (f["titulo"], f.get("artista")) if p) if f and self.t.tocando else ""

    def resolve(self, vid: str, qualidade: str):
        return self.ad.resolve_audio(vid, qualidade)

    # ---- saída -----------------------------------------------------------------------
    def mudou(self) -> None:
        if not self._junta.isActive():
            self._junta.start()

    def fila_mudou(self) -> None:
        self.ponte.emite("mus-fila", self.t.fila)
        self.mudou()

    def _envia(self) -> None:
        t = self.t
        self.ponte.emite("mus", {
            "faixa": t.atual, "indice": t.i, "tocando": t.tocando, "carregando": t.carregando, "erro": t.erro, "volume": t.volume, "mudo": t.mudo,
            "aleatorio": t.aleatorio, "repetir": t.repetir, "continuar": t.continuar, "junto": t.junto, "qualidade": t.qualidade, "velocidade": t.velocidade,
            "origem": t.origem, "infinita": bool(t.mais or t.continuar), "timer": "fim" if self._no_fim else max(1, round((self._ate - time.monotonic()) / 60)) if self._ate else 0})
        self._tempo_ant = ""
        self._envia_tempo()
        if t.atual and t.tocando:
            self._relogio.start()
        elif not self._ate:
            self._relogio.stop()
        self.ponte.agenda_estado()

    def _envia_tempo(self) -> None:
        if self._ate and time.monotonic() >= self._ate:
            self._ate = 0.0
            self.t.pausa()
            self.aviso("O temporizador parou a música.")
        pos, dur = self.t.posicao()
        texto = f"{pos:.1f} {dur:.1f}"
        if texto != self._tempo_ant:
            self._tempo_ant = texto
            self.ponte.emite("mus-tempo", {"pos": round(pos, 2), "dur": round(dur, 1)})

    def reenvia(self) -> None:
        self.fila_mudou()

    def aviso(self, texto: str, tom: str = "info") -> None:
        self.ponte.aviso(texto, tom)

    # ---- o que o tocador avisa ---------------------------------------------------------
    def tocando_mudou(self, sim: bool) -> None:
        self.ponte.musica_mudou(sim)

    def para_no_fim(self) -> bool:
        parar, self._no_fim = self._no_fim, False
        return parar

    def comecou(self, f: dict) -> None:
        """Registra no histórico da conta, como o site faz."""
        if (self._sessao and self._sessao["id"] == f["id"]) or not self.ad.account:
            return                                # trocar a qualidade não conta outra vez
        s = self._sessao = {"id": f["id"], "dados": None, "ouvido": 0.0, "pos": self.t.posicao()[0], "envio": 0.0}
        run_async(lambda: self.cliente.record_playback_start(f["id"]), on_done=lambda d: s.update(dados=d or None), on_error=lambda *_a: None)

    def andou(self, pos: float) -> None:
        s = self._sessao
        if s is None:
            return
        if 0 < pos - s["pos"] <= 4:
            s["ouvido"] += pos - s["pos"]
        s["pos"] = pos
        if s["dados"] and s["ouvido"] - s["envio"] >= 15:
            s["envio"] = s["ouvido"]
            dados, ouvido = s["dados"], s["ouvido"]
            run_async(lambda: self.cliente.record_playback_watchtime(dados, seconds=ouvido), on_error=lambda *_a: None)

    def acabou(self) -> None:
        s, self._sessao = self._sessao, None
        if s and s["dados"] and self.ad.account:
            run_async(lambda: self.cliente.record_playback_end(s["dados"], seconds=s["ouvido"]), on_error=lambda *_a: None)

    def conta_mudou(self) -> None:
        self._sessao = None

    def pausa(self) -> None:
        self.t.pausa()

    def encerrar(self) -> None:
        self.acabou()
        self._junta.stop()
        self._relogio.stop()
        t = self.t
        config.save_settings({**config.load_settings(), "music_volume": t.volume, "music_autoplay": t.continuar, "music_with_live": t.junto, "music_quality": t.qualidade})
        t.encerra()

    # ---- páginas -----------------------------------------------------------------------
    def _busca(self, ident: int, fn, depois=None) -> None:
        self.ponte._busca(ident, "youtube", lambda _ad: fn(self.cliente), depois)

    def m_mus_pagina(self, ident, tipo: str, ref: str = "", params: str = "") -> None:
        fazer = {
            "vitrine": lambda c: c.navega("FEmusic_home", params), "explorar": lambda c: c.navega("FEmusic_explore"),
            "biblioteca": lambda c: c.biblioteca(ref), "ouvidas": lambda c: c.ouvidas(),
            "navega": lambda c: c.paradas(params) if ref == "FEmusic_charts" else c.navega(ref, params),
        }[tipo]
        self._busca(ident, fazer)

    def m_mus_busca(self, ident, termo: str, filtro: str = "") -> None:
        link = ler_link(termo)
        if link:
            return self.ponte._responde(ident, {"link": link})
        if re.match(r"https?://\S+$", termo.strip(), re.I):
            raise ValueError("Este link não é do YouTube Music.")
        self._busca(ident, lambda c: {**c.busca(termo, filtro), "filtros": [[k, n] for k, n, _p in FILTROS]})

    def m_mus_sugere(self, ident, texto: str) -> None:
        self._busca(ident, lambda c: c.sugere(texto))

    def m_mus_mais(self, ident, ficha: str, busca: bool = False) -> None:
        self._busca(ident, lambda c: c.continua(ficha, busca))

    def _da_faixa(self, c: MusicClient, vid: str) -> dict:
        if vid not in self._abas:
            abas = c.fila(vid)["abas"]
            if len(self._abas) > 200:
                self._abas.clear()
            self._abas[vid] = abas
        return self._abas[vid]

    def m_mus_letra(self, ident, vid: str) -> None:
        def le(c):
            ref = self._da_faixa(c, vid).get("letra")
            return c.letra(ref) if ref else None
        self._busca(ident, le)

    def m_mus_relacionados(self, ident, vid: str) -> None:
        def le(c):
            ref = self._da_faixa(c, vid).get("relacionados")
            return c.navega(ref)["secoes"] if ref else []
        self._busca(ident, le)

    # ---- tocar -------------------------------------------------------------------------
    def m_mus_tocar(self, ident, faixa: dict | None = None, contexto: dict | None = None) -> None:
        """Uma música (começa na hora e a fila chega depois) ou uma lista inteira."""
        ctx, t = contexto or {}, self.t
        lista, params = str(ctx.get("lista") or "").removeprefix("VL"), str(ctx.get("params") or "")
        if faixa:
            vid = str(faixa["id"])
            if not re.fullmatch(r"[\w-]{11}", vid):
                raise ValueError("Música inválida.")
            t.toca(faixa, [faixa], origem=lista, vem_mais=True)
            if not lista and faixa.get("tipo") != "episodio":
                lista, params = "RDAMVM" + vid, MIX
            pede = {"video": vid, "lista": lista, "params": params}
        elif lista:
            pede = {"lista": lista, "params": ALEATORIO if ctx.get("aleatorio") else params}
        else:
            raise ValueError("Não há o que tocar aqui.")
        self._escolha += 1                          # duas listas pedidas em seguida: vale a última, e a música atual segue até ela chegar
        escolha, gen = self._escolha, t.gen_fila

        def veio(r: dict) -> None:
            if faixa:
                self._abas[faixa["id"]] = r["abas"]
            if escolha != self._escolha or (faixa and gen != t.gen_fila):
                return                            # a pessoa já escolheu outra coisa
            if faixa:
                t.completa(r)
                if r["gostei"] and t.atual and t.atual["id"] == faixa["id"]:
                    t.atual.update(gostei=r["gostei"], curte=r.get("curte") or "")
                    self.mudou()
            elif r["faixas"]:
                t.toca(None, r["faixas"], origem=r["lista"] or lista, mais=r["mais"], radio=r["radio"], indice=min(r["atual"], len(r["faixas"]) - 1))
            else:
                self.aviso("Esta lista não tem músicas que possam tocar.", "erro")

        if faixa:
            self.ponte._responde(ident)

            def falhou(msg: str, tb: str) -> None:              # a música toca mesmo sem a fila
                relatorio.registra_tela("Fila do YouTube Music", msg, tb)
                if gen == t.gen_fila:
                    t._chegou()
            run_async(lambda: self.cliente.fila(**pede), on_done=veio, on_error=falhou)
        else:
            self._busca(ident, lambda c: c.fila(**pede), veio)

    def m_mus_por(self, ident, item: dict, a_seguir: bool) -> None:
        """Tocar a seguir / Adicionar à fila: uma música, ou todas as de um álbum ou playlist."""
        def entra(faixas: list[dict]) -> None:
            if not faixas:
                return self.aviso("Não há músicas para adicionar.", "erro")
            self.t.poe(faixas, a_seguir)
            quantas = f"{len(faixas)} músicas" if len(faixas) > 1 else f"“{faixas[0]['titulo']}”"
            self.aviso(f"{quantas} {'a seguir' if a_seguir else 'no fim da fila'}.")
        if item.get("id"):
            entra([item])
            return self.ponte._responde(ident)
        self._busca(ident, lambda c: c.fila(lista=str(item.get("toca") or item.get("lista") or ""))["faixas"], entra)

    def m_mus_alterna(self, _id) -> None:
        self.t.alterna()

    def m_mus_proxima(self, _id) -> None:
        self.t.proxima()

    def m_mus_anterior(self, _id) -> None:
        self.t.anterior()

    def m_mus_posicao(self, _id, seg: float) -> None:
        self.t.busca(float(seg))
        self.mudou()

    def m_mus_pular(self, _id, seg: float) -> None:
        self.m_mus_posicao(0, self.t.posicao()[0] + float(seg))

    def m_mus_volume(self, _id, v: float) -> None:
        self.t.muda_volume(round(v))

    def m_mus_mudo(self, _id) -> None:
        self.t.alterna_mudo()

    def m_mus_ir(self, _id, uid: int) -> None:
        n = self.t._onde(int(uid))
        if n == self.t.i:
            self.t.alterna()
        else:
            self.t.vai(n)

    def m_mus_tirar(self, _id, uid: int) -> None:
        self.t.tira(int(uid))

    def m_mus_mover(self, _id, uid: int, para: int) -> None:
        self.t.move(int(uid), int(para))

    def m_mus_fechar(self, _id) -> None:
        self._ate, self._no_fim = 0.0, False
        self._escolha += 1
        self.t.limpa()

    def m_mus_aleatorio(self, _id) -> None:
        self.t.embaralha(not self.t.aleatorio)

    def m_mus_repetir(self, _id) -> None:
        self.t.repetir = {"nao": "tudo", "tudo": "uma", "uma": "nao"}[self.t.repetir]
        self.mudou()

    def m_mus_continuar(self, _id) -> None:
        self.t.continuar = not self.t.continuar
        self.mudou()

    def m_mus_junto(self, _id, sim: bool) -> None:
        if bool(sim) != self.t.junto:
            self.t.junto = bool(sim)
            self.ponte.junto_mudou()
            self.mudou()

    def m_mus_qualidade(self, _id, q: str) -> None:
        self.t.muda_qualidade(q)

    def m_mus_velocidade(self, _id, v: float) -> None:
        self.t.muda_velocidade(float(v))

    def m_mus_timer(self, _id, minutos) -> None:
        self._no_fim = minutos == "fim"
        self._ate = time.monotonic() + float(minutos) * 60 if not self._no_fim and minutos else 0.0
        if self._ate:
            self._relogio.start()
            self.aviso(f"A música para em {int(minutos)} minutos.")
        elif self._no_fim:
            self.aviso("A música para no fim desta faixa.")
        self.mudou()

    def m_mus_video(self, ident) -> None:
        """Abre o clipe no player de vídeo, no ponto em que a música está."""
        f = self.t.atual
        if f is None:
            return
        vid = f["id"] if f.get("video") or f.get("tipo") == "episodio" else f.get("par") or f["id"]
        artista = (f.get("artistas") or [{}])[0]
        req = StreamRequest(platform="youtube", kind="video", id=vid, url=f"https://www.youtube.com/watch?v={vid}", title=f["titulo"], channel=f.get("artista") or "",
                            channel_slug=artista.get("ref") or "", channel_id=artista.get("ref") or "", thumbnail=f.get("capa") or "",
                            chat={"video_id": vid, "channel_id": artista.get("ref") or "", "title": f["titulo"], "username": f.get("artista") or ""})
        pos = self.t.posicao()[0]
        if vid == f["id"] and pos > 3:            # o clipe costuma ter outra duração: só o mesmo áudio continua do ponto
            self.ponte._comecar_em[req.key()] = pos
        self.t.pausa()
        self.ponte._responde(ident, self.ponte._toca_na_atual(req))

    # ---- conta -------------------------------------------------------------------------
    def _marca(self, vid: str, **campos) -> None:
        for f in self.t.fila:
            if f["id"] == vid:
                f.update(campos)
        self.mudou()

    def m_mus_gostei(self, ident, vid: str, acao: str, alvo: str = "") -> None:
        """`alvo`: o vídeo em que o YouTube guarda a avaliação, quando não é o que toca (`curte`)."""
        self._busca(ident, lambda c: c.avalia(acao, video=alvo or vid),
                    lambda _r: self._marca(vid, gostei={"like": "LIKE", "dislike": "DISLIKE", "none": "INDIFFERENT"}[acao]))

    def m_mus_salvar_lista(self, ident, lista: str, sim: bool) -> None:
        self._busca(ident, lambda c: c.avalia("like" if sim else "none", lista=lista))

    def m_mus_ficha(self, ident, ficha: str) -> None:
        self._busca(ident, lambda c: c.ficha(ficha))

    def m_mus_inscrever(self, ident, canal: str, sim: bool) -> None:
        self._busca(ident, lambda c: c.inscreve(canal, sim), lambda v: self.ad._subscribed_cache.__setitem__(canal, v))

    def m_mus_playlists(self, ident, vid: str = "") -> None:
        self._busca(ident, lambda c: c.minhas_playlists(vid))

    def m_mus_criar(self, ident, nome: str, descricao: str, privacidade: str, video: str = "", lista: str = "") -> None:
        def faz(c):
            nova = c.cria_playlist(nome, descricao, privacidade, [video] if video else None)
            if lista:
                c.adiciona(nova, outra=lista)
            return nova
        self._busca(ident, faz)

    def m_mus_salvar_fila(self, ident, nome: str) -> None:
        videos = list(dict.fromkeys(f["id"] for f in self.t.fila))
        self._busca(ident, lambda c: c.cria_playlist(nome, videos=videos))

    def m_mus_editar(self, ident, lista: str, nome: str, descricao: str, privacidade: str) -> None:
        self._busca(ident, lambda c: c.edita_playlist(lista, nome, descricao, privacidade))

    def m_mus_apagar(self, ident, lista: str) -> None:
        self._busca(ident, lambda c: c.apaga_playlist(lista))

    def m_mus_adicionar(self, ident, lista: str, video: str = "", outra: str = "") -> None:
        self._busca(ident, lambda c: c.adiciona(lista, video, outra))

    def m_mus_remover(self, ident, lista: str, video: str, svid: str) -> None:
        self._busca(ident, lambda c: c.tira(lista, video, svid))

    def m_mus_ordenar(self, ident, lista: str, svid: str, antes_de: str) -> None:
        self._busca(ident, lambda c: c.move(lista, svid, antes_de))
