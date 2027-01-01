"""Ponte entre a página HTML e o motor do LiveView.

A página chama `chamar(metodo, argumentos_json, id)` e recebe tudo por um único sinal,
`evento(nome, dados_json)`. Cada comando é um método `m_*` da `Ponte`.
"""

from __future__ import annotations

import json
import math
import re
import time
import traceback

from .. import __version__, config, patrocinio, relatorio
from ..category_page import LANGUAGES
from ..multiview import SPEED_OPTIONS, MultiViewWidget
from ..platforms.base import StreamRequest
from ..platforms.kick import KickAdapter
from ..platforms.twitch import TwitchAdapter
from ..platforms.youtube import YouTubeAdapter
from ..playerpage import LIVE_CHECK_INTERVAL_MS, GlobalAdapter
from ..util import format_count
from ..updater import PreparedUpdate, ReleaseInfo, check_for_update, prepare_update
from ..workers import run_async
from ..workspace_kick import LANG_OPTIONS
from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from . import itens, youtube
from .conversa import Conversa
from .historico import HistoricoYouTube
from .musica import Musica
from .seguir import SeguirNoNavegador
from .sobre_video import SobreVideo

ERRO_SESSAO = re.compile(r"sess[aã]o.*expirou|unauth|forbidden|autenticad", re.I)


class Canal(QObject):
    """O único objeto que a interface enxerga.

    Fica separado da `Ponte` porque o PySide refaz o metaobjeto de um QObject quando um método
    dele é ligado a um sinal depois de criado; o QWebChannel então deixa de entregar os sinais.
    Não ligue métodos desta classe a sinal nenhum.
    """

    evento = Signal(str, str)

    def __init__(self, ponte) -> None:
        super().__init__(ponte)
        self._ponte = ponte

    @Slot(str, str, int)
    def chamar(self, metodo: str, argumentos: str, ident: int) -> None:
        self._ponte.chamar(metodo, argumentos, ident)


class Ponte(QObject):
    _baixou = Signal(int, str)      # vem da tarefa que baixa a atualização
    _abre_navegador = Signal(str, str, bool)      # vem da tarefa que segue o canal
    toastRequested = Signal(str)                  # os botões sobre o vídeo falam com a ponte por estes dois
    loginRequested = Signal(str)

    def __init__(self, janela, abrir: str = "") -> None:
        super().__init__(janela)
        self.canal = Canal(self)
        self.janela = janela
        self._abrir = itens.ler_abertura(abrir)
        self._validadas: set[str] = set()
        self._renovando: set[str] = set()
        self._renovou: dict[str, float] = {}
        self.registro = itens.Registro()
        self.adaptadores: dict = {}
        for classe in (KickAdapter, TwitchAdapter, YouTubeAdapter):
            ad = classe()
            try:
                ad.load_saved_account()
            except Exception:  # noqa: BLE001
                pass
            self.adaptadores[ad.id] = ad
        self.conversas: dict[int, Conversa] = {}
        self._no_chat: dict[int, tuple] = {}               # tela -> live ou vídeo que já mostrou o chat
        self._chats_fechados: set[int] = set()             # telas em que a pessoa fechou só o chat
        self._ocupadas: set[int] = set()
        self._marca_anuncio = bool(config.load_settings().get("mark_sponsors", True))
        self._anuncios: dict[str, list] = {}               # vídeo do YouTube -> trechos marcados no SponsorBlock
        self._pedidas: dict[int, tuple[str, int]] = {}     # tela -> qualidade pedida que ainda carrega
        self._estado_ant = self._tempo_ant = ""
        self._login_aberto = False
        self._stats = None
        self._versao: ReleaseInfo | None = None
        self._atualizacao: dict | None = None     # o que o botão do topo mostra
        self._procurando = self._procurou = False
        self._tour_decidido = False
        self._baixou.connect(self._progresso)
        self._navegador = SeguirNoNavegador(self)
        self._abre_navegador.connect(self._segue_no_navegador)
        self._navegador.confirmado.connect(self._seguiu)
        QGuiApplication.instance().applicationStateChanged.connect(self._foco)

        mv = self.mv = MultiViewWidget(GlobalAdapter(self.adaptadores), janela)
        mv._autohide_enabled = False
        mv._apply_autohide()
        mv.bar.hide()
        mv.hide()
        try:
            mv._volume = max(0, min(100, int(config.load_settings().get("volume", 100))))
        except (TypeError, ValueError, OverflowError):
            mv._volume = 100
        resolve = mv._run_resolve

        def resolve_do_inicio(*a, initial, start_pos, **k) -> None:
            # a gravação de uma live ainda no ar abriria no fim: o mpv só respeita um início explícito
            if initial and a[2].kind == "vod":
                start_pos = 0.6
            if initial:
                start_pos = self._comecar_em.pop(a[2].key(), start_pos)
            resolve(*a, initial=initial, start_pos=start_pos, **k)

        mv._run_resolve = resolve_do_inicio
        self._rele = QTimer(self)
        self._rele.setSingleShot(True)
        self._rele.timeout.connect(lambda: self.emite("historico", {}))
        self.historico = HistoricoYouTube(self.adaptadores["youtube"], self._rele.start)
        mv.streamStarted.connect(lambda _i, req, _p: self.historico.comecou(req))
        mv.playbackProgress.connect(lambda _i, req, seg: self.historico.andou(req, seg))
        mv.slotClosedByUser.connect(lambda _i, req, seg: self.historico.acabou(req, seg))
        mv.slotVideoFinished.connect(lambda _i, req, seg: self.historico.acabou(req, seg))
        falha = mv._on_resolve_error

        def troca_falhou(tela, geracao, *a, **k) -> None:       # a qualidade anterior continua tocando
            falha(tela, geracao, *a, **k)
            if self._pendente(mv.slots[tela]) and geracao == mv.slots[tela].generation:
                self._troca_acabou(tela)

        mv._on_resolve_error = troca_falhou
        mv.loadStarted.connect(self._carregando)
        mv.streamStarted.connect(lambda i, req, _p: self._comecou(i, req))
        mv.streamStarted.connect(lambda i, _r, _p: self._busca_anuncios(i))
        self._raid_final: dict | None = None      # a live acabou, mas o convite da raid continua valendo
        mv.slotClosed.connect(self._fechou)
        mv.streamEnded.connect(self._live_acabou)
        mv.streamEnded.connect(lambda *_a: itens.esquece_lives())
        mv.streamError.connect(lambda _i, m: self.aviso(m, "erro"))
        mv.streamError.connect(self._video_falhou)
        mv.streamReloaded.connect(lambda i, _p: self._troca_acabou(i))
        mv.streamError.connect(lambda i, _m: self._troca_acabou(i))
        mv.toastRequested.connect(self.aviso)
        mv.fullscreenRequested.connect(janela.alterna_cheia)
        mv.pipChanged.connect(self._pip_mudou)
        mv.pipReturned.connect(self._pip_voltou)
        mv.selectionChanged.connect(self._selecao)
        for sinal in (mv.streamReloaded, mv.emptyChanged):
            sinal.connect(self.agenda_estado)
        for s in mv.slots:
            s.activated.connect(lambda i: self.emite("clique", {"tela": i}))
            s.statusChanged.connect(lambda i, _s: QTimer.singleShot(0, lambda: self._so_audio(i)))
            for sinal in (s.statusChanged, s.player.pauseChanged, s.player.volumeChanged, s.player.muteChanged):
                sinal.connect(self.agenda_estado)

        self.toastRequested.connect(self.aviso)
        self.loginRequested.connect(lambda p: self.m_entrar(0, p))
        self.musica = Musica(self)
        self._mudo_pela_musica = self._tinha_som = False
        self._comecar_em: dict[str, float] = {}            # vídeo aberto pela música -> segundo em que ela estava
        self.sobre = SobreVideo(self)
        self.sobre.gostei.rated.connect(lambda v, g, n: self.emite("avaliou", {"id": v, "gostei": g, "curtidas": n}))

        self._junta = QTimer(self)
        self._junta.setSingleShot(True)
        self._junta.setInterval(40)
        self._junta.timeout.connect(self._envia_estado)
        self._relogio = QTimer(self)
        self._relogio.setInterval(500)
        self._relogio.timeout.connect(self._envia_tempo)
        self._vivas = QTimer(self)
        self._vivas.setInterval(LIVE_CHECK_INTERVAL_MS)
        self._vivas.timeout.connect(self._confere_lives)
        self._vivas.start()

    @staticmethod
    def _e_so_audio(s) -> bool:
        v = next((v for v in (s.plan.variants if s.plan else ()) if v.id == s.variant_id), None)
        return bool(v and (v.extra.get("audio_only") or "áudio" in v.label.lower()))

    def _so_audio(self, tela: int) -> None:
        s = self.mv.slots[tela]
        if s.occupied and s.status == "playing" and s.request is not None and self._e_so_audio(s):
            s._show_placeholder("Somente áudio", s.request.channel or s.request.title)

    # ---- saída ---------------------------------------------------------------
    def emite(self, nome: str, dados) -> None:
        self.canal.evento.emit(nome, json.dumps(dados, ensure_ascii=False))

    def aviso(self, texto: str, tom: str = "info") -> None:
        if texto:
            relatar = tom == "erro" and relatorio.registra_tela("Mensagem na tela", str(texto))
            self.emite("aviso", {"texto": str(texto)[:260], "tom": tom, "relatar": relatar})

    def agenda_estado(self, *_a) -> None:
        if not self._junta.isActive():
            self._junta.start()

    def _conta(self, ad) -> dict | None:
        if not ad.account:
            return None
        detalhe = str(ad.account_subtitle() or "").partition(" · ")[2]      # "YouTube · @canal" -> "@canal"
        return {"nome": ad.display_name(), "avatar": str(ad.account.get("avatar") or ""),
                "detalhe": detalhe}

    def _contas(self) -> dict:
        contas = {k: self._conta(ad) for k, ad in self.adaptadores.items()}
        return {**contas, "music": contas.get("youtube")}          # o YouTube Music é a mesma conta

    def _envia_estado(self) -> None:
        mv, telas = self.mv, []
        for s in mv.slots:
            if not s.occupied or s.request is None:
                continue
            r = s.request
            estado = "paused" if s.status == "playing" and s.player.paused else s.status
            telas.append({
                "tela": s.idx, "sel": s.idx == mv.selected, "estado": estado, "soaudio": self._e_so_audio(s), "erro": s.last_error,
                "id": str(r.id or ""), "titulo": r.title, "canal": r.channel or r.channel_slug, "plataforma": r.platform,
                "ref": r.channel_slug or r.channel_id, "avatar": r.avatar, "categoria": str(r.extra.get("category") or ""),
                "aovivo": bool(s.plan.is_live) if s.plan else r.live, "link": r.share_url(),
                "publico": f"{format_count(r.extra['viewers'])} assistindo" if r.kind == "live" and r.live and r.extra.get("viewers") else "",
                "chat": "aberto" if s.idx in self.conversas else "fechado" if s.idx in self._chats_fechados else "",
                "pronta": bool(s._started and s.plan and s.status not in ("error", "resolving", "loading")),
            })
        s = mv.selected_slot()
        plano = s.plan if s.occupied else None
        dados = {
            "telas": telas, "volume": mv._volume, "mudo": mv._muted, "destaque": mv.video_area.mode == "focus",
            "pip": mv.pip_active(), "cheia": self.janela.cheia, "barra": self.janela.barra_visivel, "some": self.janela.some,
            "qualidades": ([{"id": "", "nome": "Automática"}] + [{"id": v.id, "nome": v.label} for v in plano.variants]) if plano else [],
            "qualidade": self._qualidade(s) if plano else "", "trocando": bool(plano) and self._pendente(s),
            "audios": [{"id": a.id, "nome": a.label} for a in plano.audio_tracks] if plano else [],
            "audio": (s.audio_id or plano.selected_audio or "") if plano else "",
            "velocidades": list(SPEED_OPTIONS), "velocidade": float(s.speed or 1),
            "contas": self._contas(), "atualizacao": self._atualizacao,
            "marcaAnuncio": self._marca_anuncio, "anuncios": self._trechos_de_anuncio(s),
        }
        r = s.request if s.occupied else None
        self.janela.titulo((r.channel or r.channel_slug or r.title) if r else self.musica.titulo())
        self._um_som_so(s)
        texto = json.dumps(dados, ensure_ascii=False)
        if texto != self._estado_ant:
            self._estado_ant = texto
            self.canal.evento.emit("estado", texto)
        if telas and not self._relogio.isActive():
            self._relogio.start()
        elif not telas:
            self._relogio.stop()

    # ---- um som de cada vez: música e vídeo só tocam juntos se a pessoa escolher ----
    def _um_som_so(self, s) -> None:
        som = bool(s.occupied and s._started and s.status == "playing" and not s.player.paused and not self.mv._muted and self.mv._volume and not self.musica.t.junto)
        if som and not self._tinha_som and self.musica.tocando:
            self.musica.pausa()
        self._tinha_som = som

    def musica_mudou(self, tocando: bool) -> None:
        """A música começou ou parou: a live fica muda enquanto ela toca, e o vídeo gravado espera na pausa. Na opção de tocar junto, os dois seguem."""
        s = self.mv.selected_slot()
        if tocando and not self.musica.t.junto and s.occupied and s._started and s.plan is not None:
            if not s.plan.is_live:
                if not s.player.paused and s.status == "playing":
                    s.player.set_pause(True)
            elif not self.mv._muted:
                self.mv._toggle_mute()
                self._mudo_pela_musica = True
        elif not tocando:
            self._devolve_som()
        if tocando:
            self._tinha_som = True              # o player leva um instante para calar: isso não é um vídeo que começou
        self.agenda_estado()

    def junto_mudou(self) -> None:
        """A opção mudou com a música tocando: a live ganha ou perde o som na hora, e o vídeo com som pausa ao desligar."""
        s = self.mv.selected_slot()
        if self.musica.t.junto:
            self._devolve_som()
        elif self.musica.tocando and s.occupied and s.plan is not None and not self.mv._muted:
            self.musica_mudou(True)

    def _devolve_som(self) -> None:
        if self._mudo_pela_musica:
            self._mudo_pela_musica = False
            if self.mv._muted:
                self.mv._muted = False
                self.mv._apply_audio_routing()
                self.agenda_estado()

    def _envia_tempo(self) -> None:
        s = self.mv.selected_slot()
        if not s.occupied or (s.plan is not None and s.plan.is_live):
            return
        # sem vídeo aberto (carregando ou erro) não vale o tempo do anterior
        tempo = {"pos": int(s.player.time_pos or 0), "dur": int(s.player.duration or s.plan.duration or 0)} if s.plan else {"pos": 0, "dur": 0}
        texto = json.dumps(tempo)
        if texto != self._tempo_ant:
            self._tempo_ant = texto
            self.canal.evento.emit("tempo", texto)

    # ---- entrada ---------------------------------------------------------------
    def chamar(self, metodo: str, argumentos: str, ident: int) -> None:
        fn = getattr(self, "m_" + metodo, None) or getattr(self.musica, "m_" + metodo, None)
        try:
            args = json.loads(argumentos) if argumentos else []
            if fn is None:
                raise ValueError(f"comando desconhecido: {metodo}")
            fn(ident, *args)
        except Exception as exc:  # noqa: BLE001 - um comando ruim não derruba a janela
            if isinstance(exc, relatorio.DE_PROGRAMA):
                relatorio.registra(f"Comando {metodo}", exc, traceback.format_exc())
                return self._falha(ident, "O LiveView encontrou um problema.", relatar=True)
            self._falha(ident, str(exc))

    def _responde(self, ident: int, dados=None) -> None:
        if ident:
            self.emite("resposta", {"id": ident, "ok": True, "dados": dados})

    def _falha(self, ident: int, erro: str, relatar: bool = False) -> None:
        if re.search(r"not[ _]found", str(erro), re.I):
            erro = "Canal ou vídeo não encontrado."
        if ident:
            self.emite("resposta", {"id": ident, "ok": False, "erro": str(erro)[:300] or "Não foi possível carregar.",
                                    "relatar": relatar})

    def _busca(self, ident: int, plataforma: str, fn, depois=None) -> None:
        ad = self.adaptadores[plataforma]

        def falhou(msg, tb) -> None:
            if ad.account and ERRO_SESSAO.search(msg or ""):
                self._sessao_invalida(plataforma)
            self._falha(ident, msg, relatorio.registra_tela(f"Consulta ({ad.name})", msg, tb))

        def feito(dados) -> None:
            if depois is not None:
                depois(dados)
            self._responde(ident, dados)

        run_async(lambda: fn(ad), on_done=feito, on_error=falhou)

    # navegação
    def m_iniciar(self, ident) -> None:
        s = config.load_settings()
        abrir, self._abrir = self._abrir, None
        tour_ligado = self._tour_ligado(s)
        tour = tour_ligado and not abrir and not self._tour_decidido      # a página recarregada não repete o tour
        self._tour_decidido = True
        self._responde(ident, {
            "tour": tour, "tourLigado": tour_ligado,
            "versao": __version__, "abrir": {"tipo": abrir[0], "plataforma": abrir[1], "alvo": abrir[2]} if abrir else None,
            "plataforma": s.get("last_platform") if s.get("last_platform") in (*self.adaptadores, "music") else "kick",
            "plataformas": [*({"id": a.id, "nome": a.name, "cor": a.color} for a in self.adaptadores.values()),
                            {"id": "music", "nome": "YouTube Music", "cor": self.adaptadores["youtube"].color}],
            "largura": s.get("nova_chat_largura"), "semTopo": bool(s.get("nova_sem_topo")),
            "contas": self._contas(), "ordens": itens.ORDENS,
            "idiomas": [[v, n] for n, v in LANGUAGES], "idiomasDestaque": [[v, n] for n, v in LANG_OPTIONS],
        })
        if not self._procurou:
            self._procurou = True
            QTimer.singleShot(1800, lambda: self._procura_versao(False))
        self._estado_ant = ""
        self.agenda_estado()
        QTimer.singleShot(1200, self._le_salvos)
        self.musica.reenvia()
        self._mostra_conversa()          # a página pode ter sido recarregada com uma live aberta
        for i, p in enumerate(self.adaptadores):
            QTimer.singleShot(600 + 700 * i, lambda p=p: self._valida_sessao(p))

    @staticmethod
    def _tour_ligado(s: dict) -> bool:
        """O tour abre sozinho? Ligado para quem é novo; quem já usava o app só o vê pelo menu."""
        if "tour_on_start" not in s:
            novo = "last_platform" not in s           # gravado já na primeira abertura
            config.save_settings({**s, "tour_on_start": novo})
            return novo
        return bool(s["tour_on_start"])

    def m_tour(self, _id, sim: bool) -> None:
        config.save_settings({**config.load_settings(), "tour_on_start": bool(sim)})

    def m_plataforma(self, ident, plataforma: str) -> None:
        config.save_settings({**config.load_settings(), "last_platform": plataforma})
        self._responde(ident)

    def m_vitrine(self, ident, plataforma: str, idioma: str = "pt") -> None:
        self._busca(ident, plataforma, lambda ad: itens.vitrine(ad, self.registro, idioma))

    def m_categorias(self, ident, plataforma: str, cursor: str = "", termo: str = "") -> None:
        self._busca(ident, plataforma, lambda ad: itens.categorias(ad, cursor, termo))

    def m_lives_categoria(self, ident, plataforma: str, cat: dict, cursor: str, limite: int, idioma: str, ordem: str) -> None:
        self._busca(ident, plataforma, lambda ad: itens.lives_da_categoria(
            ad, self.registro, cat, cursor, max(1, min(100, int(limite))), idioma, ordem))

    def _foco(self, estado) -> None:
        if estado == Qt.ApplicationActive:
            self.emite("foco", {})

    def m_canal(self, ident, plataforma: str, ref: str) -> None:
        self._busca(ident, plataforma, lambda ad: itens.canal(ad, self.registro, ref))

    def m_seguidos(self, ident, plataforma: str) -> None:
        self._busca(ident, plataforma, lambda ad: itens.seguidos(ad, self.registro))

    # YouTube
    def m_lista_yt(self, ident, tipo: str) -> None:
        self._busca(ident, "youtube", lambda ad: youtube.lista(ad, self.registro, tipo, self.historico))

    def m_assunto(self, ident, token: str) -> None:
        self._busca(ident, "youtube", lambda ad: youtube.assunto(ad, self.registro, token))

    def m_detalhes(self, ident, vid: str) -> None:
        self._busca(ident, "youtube", lambda ad: youtube.detalhes(ad, self.registro, vid),
                    lambda d: self.sobre.gostei.anota(vid, d["gostei"], d["curtidas"]))

    def m_avaliar(self, ident, vid: str, acao: str) -> None:
        self._busca(ident, "youtube", lambda ad: youtube.avalia(ad, vid, acao),
                    lambda d: self.sobre.gostei.anota(vid, d["gostei"], d["curtidas"]))

    def m_salvar(self, ident, vid: str, salvar: bool) -> None:
        def faz(ad) -> list[str]:
            ad.set_watch_later(vid, salvar)
            return sorted(ad._later_ids)
        self._busca(ident, "youtube", faz)

    def _le_salvos(self) -> None:
        """Lê uma vez a lista Assistir mais tarde, para os cartões mostrarem o que já está salvo."""
        ad = self.adaptadores["youtube"]
        if ad.account:
            run_async(ad.watch_later, on_done=lambda _i: self.emite("depois", {"ids": sorted(ad._later_ids)}), on_error=lambda *_a: None)
        else:
            self.emite("depois", {"ids": []})

    def m_buscar(self, ident, plataforma: str, termo: str, so_vivo: bool = False) -> None:
        link = itens.ler_link(termo)
        if link and link[0] == "video":
            self._busca(ident, link[1], lambda ad: {"abrir": itens.video_do_link(ad, self.registro, link[2])["chave"]})
        elif link:
            self._responde(ident, {"canal": {"plataforma": link[1], "ref": link[2]}})
        elif re.match(r"https?://\S+$", termo.strip(), re.I):
            raise ValueError("Este link não é de um canal, live ou vídeo que o LiveView consiga abrir.")
        else:
            self._busca(ident, plataforma, lambda ad: itens.buscar(ad, self.registro, termo, so_vivo))

    def m_seguir(self, ident, plataforma: str, ref: str, seguir: bool) -> None:
        def faz(ad):
            if plataforma == "youtube":
                return bool(ad.set_subscription(ref, seguir))
            alvo = ad.get_channel(ref).get("id") if plataforma == "twitch" else ref
            try:
                (ad.follow if seguir else ad.unfollow)(str(alvo))
            except Exception as exc:  # noqa: BLE001
                if not getattr(exc, "blocked", False):
                    raise
                self._abre_navegador.emit(plataforma, ref, seguir)
                return None              # a resposta vem depois do clique no navegador
            return seguir
        self._busca(ident, plataforma, faz)

    def _segue_no_navegador(self, plataforma: str, ref: str, seguir: bool) -> None:
        self.aviso(self._navegador.abre(self.adaptadores[plataforma], ref, seguir))

    def _seguiu(self, plataforma: str, ref: str, seguindo: bool) -> None:
        self.emite("seguiu", {"plataforma": plataforma, "ref": ref, "seguindo": seguindo})
        self.aviso(f"Agora você segue {ref}." if seguindo else f"Você deixou de seguir {ref}.")

    # reprodução
    def m_tocar(self, ident, chave: str, nova: bool = False) -> None:
        item = self.registro.pega(chave)
        if item is None:
            raise ValueError("Esse item não está mais na lista. Atualize a página.")
        req = self.adaptadores[item["platform"]].request_from_item(item)
        tela = self.mv.add_to_multiview(req) if nova else self._toca_na_atual(req)
        self.agenda_estado()
        self._responde(ident, tela)

    def m_raid(self, ident, tela: int, chave: str) -> None:
        """Vai para a live que recebeu a raid, na mesma tela da que mandou."""
        c = self.conversas.get(int(tela))
        raid = next((r for r in (c.raid if c else None, self._raid_final) if r and r["chave"] == chave), None)
        if raid is None:
            raise ValueError("Essa raid não está mais disponível.")
        req = self.adaptadores[raid["plataforma"]].request_from_item({
            "platform": raid["plataforma"], "kind": "live", "live": True, "id": raid["video"],
            "channel_slug": raid["destino"], "channel": raid["nome"]})
        aberta = self.mv.find_slot_for_request(req)
        if c is not None and c.raid is raid and aberta is None:
            tela = self.mv.load_stream(req, slot=int(tela))
        else:
            tela = self._toca_na_atual(req)
        self.agenda_estado()
        self._responde(ident, tela)

    def _live_acabou(self, tela: int, motivo: str = "") -> None:
        c = self.conversas.get(tela)
        if c is None or not c.raid:
            return self.aviso(motivo or "A live terminou.")
        self._raid_final = c.raid             # o chat fecha com a live; o convite fica no aviso
        self.emite("raid", {"tela": tela, "chave": c.raid["chave"], "nome": c.raid["nome"]})

    def _toca_na_atual(self, req) -> int | None:
        aberta = self.mv.find_slot_for_request(req)
        if aberta is not None and self.mv.slots[aberta].status not in ("error", "ended"):
            self.mv.select_slot(aberta)
            return aberta
        return self.mv.load_stream(req)

    def m_selecionar(self, _id, tela: int) -> None:
        self.mv.select_slot(int(tela))

    def m_fechar(self, _id, tela: int) -> None:
        self.mv.close_slot(int(tela))

    def m_fechar_todas(self, _id) -> None:
        for s in self.mv.slots:
            if s.occupied:
                self.mv.close_slot(s.idx)

    def _video_falhou(self, tela: int, _motivo: str = "") -> None:
        """A próxima tentativa, pelo botão ou pelo cartão, busca um link novo."""
        req = self.mv.slots[int(tela)].request
        if req is not None and req.platform in self.adaptadores:
            self.adaptadores[req.platform].esquece_links()
            itens.esquece_lives()

    def m_recarregar(self, _id, tela: int) -> None:
        s = self.mv.slots[int(tela)]
        self._video_falhou(tela)
        if s.occupied and s.plan is not None and s.status not in ("error", "ended", "resolving"):
            pedida, trocando = self._qualidade(s) or None, self._pendente(s)
            self.mv.reload_slot(int(tela), variant_id=pedida, audio_id=None, variant_changed=trocando)   # mantém qualidade e posição
            if trocando:
                self._pedidas[s.idx] = (pedida or "", s.generation)
        elif s.occupied and s.request is not None:
            self.mv.load_stream(s.request, slot=int(tela))

    def m_pausar(self, _id) -> None:
        self.mv._toggle_play()
        self.agenda_estado()

    def m_mudo(self, _id) -> None:
        self._mudo_pela_musica = False             # a escolha agora é da pessoa
        self.mv._toggle_mute()
        self.agenda_estado()

    def m_segura_barra(self, _id, ms: float) -> None:
        self.janela.segura_barra(int(ms))

    def m_volume(self, _id, valor: float) -> None:
        self.mv._on_volume_slider(max(0, min(100, round(valor))))
        self.agenda_estado()

    def m_volume_passo(self, ident, passo: float) -> None:
        self.m_volume(ident, self.mv._volume + passo)

    def m_posicao(self, _id, segundos: float) -> None:
        s = self.mv.selected_slot()
        if s.occupied and s._started and s.plan and not s.plan.is_live and math.isfinite(segundos):
            self.mv.seek_slot(s, float(segundos))

    def m_pular(self, _id, segundos: float) -> None:
        self.mv._seek_relative(float(segundos))

    def m_rever(self, _id) -> None:
        self.mv._replay_selected()

    def _pendente(self, s) -> bool:
        """Há uma troca de qualidade carregando? (outra abertura na mesma tela muda a geração)"""
        return self._pedidas.get(s.idx, ("", -1))[1] == s.generation

    def _qualidade(self, s) -> str:
        return self._pedidas[s.idx][0] if self._pendente(s) else s.variant_id or ""

    def _troca_acabou(self, tela: int) -> None:
        self._pedidas.pop(tela, None)
        self.agenda_estado()

    def m_qualidade(self, _id, valor: str) -> None:
        s = self.mv.selected_slot()
        if not s.occupied or s.plan is None:
            return
        if s.status in ("error", "ended"):
            return self.aviso("Use “Recarregar” antes de trocar a qualidade.", "erro")
        if valor != self._qualidade(s):
            self.mv.reload_slot(s.idx, variant_id=valor or None, audio_id=s.audio_id, variant_changed=True)
            self._pedidas[s.idx] = (valor, s.generation)
            self.agenda_estado()

    def m_audio(self, _id, valor: str) -> None:
        s = self.mv.selected_slot()
        if valor != s.audio_id:
            pedida, trocando = self._qualidade(s) or None, self._pendente(s)
            self.mv.reload_slot(s.idx, variant_id=pedida, audio_id=valor, variant_changed=trocando, audio_changed=True)
            if trocando:
                self._pedidas[s.idx] = (pedida or "", s.generation)

    def m_velocidade(self, _id, valor: float) -> None:
        self.mv._on_speed_changed(SPEED_OPTIONS.index(float(valor)))
        self.agenda_estado()

    def m_destaque(self, _id) -> None:
        self.mv._toggle_layout_mode()
        self.agenda_estado()

    def m_pip(self, _id) -> None:
        self.mv.toggle_pip()

    def _pip_mudou(self, ativo: bool) -> None:
        if ativo:
            self.janela.sai_da_cheia()          # em tela cheia só sobraria o aviso no lugar do vídeo
        self.agenda_estado()

    def _pip_voltou(self) -> None:
        self.janela.traz_para_frente()
        self.emite("clique", {})                # mostra o player

    def m_estatisticas(self, _id) -> None:
        if self._stats is not None and self._stats.isVisible():
            self._stats.hide()
        elif self.mv.is_empty():
            self.aviso("Abra uma live para ver as estatísticas nerds.")
        else:
            if self._stats is None:
                from ..statspopup import StatsPopup
                from ..theme import build_qss
                self._stats = StatsPopup(self, self.janela)
                self._stats.setStyleSheet(build_qss())
            self._stats.show_for(self.janela)

    # a janela de estatísticas enxerga a ponte como o PlayerController da interface atual
    @property
    def adapters(self) -> dict:
        return self.adaptadores

    def selected_request(self):
        return self.mv.selected_request()

    def m_cheia(self, _id) -> None:
        if not self.janela.cheia and self.mv.pip_active():
            self.mv.close_pip()
        self.janela.alterna_cheia()

    def m_video(self, _id, x: float, y: float, w: float, h: float, visivel: bool, no_player: bool = True) -> None:
        self.janela.posiciona_video(x, y, w, h, visivel)
        self.janela.vigia_barra(visivel and no_player)
        self.sobre.acompanha(self.mv.isVisible())

    def m_some_barra(self, _id, sim: bool) -> None:
        config.save_settings({**config.load_settings(), "controls_autohide": bool(sim)})     # a mesma escolha da interface atual
        self.janela.some = bool(sim)
        self.janela.vigia_barra()
        self.agenda_estado()

    # ---- anúncio dentro do vídeo --------------------------------------------------
    @staticmethod
    def _pode_ter_anuncio(s) -> bool:
        return bool(s.occupied and s.request is not None and s.request.platform == "youtube" and s.request.id
                    and s.plan is not None and not s.plan.is_live)

    def _busca_anuncios(self, tela: int) -> None:
        s = self.mv.slots[tela]
        if not self._marca_anuncio or not self._pode_ter_anuncio(s) or s.request.id in self._anuncios:
            return
        vid = str(s.request.id)

        def veio(segmentos) -> None:
            if len(self._anuncios) >= 100:
                self._anuncios.clear()
            self._anuncios[vid] = segmentos
            self.agenda_estado()

        # sem resposta o vídeo toca igual, só sem a marca; reabrir tenta de novo
        run_async(lambda: patrocinio.busca(vid), on_done=veio, on_error=lambda *_a: None)

    def _trechos_de_anuncio(self, s) -> list:
        if not self._marca_anuncio or not self._pode_ter_anuncio(s):
            return []
        return patrocinio.trechos(self._anuncios.get(str(s.request.id), []), float(s.plan.duration or 0))

    def m_marca_anuncio(self, _id, sim: bool) -> None:
        self._marca_anuncio = bool(sim)
        config.save_settings({**config.load_settings(), "mark_sponsors": self._marca_anuncio})
        for s in self.mv.slots:
            self._busca_anuncios(s.idx)
        self.agenda_estado()

    def m_sem_topo(self, _id, sim: bool) -> None:
        config.save_settings({**config.load_settings(), "nova_sem_topo": bool(sim)})

    def m_link(self, _id, url: str) -> None:
        if str(url).startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(url))

    def m_copiar(self, _id, texto: str) -> None:
        from PySide6.QtWidgets import QApplication
        if texto:
            QApplication.clipboard().setText(str(texto))
        self.aviso("Link copiado." if texto else "Esta tela não tem link para copiar.")

    # atualização
    def m_procurar_versao(self, _id) -> None:
        self._procura_versao(True)

    def _procura_versao(self, pedida: bool) -> None:
        if self._procurando or (self._atualizacao or {}).get("fase") in ("baixando", "pronta"):
            return
        self._procurando = True
        if pedida:
            self.aviso("Buscando atualizações…")

        def feito(versao) -> None:
            self._procurando = False
            self._versao = versao if isinstance(versao, ReleaseInfo) else None
            self._atualizacao = {"fase": "nova", "versao": self._versao.version} if self._versao else None
            self.agenda_estado()
            if pedida:
                self.aviso(f"Nova versão disponível: v{self._versao.version}" if self._versao
                           else f"O LiveView está na última versão! (v{__version__})")

        def falhou(msg, _tb) -> None:
            self._procurando = False
            if pedida:
                self.aviso(f"Não foi possível verificar atualizações: {msg}", "erro")

        run_async(lambda: check_for_update(__version__), on_done=feito, on_error=falhou)

    def m_atualizar_app(self, _id) -> None:
        versao = self._versao
        if versao is None or (self._atualizacao or {}).get("fase") in ("baixando", "pronta"):
            return
        self._progresso(0, "Preparando atualização…")
        run_async(lambda: prepare_update(versao, progress=self._baixou.emit),
                  on_done=self._atualizacao_pronta, on_error=lambda msg, _tb: self._atualizacao_falhou(msg))

    def m_dispensar_versao(self, _id) -> None:
        if (self._atualizacao or {}).get("fase") in ("nova", "erro"):
            self._atualizacao = None
            self.agenda_estado()

    def _progresso(self, pct: int, texto: str) -> None:
        if (self._atualizacao or {}).get("fase") != "pronta" and self._versao is not None:
            self._atualizacao = {"fase": "baixando", "versao": self._versao.version, "pct": max(0, min(100, pct)), "texto": texto}
            self.agenda_estado()

    def _atualizacao_falhou(self, msg: str) -> None:
        self._atualizacao = {"fase": "erro", "versao": self._versao.version if self._versao else "", "texto": str(msg)}
        self.agenda_estado()
        self.aviso(f"Falha ao atualizar: {msg}", "erro")

    def _atualizacao_pronta(self, plano) -> None:
        if not isinstance(plano, PreparedUpdate):
            self._atualizacao_falhou("Falha inesperada ao preparar a atualização.")
            return
        self._atualizacao = {"fase": "pronta", "versao": plano.version}
        self.agenda_estado()
        self.aviso("Atualização baixada. O LiveView vai reiniciar na nova versão…")
        QTimer.singleShot(450, lambda: self._reinicia(plano))

    def _reinicia(self, plano) -> None:
        try:
            plano.launch()
        except Exception as exc:  # noqa: BLE001
            self._atualizacao_falhou(str(exc))
            return
        self.janela.close()
        app = QCoreApplication.instance()
        if app is not None:
            app.quit()

    # contas
    def m_entrar(self, _id, plataforma: str) -> None:
        plataforma = "youtube" if plataforma == "music" else plataforma
        QTimer.singleShot(0, lambda: self._login(plataforma))   # exec() fora da chamada da interface

    def _login(self, plataforma: str) -> None:
        if self._login_aberto:
            return
        from ..auth import LoginDialog
        ad = self.adaptadores[plataforma]
        self._login_aberto = True
        self.janela.sai_da_cheia()
        dlg = LoginDialog(ad.login_spec(), self.janela, loader=self.janela.loader)
        dlg.authenticated.connect(self._entrou)
        try:
            dlg.exec()
        finally:
            self._login_aberto = False
            dlg.deleteLater()

    def _entrou(self, plataforma: str, credenciais: dict, conta: dict) -> None:
        ad = self.adaptadores[plataforma]
        try:
            ad.apply_login(credenciais, conta)
        except Exception as exc:  # noqa: BLE001
            self.aviso(f"Login aceito, mas a sessão não foi salva: {exc}", "erro")
        self._conta_mudou(plataforma)
        detalhe = (self._conta(ad) or {}).get("detalhe")
        self.aviso(f"Conectado ao {ad.name} como {ad.display_name()}" + (f" · {detalhe}" if detalhe else ""))

    def m_sair(self, _id, plataforma: str) -> None:
        plataforma = "youtube" if plataforma == "music" else plataforma
        self.adaptadores[plataforma].logout()
        self._conta_mudou(plataforma)
        self.aviso(f"Você saiu da conta {self.adaptadores[plataforma].name}.")

    def _valida_sessao(self, plataforma: str) -> None:
        """Confere uma vez por execução se a conta salva ainda vale (igual à interface atual)."""
        ad = self.adaptadores[plataforma]
        if ad.account is None or plataforma in self._validadas:
            return
        self._validadas.add(plataforma)
        antes = ad.account

        def feito(conta) -> None:
            if ad.account is not antes:
                return                       # entrou ou saiu enquanto a conferência rodava
            if isinstance(conta, dict) and conta:
                ad.account = conta
                if conta != antes:
                    self._conta_mudou(plataforma)
            else:
                self._sessao_expirou(plataforma)

        run_async(ad.validate_session, on_done=feito, on_error=lambda *_a: self._validadas.discard(plataforma))

    def _sessao_invalida(self, plataforma: str) -> None:
        """Um pedido foi recusado: tenta renovar a sessão antes de pedir novo login."""
        ad = self.adaptadores[plataforma]
        if not ad.account or plataforma in self._renovando or time.monotonic() - self._renovou.get(plataforma, -1e9) < 60:
            return                           # acabou de ser confirmada: a recusa é só daquele pedido
        self._renovando.add(plataforma)
        antes = ad.account

        def feito(ok) -> None:
            self._renovando.discard(plataforma)
            if ok and ad.account:
                self._renovou[plataforma] = time.monotonic()
                if plataforma == "youtube":          # só nele a renovação troca a credencial
                    self._conta_mudou(plataforma)
            elif ad.account is antes:
                self._sessao_expirou(plataforma)

        def falhou(*_a) -> None:
            self._renovando.discard(plataforma)
            if ad.account is antes:
                self.aviso(f"Não foi possível renovar agora a sessão do {ad.name}. Tentando de novo na próxima ação.", "erro")

        run_async(ad.recover_session, on_done=feito, on_error=falhou)

    def _sessao_expirou(self, plataforma: str) -> None:
        self.adaptadores[plataforma].logout()
        self._conta_mudou(plataforma)
        self.aviso(f"Sua sessão do {self.adaptadores[plataforma].name} expirou. Entre na sua conta novamente.", "erro")

    def _conta_mudou(self, plataforma: str) -> None:
        for c in list(self.conversas.values()):
            if c.adapter.platform == plataforma:
                req = self.mv.slots[c.tela].request
                if req is not None:
                    self._abre_conversa(c.tela, req)
        self._junta.stop()
        self._envia_estado()                 # a página precisa saber da conta antes de refazer as listas
        if plataforma == "youtube":
            self.historico.limpa()
            self._le_salvos()
            self.sobre.gostei.invalidate()
            self.musica.conta_mudou()
        self.emite("conta", {"plataforma": plataforma})

    # ---- chat --------------------------------------------------------------------
    def _carregando(self, tela: int, _req) -> None:
        if tela == self.mv.selected:
            if not self.musica.t.junto:
                self.musica.pausa()
            self._devolve_som()
        self._fecha_conversa(tela)
        self._mostra_conversa()
        self._envia_tempo()
        self.agenda_estado()

    def _selecao(self, _tela: int) -> None:
        if self._stats is not None:
            self._stats.on_selection_changed()
        self._tempo_ant = ""
        self._mostra_conversa()
        self.agenda_estado()

    def _comecou(self, tela: int, req: StreamRequest) -> None:
        if tela in self._chats_fechados and self._no_chat.get(tela) == self._chave(req):
            return                       # recarregou: o chat que a pessoa fechou continua fechado
        self._chats_fechados.discard(tela)
        self._abre_conversa(tela, req)
        self._chat_novo(tela, req)

    @staticmethod
    def _chave(req: StreamRequest) -> tuple:
        return req.platform, req.kind, req.id or req.channel_slug

    def m_fechar_chat(self, _ident, tela: int) -> None:
        if tela in self.conversas:
            self._chats_fechados.add(tela)
            self._fecha_conversa(tela)
            self._mostra_conversa()
            self.agenda_estado()

    def m_abrir_chat(self, _ident, tela: int) -> None:
        s = self.mv.slots[tela]
        self._chats_fechados.discard(tela)
        if s.occupied and s.request is not None:
            self._abre_conversa(tela, s.request)
        self.agenda_estado()

    def _chat_novo(self, tela: int, req: StreamRequest) -> None:
        """Uma live nova sempre mostra o chat; recarregar a mesma respeita o chat oculto."""
        chave = self._chave(req)
        if self._no_chat.get(tela) != chave:
            self._no_chat[tela] = chave
            if tela in self.conversas:
                self.emite("chat-novo", {})

    def _fechou(self, tela: int) -> None:
        self._no_chat.pop(tela, None)
        self._chats_fechados.discard(tela)
        self._fecha_conversa(tela)
        self._mostra_conversa()
        if self.mv.is_empty():
            self.janela.sai_da_cheia()
        self.agenda_estado()

    def _fecha_conversa(self, tela: int) -> None:
        c = self.conversas.pop(tela, None)
        if c is not None:
            c.fechar()

    def _abre_conversa(self, tela: int, req: StreamRequest) -> None:
        self._fecha_conversa(tela)
        ad = self.adaptadores[req.platform]
        try:
            chat = ad.create_chat(req)
        except Exception:  # noqa: BLE001
            chat = None
        if chat is not None:
            canal = req.chat.get("channel")
            canal = dict(canal if isinstance(canal, dict) else req.chat)
            for k, v in {"slug": req.channel_slug, "username": req.channel or req.channel_slug,
                         "title": req.title, "id": req.channel_id}.items():
                if not canal.get(k):
                    canal[k] = v
            if req.platform == "youtube":
                canal["video_id"] = canal.get("video_id") or req.id
                canal["channel_id"] = canal.get("channel_id") or req.channel_id
            c = Conversa(tela, chat, canal, ad.account, self)
            self.conversas[tela] = c
            c.novas.connect(lambda t, m: self._se_atual(t, "chat", {"tela": t, "novas": m}))
            c.apagada.connect(lambda t, i: self._se_atual(t, "chat-apaga", {"tela": t, "id": i}))
            c.limpa.connect(lambda t: self._se_atual(t, "chat-limpa", {"tela": t}))
            c.mudou.connect(self._resumo)
            c.encerrada.connect(self._chat_acabou)
            c.sessaoInvalida.connect(lambda _m, p=req.platform: self._sessao_invalida(p))
            c.aviso.connect(lambda m: self.aviso(m, "erro"))
            c.devolve.connect(self._devolve_texto)
        if tela == self.mv.selected:
            self._mostra_conversa()

    def _devolve_texto(self, tela: int, texto: str = "") -> None:
        """O que não foi enviado volta para o campo; com outra tela na frente, espera a vez."""
        c = self.conversas.get(tela)
        if c is None:
            return
        c.por_devolver = f"{c.por_devolver} {texto}".strip()
        if c.por_devolver and tela == self.mv.selected:
            texto, c.por_devolver = c.por_devolver, ""
            self.emite("chat-devolve", {"tela": tela, "texto": texto})

    def _se_atual(self, tela: int, nome: str, dados: dict) -> None:
        if tela == self.mv.selected:
            self.emite(nome, dados)

    def _resumo(self, tela: int) -> None:
        c = self.conversas.get(tela)
        if c is not None:
            self._se_atual(tela, "chat-info", c.resumo())

    def _mostra_conversa(self) -> None:
        c = self.conversas.get(self.mv.selected)
        for outra in self.conversas.values():
            outra.na_tela(outra is c)
        self.emite("chat-abre", {**c.resumo(), "mensagens": c.mensagens()} if c else None)
        if c is not None:
            self._devolve_texto(c.tela)

    def _chat_acabou(self, tela: int, motivo: str) -> None:
        s = self.mv.slots[tela]
        if s.occupied and s.plan is not None and s.plan.is_live and s.request.kind == "live":
            self.mv.end_live_slot(tela, motivo)
        else:
            QTimer.singleShot(0, lambda: (self._fecha_conversa(tela), self._mostra_conversa()))

    def m_enviar(self, ident, texto: str) -> None:
        c = self.conversas.get(self.mv.selected)
        if c is None or not c.conta:
            raise ValueError("Entre na sua conta para participar do chat.")
        c.enviar(str(texto))
        self._responde(ident)

    def m_emotes(self, ident) -> None:
        c = self.conversas.get(self.mv.selected)
        self._responde(ident, c.emotes() if c else [])

    def m_relatar(self, _ident) -> None:
        relatorio.abre(self.janela, "nova")

    def m_partes(self, ident, texto: str) -> None:
        c = self.conversas.get(self.mv.selected)
        self._responde(ident, c.partes(str(texto)) if c else None)

    def m_esconder_fixada(self, _ident) -> None:
        if c := self.conversas.get(self.mv.selected):
            c.esconde_fixada()

    def m_votar(self, _ident, opcao: int) -> None:
        if c := self.conversas.get(self.mv.selected):
            c.votar(int(opcao))

    def m_esconder_enquete(self, _ident) -> None:
        if c := self.conversas.get(self.mv.selected):
            c.esconde_enquete()

    def m_largura(self, _ident, px: int) -> None:
        config.save_settings({**config.load_settings(), "nova_chat_largura": max(300, min(460, int(px)))})

    # ---- lives que terminam ------------------------------------------------------
    def _confere_lives(self) -> None:
        for i, s in enumerate(self.mv.slots):
            if not s.occupied or s.request is None or s.request.kind != "live" or i in self._ocupadas:
                continue
            if s.status == "waiting":            # agendada: ainda não está no ar, e a própria tela espera por ela
                continue
            ad, req, g = self.adaptadores[s.request.platform], s.request, s.generation
            self._ocupadas.add(i)

            def feito(viva, i=i, req=req, g=g) -> None:
                self._ocupadas.discard(i)
                t = self.mv.slots[i]
                if viva is False and t.occupied and t.generation == g and t.request is req:
                    self.mv.end_live_slot(i)

            run_async(lambda ad=ad, req=req: ad.is_live(req), on_done=feito,
                      on_error=lambda *_a, i=i: self._ocupadas.discard(i))

    def encerrar(self) -> None:
        for t in (self._junta, self._relogio, self._vivas, self._rele):
            t.stop()
        self._navegador.para()
        self.sobre.encerrar()
        self.musica.encerrar()
        if self._stats is not None:
            self._stats.hide()
        config.save_settings({**config.load_settings(), "volume": self.mv._volume})
        for tela in list(self.conversas):
            self._fecha_conversa(tela)
        self.mv.shutdown()
        try:
            from ..adblock import shutdown_proxy
            shutdown_proxy()
        except Exception:  # noqa: BLE001
            pass
