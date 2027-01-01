"use strict";
const $ = id => document.getElementById(id);
const ICONES = {
  play: "M7 4l13 8-13 8z", pausa: "M6 4h4v16H6zM14 4h4v16h-4z", rever: "M12 5V1L6 6l6 5V7a5.5 5.5 0 11-5.5 5.5H4A8 8 0 1012 5z",
  som: "M4 9v6h4l6 5V4L8 9zM17 8a5 5 0 010 8z", mudo: "M4 9v6h4l6 5V4L8 9zM16 9.4L17.4 8 20 10.6 22.6 8 24 9.4 21.4 12 24 14.6 22.6 16 20 13.4 17.4 16 16 14.6 18.6 12z",
  grade: "M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z", destaque: "M3 4h12v16H3zM17 4h4v4.6h-4zM17 9.7h4v4.6h-4zM17 15.4h4V20h-4z",
  chat: "M3 4h18v13H9l-6 4z", cheia: "M4 4h6v2.5H6.5V10H4zM14 4h6v6h-2.5V6.5H14zM4 14h2.5v3.5H10V20H4zM17.5 14H20v6h-6v-2.5h3.5z",
  fechar: "M5 6.8L6.8 5 12 10.2 17.2 5 19 6.8 13.8 12 19 17.2 17.2 19 12 13.8 6.8 19 5 17.2 10.2 12z", mais: "M10.7 4h2.6v6.7H20v2.6h-6.7V20h-2.6v-6.7H4v-2.6h6.7z",
  voltar: "M15.5 4L18 6.4 12.4 12l5.6 5.6-2.5 2.4L7.5 12z", atualizar: "M12 4a8 8 0 107.7 10h-2.7A5.5 5.5 0 1112 6.5c1.5 0 2.9.6 3.9 1.6L13 11h7V4l-2.3 2.3A8 8 0 0012 4z",
  ajustes: "M4 6h9v2.5H4zM17 6h3v2.5h-3zM13.5 4H16v6.5h-2.5zM4 15.5h3V18H4zM11 15.5h9V18h-9zM7.5 13.5H10V20H7.5z",
  emoji: "M12 3a9 9 0 100 18 9 9 0 000-18zM8.5 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3zM15.5 8.5a1.5 1.5 0 110 3 1.5 1.5 0 010-3zM7.5 14h9a4.7 4.7 0 01-9 0z",
  pip: "M3 4h18v7h-2.5V6.5h-13v11H11V20H3zM13 13h8v7h-8z", stats: "M4 11h4v9H4zM10 4h4v16h-4zM16 14h4v6h-4z",
  baixar: "M10.7 3h2.6v9l3.3-3.3 1.9 1.9L12 17.1l-6.5-6.5 1.9-1.9 3.3 3.3zM5 18.5h14V21H5z",
  gostei: "M1 21h4V9H1zM23 10a2 2 0 00-2-2h-6.3l1-4.6v-.3a1.5 1.5 0 00-.5-1L14.2 1 7.6 7.6A2 2 0 007 9v10a2 2 0 002 2h9a2 2 0 001.8-1.2l3-7a2 2 0 00.2-.8z",
  naogostei: "M23 3h-4v12h4zM1 14a2 2 0 002 2h6.3l-1 4.6v.3a1.5 1.5 0 00.5 1l1 1.1 6.6-6.6A2 2 0 0017 15V5a2 2 0 00-2-2H6a2 2 0 00-1.8 1.2l-3 7A2 2 0 001 12z",
  depois: "M12 3a9 9 0 100 18 9 9 0 000-18zM13.2 7.5v4.6l3.5 2.1-1.2 2-4.7-2.9V7.5z",
  enviar: "M3 20.5V14l8-2-8-2V3.5L22 12z",
  problema: "M12 2 1 21h22zM11 9h2v6h-2zm0 8h2v2h-2z",
  anterior: "M6 5h2.6v14H6zM19 5v14L9.5 12z", proxima: "M15.4 5H18v14h-2.6zM5 5l9.5 7L5 19z", pontos: "M12 4a2 2 0 110 4 2 2 0 010-4zM12 10a2 2 0 110 4 2 2 0 010-4zM12 16a2 2 0 110 4 2 2 0 010-4z",
  aleatorio: "M16 4h5v5l-1.8-1.8-4 4-1.7-1.7 4-4zM3 6.7L4.7 5l14.5 14.5V15H21v6h-5l1.7-1.7zM3 17.8l5.8-5.8 1.7 1.7L4.7 19.5z", repetir: "M7 7h10v3l4-4-4-4v3H5v6h2zM17 17H7v-3l-4 4 4 4v-3h12v-6h-2z",
  repete1: "M7 7h10v3l4-4-4-4v3H5v6h2zM17 17H7v-3l-4 4 4 4v-3h12v-6h-2zM11 9h2v6h-1.6v-4.2H10V9.8z", acima: "M12 7.5l7.5 7.5-1.8 1.8L12 11.1l-5.7 5.7L4.5 15z", abaixo: "M12 16.5L4.5 9l1.8-1.8L12 12.9l5.7-5.7L19.5 9z",
  lista: "M3 5h12v2.4H3zM3 10h12v2.4H3zM3 15h8v2.4H3zM17 13v-3h2.4v3h3v2.4h-3v3H17v-3h-3V13z", radio: "M12 9.5a2.5 2.5 0 110 5 2.5 2.5 0 010-5zM7 7l1.6 1.6a4.8 4.8 0 000 6.8L7 17a7 7 0 010-10zM17 7a7 7 0 010 10l-1.6-1.6a4.8 4.8 0 000-6.8zM4 4l1.6 1.6a9 9 0 000 12.8L4 20A11.3 11.3 0 014 4zM20 4a11.3 11.3 0 010 16l-1.6-1.6a9 9 0 000-12.8z",
  clipe: "M4 6h11v12H4zM16.5 10L21 7.2v9.6L16.5 14z", disco: "M12 3a9 9 0 100 18 9 9 0 000-18zm0 6.5a2.5 2.5 0 110 5 2.5 2.5 0 010-5z", lixo: "M9 3h6v2h5v2.4H4V5h5zM6 9h12l-1 12H7z", lapis: "M4 16.5L15 5.5 18.5 9l-11 11H4zM16.4 4.1l1.7-1.6 3.4 3.4-1.6 1.7z", copiar: "M8 3h12v14H8zM4 7h2v12h10v2H4z",
  certo: "M9.5 16.2L5.3 12l-1.8 1.8 6 6L21 8.3l-1.8-1.8z",
  buscar: "M10 3a7 7 0 015.6 11.2l5 5-1.8 1.8-5-5A7 7 0 1110 3zm0 2.6a4.4 4.4 0 100 8.8 4.4 4.4 0 000-8.8z", conta: "M12 4a4 4 0 110 8 4 4 0 010-8zM4 20c0-4 3.6-6 8-6s8 2 8 6z",
};
function icone(alvo, nome) {
  if (alvo.dataset.on === nome) return alvo;
  alvo.dataset.on = nome;
  alvo.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONES[nome]}"/></svg>`;
  return alvo;
}
// e("button.bt.forte", {onclick, title}, filhos...) — texto sempre entra como texto, nunca como HTML
function e(sel, attrs, ...filhos) {
  const [tag, ...cls] = sel.split("."), el = document.createElement(tag);
  el.className = cls.join(" ");
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el[k] = v; else if (k === "style") el.style.cssText = v; else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...filhos.flat().filter(f => f != null && f !== false && f !== ""));
  return el;
}
const ic = nome => icone(document.createElement("i"), nome);
const fundo = (el, url) => { if (url && url.startsWith("https://")) el.style.backgroundImage = `url("${encodeURI(decodeURI2(url))}")`; return el; };
const decodeURI2 = u => { try { return decodeURI(u); } catch { return u; } };
function avatar(url, nome, tam) {
  const el = e("span.av" + (tam || ""), {}, [...(nome || "?")][0].toUpperCase());
  if (url) { const im = new Image(); im.onload = () => { el.textContent = ""; fundo(el, url); }; im.src = url; }
  return el;
}

// ---- ponte ----
let ponte, seq = 0;
const pendentes = new Map();
const manda = (m, ...args) => ponte.chamar(m, JSON.stringify(args), 0);
const pede = (m, ...args) => new Promise((ok, erro) => { pendentes.set(++seq, [ok, erro]); ponte.chamar(m, JSON.stringify(args), seq); });

const A = { depois: new Set(), video: {}, idioma: "pt", plataforma: "", plataformas: [], vista: "inicio", pagina: null, trilha: [], st: { telas: [], contas: {} }, sel: null, painel: true, aba: "chat", chat: null, emotes: null, arrasta: false, pos: 0, dur: 0 };
const nomePlat = (p = A.plataforma) => (A.plataformas.find(x => x.id === p) || {}).nome || "";
const logado = () => A.st.contas[A.plataforma];

const eventos = {
  resposta(d) { const p = pendentes.get(d.id); pendentes.delete(d.id); if (p) d.ok ? p[0](d.dados) : p[1](Object.assign(new Error(d.erro), { relatar: d.relatar })); },
  estado: recebeEstado,
  tempo(d) { A.dur = d.dur; if (!A.arrasta) A.pos = d.pos; pintaTempo(); },
  aviso(d) { avisa(d.texto, d.tom, d.relatar); },
  raid(d) { avisa(`A live terminou com uma raid para ${d.nome}.`, "raid"); $("aviso").append(botaoRaid(d.tela, d.chave, d.nome)); },
  "chat-novo"() { if (!A.painel) { A.painel = true; pinta(); } },
  clique() { mostra("player"); },
  tecla(t) { if (valeAqui(t)) atalho(t); },
  conta(d) {
    for (const p of [...A.trilha, ...visitadas.values()]) if (p.plataforma === d.plataforma || (p.plataforma === "music" && d.plataforma === "youtube")) p.guardado = null;
    if (d.plataforma === "youtube" && A.plataforma === "music") carrega();
    if (d.plataforma === A.plataforma) { carregaSeguidos(); if (["vitrine", "canal", "seguindo", ...Object.keys(LISTAS)].includes(A.pagina.tipo)) carrega(); }
  },
  depois(d) { A.depois = new Set(d.ids); marcaDepois(); if (A.pagina && A.pagina.tipo === "depois") tiraRemovidos(); },
  historico() { if (A.pagina && A.pagina.tipo === "historico") renova(); },
  foco() { if (logado() && Date.now() - segQuando > 10000) carregaSeguidos(); },
  seguiu(d) { const p = A.pagina; if (A.video.dados && d.plataforma === "youtube" && A.video.dados.ref === d.ref) { A.video.dados.inscrito = d.seguindo; pintaVideo(); } if (p.tipo === "canal" && p.plataforma === d.plataforma && p.ref === d.ref && p.segue) p.segue(d.seguindo); if (d.plataforma === A.plataforma) { carregaSeguidos(); setTimeout(carregaSeguidos, 8000); } },   // a lista da plataforma demora um pouco mais
  "chat-abre": abreChat,
  "chat-info"(d) { if (A.chat && A.chat.tela === d.tela) { A.chat = d; pintaChat(); } },
  chat(d) { if (A.chat && A.chat.tela === d.tela) poe(d.novas); },
  "chat-apaga"(d) { const m = linhas.get(d.id); if (m) { m.remove(); linhas.delete(d.id); } },
  "chat-devolve"(d) { const i = $("msg"); if (A.chat && A.chat.tela === d.tela && !i.value.includes(d.texto)) { i.value = (i.value.trimEnd() + " " + d.texto).trim(); mudouTexto(); } },
  "chat-limpa"() { $("mensagens").textContent = ""; linhas.clear(); },
};

let relogioAviso;
function avisa(texto, tom, relatar) {
  const a = $("aviso"), ms = tom === "raid" ? 30000 : tom === "bug" ? 15000 : relatar ? 10000 : 5000; a.replaceChildren(e("span", { title: texto }, texto), relatar && e("b", {}, " Clique aqui para relatar.") || ""); a.className = tom === "erro" ? "erro" : ""; a.hidden = false; a.dataset.relatar = relatar || tom === "bug" ? "1" : "";
  clearTimeout(relogioAviso); relogioAviso = setTimeout(() => a.hidden = true, ms); manda("segura_barra", ms);
}
const tenta = p => p.catch(x => avisa(x.message, "erro", x.relatar));

// ---- vídeo nativo: o Python põe o vídeo exatamente sobre este retângulo ----
let ultimoRet = "", quadro = 0;
function ajusta() {
  cancelAnimationFrame(quadro);
  quadro = requestAnimationFrame(() => {
    const el = A.vista === "player" ? $("palco") : $("miniPalco"), r = el.getBoundingClientRect(), tem = A.st.telas.length > 0;
    const ret = [r.x, r.y, r.width, r.height, tem, A.vista === "player"], t = ret.join();
    if (t !== ultimoRet) { ultimoRet = t; manda("video", ...ret); }
  });
}

let livesAnt = "";
function recebeEstado(d) {
  const antes = A.st.telas.length;
  A.st = d; A.sel = d.telas.find(t => t.sel) || null;
  // uma live do YouTube começou ou terminou aqui: as inscrições podem ter mudado
  const lives = d.telas.filter(t => t.plataforma === "youtube" && t.aovivo && t.pronta).map(t => t.id).sort().join();
  if (lives !== livesAnt) { livesAnt = lives; if (A.pagina && A.pagina.tipo === "inscricoes") renova(); }
  if (!d.telas.length) A.vista = "inicio"; else if (!antes || d.cheia) A.vista = "player";
  pinta(); marcaTocando(); talvezTourVideo();
}
function mostra(v) {
  fechaMenu();
  A.vista = v === "player" && A.st.telas.length ? "player" : "inicio";
  if (document.activeElement) document.activeElement.blur();
  pinta();
  if (A.vista === "inicio" && A.pagina && A.pagina.mais) A.pagina.mais();
}

function pinta() {
  const { st, sel } = A, noPlayer = A.vista === "player", b = document.body.classList;
  b.toggle("noPlayer", noPlayer); b.toggle("telaCheia", !!st.cheia); b.toggle("semBarra", !!st.cheia && !st.barra);
  b.toggle("semTopo", noPlayer && A.semTopo && !st.cheia); b.toggle("barraSome", noPlayer && !st.cheia && st.some && !st.barra);
  b.toggle("semPainel", !A.painel || !!st.cheia);
  $("inicio").hidden = noPlayer; $("fundo").hidden = noPlayer; $("player").hidden = !noPlayer;
  $("mini").hidden = noPlayer || !st.telas.length || (st.pip && st.telas.length === 1) || M.aberto || !$("veu").hidden || tourAberto(); $("inicio").classList.toggle("comMini", st.telas.length > 0);
  $("irPlayer").hidden = !st.telas.length; $("irPlayer").querySelector("span").textContent = noPlayer ? "Navegar" : "Player";
  pintaConta(); pintaVersao(st.atualizacao);
  const plat = A.plataforma === "music" ? "youtube" : A.plataforma;      // o YouTube Music é uma seção da aba YouTube
  $("plataformas").replaceChildren(...A.plataformas.filter(p => p.id !== "music").map(p => e("button" + (p.id === plat ? ".on" : ""), { onclick: () => vaiPara(p.id), "aria-current": p.id === plat ? "true" : null }, p.nome)));
  if (sel) {
    const video = !sel.aovivo, parado = sel.estado === "paused" || sel.estado === "ended", espera = sel.estado === "waiting", abrindo = espera || sel.estado === "resolving" || sel.estado === "loading";
    for (const id of ["pausar", "miniPausa"]) { icone($(id).firstElementChild, parado ? "play" : "pausa"); $(id).disabled = !sel.pronta; }
    $("dTitulo").textContent = $("dTitulo").title = sel.titulo || sel.canal;
    $("dCanal").textContent = espera ? "Aguardando começar" : abrindo ? "Abrindo…" : [sel.canal, sel.categoria, sel.soaudio ? "só áudio" : "ao vivo", sel.publico || ytAssistindo(sel)].filter(Boolean).join(" · ");
    $("dCanal").hidden = video && !abrindo; $("linha").hidden = !video || abrindo;
    $("dCanal").disabled = !sel.ref; $("rever").hidden = !video; $("rever").disabled = !sel.pronta; $("tempo").disabled = !sel.pronta;
    const semSom = st.mudo || !st.volume;
    icone($("mudo").firstElementChild, semSom ? "mudo" : "som"); $("mudo").lastElementChild.textContent = st.mudo ? "Sem som" : "Som";
    if (document.activeElement !== $("volume") || !A.arrastaVol) faixa($("volume"), st.mudo ? 0 : st.volume, 100);
    $("destaque").hidden = st.telas.length < 3; icone($("destaque").firstElementChild, st.destaque ? "grade" : "destaque"); $("destaque").lastElementChild.textContent = st.destaque ? "Grade" : "Destaque";
    $("nova").disabled = st.telas.length > 3; $("painelBt").classList.toggle("on", A.painel); $("painelBt").setAttribute("aria-pressed", A.painel);
    $("pip").classList.toggle("on", st.pip); $("pip").setAttribute("aria-pressed", st.pip);
    $("cheia").lastElementChild.textContent = st.cheia ? "Sair" : "Tela cheia";
    trocaFoto($("dFoto"), sel, ".p"); trocaFoto($("miniFoto"), sel, ".m");
    $("miniNome").lastElementChild.textContent = $("miniNome").title = (sel.canal || sel.titulo) + (st.telas.length > 1 ? ` +${st.telas.length - 1}` : "");
    pintaTempo();
  }
  const doYt = !!(sel && sel.plataforma === "youtube" && sel.id), aba = A.aba === "video" && !doYt ? "chat" : A.aba;
  document.querySelectorAll(".abas button").forEach(x => { const on = x.dataset.aba === aba; x.classList.toggle("on", on); x.setAttribute("aria-selected", on); });
  $("abaChat").hidden = aba !== "chat"; $("abaAjustes").hidden = aba !== "ajustes"; $("abaVideo").hidden = aba !== "video"; $("abaBtVideo").hidden = !doYt;
  if (aba === "ajustes" && noPlayer) pintaAjustes();
  if (doYt && noPlayer) carregaVideo();              // a barra também mostra a inscrição
  pintaInscrever();
  pintaChat(); pintaMusica(); ajusta();
}
const faixa = (el, v, max) => { el.max = max; el.value = v; el.style.setProperty("--v", (max ? v / max * 100 : 0) + "%"); };
const relogio = s => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), z = n => String(n).padStart(2, "0"), m = Math.floor(s / 60) % 60; return (h ? h + ":" + z(m) : m) + ":" + z(s % 60); };
function pintaTempo() { $("tPos").textContent = relogio(A.pos); $("tDur").textContent = relogio(A.dur); faixa($("tempo"), A.pos, A.dur); pintaAnuncios(); }

// ---- anúncio dentro do vídeo: trecho pintado, bolinha no fim e o botão enquanto ele toca ----
let anuncioAnt = "";
const anuncioAgora = () => A.sel && A.sel.pronta && !A.sel.aovivo && (A.st.anuncios || []).find(([i, f]) => A.pos >= Math.floor(i) && A.pos < f - 1);
function pintaAnuncios() {
  const l = A.dur ? A.st.anuncios || [] : [], k = JSON.stringify([l, A.dur]), pc = s => Math.min(100, s / A.dur * 100) + "%";
  if ($("marcas").dataset.k !== k) { $("marcas").dataset.k = k; $("marcas").replaceChildren(...l.flatMap(([i, f]) => [e("i", { style: `left:${pc(i)};width:${pc(f - i)}` }), e("b", { style: `left:${pc(f)}` })])); }
  const t = anuncioAgora(), id = t ? A.sel.id + t[0] : "";
  $("pulaAnuncio").hidden = !t; if (t) $("pulaAnuncio").title = `Ir para ${relogio(t[1])}, o fim do anúncio (S)`;
  if (id && id !== anuncioAnt && A.vista === "player") manda("segura_barra", 8000);      // em tela cheia o botão só é visto com a barra aberta
  anuncioAnt = id;
}
function pulaAnuncio() { const t = anuncioAgora(); if (t) { A.pos = t[1]; manda("posicao", t[1]); pintaTempo(); } }

function trocaFoto(alvo, t, tam) {                    // refazer a cada estado faria a foto piscar
  const nome = t.canal || t.titulo, k = t.avatar + nome;
  if (alvo.dataset.k !== k) { alvo.dataset.k = k; alvo.replaceChildren(avatar(t.avatar, nome, tam)); }
}
function pintaInscrever() {
  const d = A.sel && A.sel.plataforma === "youtube" && A.video.id === A.sel.id ? A.video.dados : null, b = $("inscrever");
  b.hidden = !(d && d.ref); if (b.hidden) return;
  b.textContent = d.inscrito ? "Inscrito" : "Inscrever-se"; b.classList.toggle("forte", !d.inscrito);
  b.title = d.inscrito ? `Cancelar a inscrição em ${d.canal}` : `Inscrever-se em ${d.canal}`;
}
function trocaTopo() {
  if (A.vista !== "player" || A.st.cheia) return;
  A.semTopo = !A.semTopo; manda("sem_topo", A.semTopo); $("abaAjustes").dataset.a = ""; pinta();
  if (A.semTopo) avisa("Barra do topo oculta. Ctrl+B mostra de novo e Esc volta à navegação.");
}

function pintaAjustes() {
  const { st, sel } = A;
  const assinatura = JSON.stringify([st.telas.map(t => [t.tela, t.sel, t.canal, t.titulo]), st.qualidades, st.qualidade, st.trocando, st.audios, st.audio, st.velocidade, sel && sel.aovivo, sel && sel.ref, st.some, A.semTopo, st.marcaAnuncio]);
  if ($("abaAjustes").dataset.a === assinatura) return;
  $("abaAjustes").dataset.a = assinatura;
  const grupo = (titulo, lista, atual, metodo) => lista.length > 1 ? [e("h2", {}, titulo), e("div.opcoes", {}, lista.map(o => e("button.bt" + (o.id === atual ? ".forte" : ""), { onclick: () => manda(metodo, o.id) }, o.nome)))] : [];
  const chave = (nome, on, faz) => e("button.chave", { role: "switch", "aria-checked": String(!!on), onclick: faz }, e("span", {}, nome), e("i"));
  $("abaAjustes").replaceChildren(...[
    e("h2", {}, "Telas abertas"),
    ...st.telas.map(t => e("div.tela" + (t.sel ? ".on" : ""), {}, e("button", { onclick: () => manda("selecionar", t.tela) }, t.canal || t.titulo), e("button.ic", { "aria-label": "Fechar tela", onclick: () => manda("fechar", t.tela) }, ic("fechar")))),
    st.telas.length > 1 && e("button.bt.larga", { onclick: () => manda("fechar_todas") }, "Fechar todas"),
    ...grupo(st.trocando ? "Qualidade · trocando…" : "Qualidade", st.qualidades, st.qualidade, "qualidade"),
    ...grupo("Velocidade", sel && !sel.aovivo ? st.velocidades.map(v => ({ id: v, nome: String(v).replace(".", ",") + "×" })) : [], st.velocidade, "velocidade"),
    ...grupo("Áudio", st.audios, st.audio, "audio"),
    ...(sel ? [e("h2", {}, "Esta tela"),
      e("button.bt.larga", { onclick: () => manda("recarregar", A.sel.tela) }, "Recarregar"),
      e("button.bt.larga", { disabled: !sel.ref, onclick: () => abreCanal(A.sel.plataforma, A.sel.ref) }, "Abrir o canal"),
      e("button.bt.larga", { onclick: () => { manda("copiar", A.sel.link); } }, "Copiar link")] : []),
    e("h2", {}, "Aparência"),
    chave("Esconder a barra quando o mouse parar", st.some, () => manda("some_barra", !A.st.some)),
    chave("Esconder a barra do topo no player (Ctrl+B)", A.semTopo, trocaTopo),
    e("h2", {}, "YouTube"),
    chave("Marcar o anúncio dentro do vídeo e mostrar o botão de pular", st.marcaAnuncio, () => manda("marca_anuncio", !A.st.marcaAnuncio)),
    e("p.fraco", {}, "Usa os trechos do ", e("a", { onclick: () => manda("link", "https://sponsor.ajay.app/") }, "SponsorBlock"), ", marcados por voluntários.")].filter(Boolean));
}

// ---- navegação ----
function trocaPlataforma(p) { if (p === A.plataforma) return; A.plataforma = p; manda("plataforma", p); $("busca").placeholder = `Buscar ${noOuNa(p)} ${nomePlat(p)} ou colar link`; fechaSugestoes(); carregaSeguidos(true); }
const noOuNa = p => p === "youtube" || p === "music" ? "no" : "na";
function vaiPara(p) {
  abreTocando(false);
  const a = A.pagina, aqui = a && a.tipo === "vitrine" && a.plataforma === p;
  if (aqui && A.vista === "inicio") visitadas.delete(chavePagina(a)); else guarda();      // clicar de novo na mesma página atualiza
  trocaPlataforma(p); $("busca").value = ""; A.trilha = []; abrePagina({ tipo: "vitrine", plataforma: p });
}
// ---- páginas já abertas voltam como estavam, sem buscar tudo de novo ----
const visitadas = new Map();
const chavePagina = p => JSON.stringify([p.plataforma, p.tipo, p.ref, p.tipo === "busca" && p.termo, p.cat && p.cat.slug, p.params, p.filtro]);
function guarda() {
  const p = A.pagina;
  if (!p || p.falhou || $("atualizar").disabled) return;
  p.guardado = { cabeca: [...$("cabeca").childNodes], corpo: [...$("corpo").childNodes], fundo: $("fundo").style.backgroundImage, on: $("fundo").classList.contains("on"), rolagem: p.rolagem || 0, quando: Date.now() };
  const k = chavePagina(p); visitadas.delete(k); visitadas.set(k, p);
  if (visitadas.size > 12) { const [velha, x] = visitadas.entries().next().value; visitadas.delete(velha); if (!A.trilha.includes(x)) x.guardado = null; }
}
function abrePagina(p) {
  const v = visitadas.get(chavePagina(p)); if (v && v.guardado) p = v;
  A.pagina = p; $("busca").value = p.tipo === "busca" ? p.termo : ""; pintaSecoes(); mostra("inicio");
  const g = p.guardado; p.guardado = null;
  if (!g || Date.now() - g.quando > 600000) { $("inicio").scrollTop = 0; return carrega(); }
  pedido++; $("atualizar").disabled = false;                      // voltou: a página reaparece como estava
  $("cabeca").replaceChildren(...g.cabeca); $("corpo").replaceChildren(...g.corpo);
  $("fundo").style.backgroundImage = g.fundo; $("fundo").classList.toggle("on", g.on); $("seguidos").hidden = p.tipo !== "vitrine" || p.plataforma === "music";
  document.querySelectorAll("#cabeca .voltar").forEach(b => b.hidden = !A.trilha.length);
  $("inicio").scrollTop = g.rolagem; if (p.tipo === "seguindo") pintaSeguindo(); marcaTocando(); if (LISTAS[p.tipo]) renova();
}
function entra(p) {
  guarda(); trocaPlataforma(p.plataforma || A.plataforma); A.trilha.push(A.pagina); abrePagina(p);
}
function pintaSecoes() {
  const atual = { categoria: "categorias" }[A.pagina.tipo] || A.pagina.tipo;
  const music = A.plataforma === "music", yt = music || A.plataforma === "youtube", p = yt ? "youtube" : A.plataforma;
  $("secoesMusic").hidden = !music;
  if (music) $("secoesMusic").replaceChildren(...SECOES_MUSIC.map(([tipo, nome]) => e("button" + (tipo === atual ? ".on" : ""), { "aria-current": tipo === atual ? "page" : null, onclick: () => tipo === "vitrine" ? vaiPara("music") : A.pagina.tipo !== tipo && entra({ tipo, plataforma: "music" }) }, nome)));
  $("secoes").replaceChildren(...(yt ? [["vitrine", "Início"], ["inscricoes", "Inscrições"], ["historico", "Histórico"], ["depois", "Assistir mais tarde"], ["music", "YouTube Music"]] : [["vitrine", "Em alta"], ["categorias", "Categorias"], ["seguindo", "Seguindo"]]).map(([tipo, nome]) => {
    const on = music ? tipo === "music" : tipo === atual;
    return e("button" + (on ? ".on" : ""), { "aria-current": on ? "page" : null, onclick: () => tipo === "music" ? vaiPara("music") : tipo === "vitrine" ? vaiPara(p) : (music || A.pagina.tipo !== tipo) && entra({ tipo, plataforma: p }) }, nome);
  }));
}
function volta() { const p = A.trilha.pop(); if (p) { guarda(); trocaPlataforma(p.plataforma); abrePagina(p); } }
function abreCanal(plataforma, ref) {
  if (!ref) return;
  if (A.pagina.tipo === "canal" && A.pagina.plataforma === plataforma && A.pagina.ref === ref) { mostra("inicio"); if ($("corpo").querySelector(".vazio")) carrega(); return; }
  trocaPlataforma(plataforma); entra({ tipo: "canal", plataforma, ref });
}
const toca = (chave, nova) => tenta(pede("tocar", chave, !!nova).then(t => { if (t !== null) mostra("player"); }));

let pedido = 0;
async function carrega() {
  const p = A.pagina, meu = ++pedido;
  p.mais = p.segue = null; p.falhou = false;
  if (p.plataforma === "music") return carregaMusica(p, meu);
  if (p.tipo === "seguindo") { $("fundo").classList.remove("on"); $("seguidos").hidden = true; pintaSeguindo(); return carregaSeguidos(); }
  if (p.tipo === "categorias" || p.tipo === "categoria") { $("fundo").classList.remove("on"); $("seguidos").hidden = true; $("atualizar").disabled = false; return p.tipo === "categoria" ? paginaCategoria(p) : paginaCategorias(p); }
  $("cabeca").replaceChildren(titulo(LISTAS[p.tipo] ? LISTAS[p.tipo].nome : p.tipo === "busca" ? `Busca: ${p.termo}` : p.tipo === "canal" ? "Canal" : `Ao vivo ${p.plataforma === "youtube" ? "no" : "na"} ${nomePlat(p.plataforma)}`,
    p.tipo === "busca" && p.plataforma === "youtube" && e("button.bt" + (p.soVivo ? ".forte" : ""), { "aria-pressed": !!p.soVivo, title: "Mostrar somente transmissões ao vivo", onclick: () => { p.soVivo = !p.soVivo; carrega(); } }, "Só ao vivo")));
  if (LISTAS[p.tipo] && !logado()) { $("fundo").classList.remove("on"); $("seguidos").hidden = true; $("atualizar").disabled = false; return $("corpo").replaceChildren(convite(p.plataforma, LISTAS[p.tipo].convite)); }
  $("corpo").replaceChildren(e("div.vazio", {}, "Carregando…")); $("fundo").classList.remove("on"); $("seguidos").hidden = p.tipo !== "vitrine"; $("atualizar").disabled = true;
  try {
    const d = await (p.tipo === "canal" ? pede("canal", p.plataforma, p.ref) : p.tipo === "busca" ? pede("buscar", p.plataforma, p.termo, !!p.soVivo) : LISTAS[p.tipo] ? pede("lista_yt", p.tipo) : pede("vitrine", p.plataforma, A.idioma));
    if (meu !== pedido) return;
    if (d.abrir || d.canal) {
      A.pagina = A.trilha.pop() || { tipo: "vitrine", plataforma: A.plataforma }; $("busca").value = "";
      if (d.canal) return abreCanal(d.canal.plataforma, d.canal.ref);
      carrega(); return toca(d.abrir);
    }
    (({ vitrine: pintaVitrine, busca: pintaBusca, canal: pintaCanal })[p.tipo] || pintaLista)(d);
  } catch (x) {
    if (meu === pedido) p.falhou = true, $("corpo").replaceChildren(e("div.vazio", {}, `Não deu para carregar. ${x.message}`, e("br"), e("button.bt.forte", { onclick: carrega }, "Tentar de novo"), x.relatar && e("button.bt", { onclick: () => manda("relatar") }, "Relatar")));
  } finally { if (meu === pedido) $("atualizar").disabled = false; }
}
const btVoltar = () => e("button.ic.voltar", { "aria-label": "Voltar", hidden: !A.trilha.length, onclick: volta, style: "background:var(--p2)" }, ic("voltar"));
const titulo = (t, ...extra) => e("div.pagina", {}, btVoltar(), e("div.txt", {}, e("h1", {}, t)), extra.filter(Boolean));

// ---- YouTube ----
const LISTAS = {
  inscricoes: { nome: "Inscrições", vazio: "Nenhum vídeo recente dos seus canais inscritos.", convite: "Entre para ver os vídeos e lives novos dos canais em que você se inscreveu." },
  historico: { nome: "Histórico", vazio: "Você ainda não assistiu a nenhum vídeo ou Short nesta conta.", convite: "Entre para ver os vídeos e Shorts do seu histórico." },
  depois: { nome: "Assistir mais tarde", vazio: "Sua lista está vazia. Use o botão “Depois” nos vídeos para salvar aqui.", convite: "Entre para ver e gerenciar a sua lista." },
};
const quantos = (n, nome) => n ? `${n} ${nome}${n > 1 ? "s" : ""}` : "";
const contagem = d => [quantos(d.itens.length, "vídeo"), quantos((d.shorts || []).length, "Short")].filter(Boolean).join(" · ");
const novaTela = c => e("button.bt.mais", { title: "Abrir em nova tela", onclick: () => toca(c.chave, true) }, ic("mais"), "Nova tela");
const short = c => e("article.short", { title: dica(c) }, e("button.abre", { onclick: () => toca(c.chave) }, fundo(e("span.vert"), c.miniatura), e("b", {}, c.titulo), e("small", {}, c.publico || c.canal)), novaTela(c));
const prateleira = l => l && l.length ? [e("h2", {}, "Shorts"), e("div.fila", {}, l.map(short))] : [];
function pintaLista(d) {
  const l = LISTAS[A.pagina.tipo];
  if (A.pagina.tipo === "depois") A.depois = new Set(d.itens.map(c => c.id));
  $("corpo").replaceChildren(...(d.itens.length || d.shorts.length ? [e("div.situacao", {}, e("span", {}, contagem(d))), ...prateleira(d.shorts), d.shorts.length > 0 && d.itens.length > 0 && e("h2", {}, "Vídeos"), grade(d.itens)] : [e("div.vazio", {}, l.vazio)]).filter(Boolean));
}
async function renova() {                          // relê a lista aberta sem apagar o que está na tela
  const p = A.pagina, meu = pedido;
  if (!LISTAS[p.tipo] || !logado() || $("atualizar").disabled) return;
  let d; try { d = await pede("lista_yt", p.tipo); } catch { return; }
  if (A.pagina !== p || meu !== pedido) return;
  const y = $("inicio").scrollTop; pintaLista(d); $("inicio").scrollTop = y; marcaTocando();
}
function salva(id) {
  if (!A.st.contas.youtube) return manda("entrar", "youtube");
  const quer = !A.depois.has(id);
  tenta(pede("salvar", id, quer).then(ids => { eventos.depois({ ids }); avisa(quer ? "Vídeo salvo em “Assistir mais tarde”." : "Vídeo removido de “Assistir mais tarde”."); }));
}
function botaoDepois(id, classe) { const b = e("button.bt" + classe, { "data-depois": id, onclick: () => salva(id) }); pintaDepois(b); return b; }
function pintaDepois(b) { const s = A.depois.has(b.dataset.depois); b.replaceChildren(ic(s ? "certo" : "depois"), s ? "Salvo" : "Depois"); b.title = s ? "Remover de Assistir mais tarde" : "Salvar em Assistir mais tarde"; b.setAttribute("aria-pressed", s); }
function marcaDepois() { document.querySelectorAll("[data-depois]").forEach(pintaDepois); }
function tiraRemovidos() {
  document.querySelectorAll("#corpo .cartao[data-id]").forEach(c => { if (!A.depois.has(c.dataset.id)) c.remove(); });
  const n = document.querySelectorAll("#corpo .cartao").length, s = $("corpo").querySelector(".situacao span");
  if (n && s) s.textContent = quantos(n, "vídeo"); else if (!n && s) $("corpo").replaceChildren(e("div.vazio", {}, LISTAS.depois.vazio));
}
const comLinks = t => t.split(/(https?:\/\/[^\s]+)/).map((x, i) => i % 2 ? e("a", { onclick: () => manda("link", x), title: x }, x) : x);
async function carregaVideo() {
  const id = A.sel.id;
  if (A.video.id === id && A.video.conta === A.st.contas.youtube?.nome) return;
  A.video = { id, conta: A.st.contas.youtube?.nome }; pintaVideo();
  const v = A.video;
  try { v.dados = await pede("detalhes", id); } catch (x) { v.erro = x.message; }
  if (A.video === v) { pintaVideo(); pinta(); talvezTourVideo(); }
}
const ytAssistindo = t => { const d = t.plataforma === "youtube" && A.video.id === t.id && A.video.dados; return d ? (/[\d.,]+( \S+)? assistindo/.exec(d.dados) || [""])[0] : ""; };
function pintaVideo() {
  const { dados: d, erro } = A.video, alvo = $("abaVideo"); pintaInscrever();
  if (!d) return alvo.replaceChildren(e("div.vazio", {}, erro ? `Não deu para carregar. ${erro}` : "Carregando…", erro && e("button.bt.forte", { onclick: () => { A.video = {}; carregaVideo(); } }, "Tentar de novo")));
  const nota = (icone, texto, valor, acao, dica) => { const on = d.gostei === valor; return e("button.bt" + (on ? ".forte" : ""), { "aria-pressed": on, "aria-label": dica, title: on ? `Remover ${dica.toLowerCase()}` : dica, onclick: () => avalia(on ? "none" : acao) }, ic(icone), texto); };
  const y = alvo.scrollTop;
  alvo.replaceChildren(...[e("h2.tituloV", {}, d.titulo), e("p.fraco", {}, [d.aovivo && "Ao vivo", d.dados].filter(Boolean).join(" · ")),
    e("div.canalV", {}, avatar(d.avatar, d.canal, ".p"), e("div.txt", {}, e("button", { disabled: !d.ref, onclick: () => abreCanal("youtube", d.ref) }, e("b", {}, d.canal)), e("small", {}, d.inscritos)),
      d.ref && e("button.bt" + (d.inscrito ? "" : ".forte"), { onclick: ev => segue("youtube", d.ref, d.canal, !d.inscrito, ev.currentTarget) }, d.inscrito ? "Inscrito" : "Inscrever-se")),
    e("div.opcoes", {}, nota("gostei", d.curtidas || "Gostei", "LIKE", "like", "Gostei"), nota("naogostei", "", "DISLIKE", "dislike", "Não gostei"), botaoDepois(d.id, "")),
    d.sobre && e("details", { open: A.video.aberta, ontoggle: ev => A.video.aberta = ev.target.open }, e("summary", {}, "Descrição"), e("p", {}, comLinks(d.sobre))),
    d.proximos.length > 0 && e("h2", {}, "Próximos vídeos"),
    ...d.proximos.map(c => e("div.prox", { title: dica(c) }, fundo(e("button.capa", { "aria-label": c.titulo, onclick: () => toca(c.chave) }, (c.duracao || c.aovivo) && e("span.selo" + (c.aovivo ? ".vivo" : ""), {}, c.aovivo ? "ao vivo" : c.duracao)), c.miniatura),
      e("div.txt", {}, e("button", { onclick: () => toca(c.chave) }, e("b", {}, c.titulo)), e("small", {}, [c.canal, c.publico].filter(Boolean).join(" · ")),
        e("div", {}, e("button.ic", { title: "Nova tela", "aria-label": "Abrir em nova tela", disabled: A.st.telas.length > 3, onclick: () => toca(c.chave, true) }, ic("mais")), botaoDepois(c.id, ".so")))))].filter(Boolean));
  alvo.scrollTop = y;
}
let avaliando = false;
async function avalia(acao) {
  if (!A.st.contas.youtube) return manda("entrar", "youtube");
  if (avaliando) return;
  const v = A.video, d = v.dados, antes = d.gostei;
  avaliando = true; d.gostei = { like: "LIKE", dislike: "DISLIKE", none: "INDIFFERENT" }[acao]; pintaVideo();        // o botão responde na hora
  try { const r = await pede("avaliar", v.id, acao); d.gostei = r.gostei; if (r.curtidas !== null) d.curtidas = r.curtidas; }
  catch (x) { d.gostei = antes; avisa(`Não foi possível avaliar o vídeo: ${x.message}`, "erro", x.relatar); }
  avaliando = false; if (A.video === v) pintaVideo();
}
// seguir ou se inscrever, de qualquer lugar da página
function segue(plataforma, ref, nome, quer, bt) {
  if (!A.st.contas[plataforma]) return manda("entrar", plataforma);
  bt.disabled = true;
  tenta(pede("seguir", plataforma, ref, quer).then(v => {
    if (v === null) return;                        // a resposta vem depois do clique no navegador
    avisa(plataforma === "youtube" ? (v ? `Inscrito em ${nome}.` : `Inscrição cancelada em ${nome}.`) : v ? `Agora você segue ${nome}.` : `Você deixou de seguir ${nome}.`);
    eventos.seguiu({ plataforma, ref, seguindo: v });
  })).then(() => bt.disabled = false);
}

const dica = c => [c.titulo || c.canal, [c.canal, c.aovivo && "AO VIVO", c.publico, c.categoria, !c.aovivo && c.duracao, c.publicado].filter(Boolean).join(" · ")].filter(Boolean).join("\n");
function cartao(c) {
  const capa = fundo(e("button.capa", { onclick: () => toca(c.chave), "aria-label": `${c.titulo} ${c.canal}` }), c.miniatura);
  const selo = c.aovivo ? c.numero || c.publico || "ao vivo" : c.duracao;
  if (selo) capa.append(e("span.selo" + (c.aovivo ? ".vivo" : ""), {}, selo));
  return e("article.cartao", { "data-id": c.id || null, title: dica(c) }, capa, c.id && botaoDepois(c.id, ".guarda"), novaTela(c), e("b", {}, c.titulo || c.canal),
    e("button.quem", { disabled: !c.ref, onclick: () => abreCanal(c.plataforma, c.ref) }, c.verificado && e("span.verif", { title: "Canal verificado", role: "img", "aria-label": "Canal verificado" }, ic("certo")), [c.canal === "Shorts" ? "" : c.canal, c.categoria, c.aovivo ? "" : c.publico, c.publicado].filter(Boolean).join(" · ")));
}
const grade = l => e("div.grade", {}, l.map(cartao));
const escolha = (rotulo, opcoes, valor, muda) => { const s = e("select.bt", { "aria-label": rotulo, title: rotulo, onchange: () => { s.blur(); muda(s.value); } }, opcoes.map(([v, n]) => e("option", { value: v, selected: v === valor }, n))); return s; };
function campo(dica, valor, espera, muda) {
  let r; const i = e("input.campo", { type: "search", placeholder: dica, "aria-label": dica, value: valor, spellcheck: "false", oninput: () => { clearTimeout(r); r = setTimeout(() => muda(i.value.trim()), espera); } });
  return i;
}

// ---- listas que carregam a próxima página ao rolar ----
const PAGINAS_BUSCA = 10;                 // páginas puxadas sozinhas por busca antes de pedir confirmação
const semAcento = t => t.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
const perto = () => { const i = $("inicio"); return !i.hidden && i.scrollHeight - i.scrollTop - i.clientHeight < 900; };
function paginada(p, o) {
  const g = e(o.grade), st = e("span"), bt = e("button.bt", { hidden: true, onclick: () => { orcamento = PAGINAS_BUSCA; const refaz = erro && !cursor; erro = ""; refaz ? recarrega() : puxa(true); } });
  let geracao = 0, cursor = "", carregando = false, erro = "", orcamento = PAGINAS_BUSCA, todos = [], vistos = new Set(), secas = 0;
  function situacao() {
    const n = todos.length, m = g.childElementCount, f = o.filtro(), fim = cursor ? "" : " · fim da lista";
    bt.hidden = !(erro || (f && cursor && !carregando && orcamento <= 0)); bt.textContent = erro ? "Tentar de novo" : "Procurar em mais lives";
    st.className = erro ? "erro" : "";
    st.textContent = erro ? `Não deu para carregar. ${erro}` : f ? `${m} resultado(s) para “${f}” em ${n} lives` + (carregando ? " · procurando…" : cursor ? "" : " · categoria inteira verificada")
      : carregando ? (n ? `${n} ${o.nome} · carregando mais…` : "Carregando…") : n ? `${n} ${o.nome}` + (cursor ? " · role para ver mais" : fim) : o.vazio;
  }
  function junta(d) {
    const nova = i => !vistos.has(i.chave) && vistos.add(i.chave);       // a lista muda de ordem entre uma página e outra
    const novos = d.itens.filter(nova), shorts = (d.shorts || []).filter(nova);
    todos.push(...novos); g.append(...novos.filter(o.passa).map(o.desenha));
    if (shorts.length && o.shorts) o.shorts(shorts);
    secas = novos.length + shorts.length ? 0 : secas + 1;
    if (secas >= 5) cursor = "";                    // só repetidos: a plataforma não tem mais nada a mostrar
  }
  async function busca(primeira) {
    const meu = primeira ? ++geracao : geracao;
    carregando = true; situacao();
    let d;
    try { d = await o.pede(primeira ? "" : cursor); } catch (x) { if (meu === geracao) { carregando = false; erro = x.message; situacao(); } return; }
    if (meu !== geracao) return;
    carregando = false; cursor = d.cursor;
    if (primeira) { todos = []; vistos = new Set(); secas = 0; g.replaceChildren(); }
    junta(d); situacao(); puxa();
  }
  function puxa(forca) {
    if (carregando || erro || !cursor || (!forca && (A.pagina !== p || p.mais !== mais || !perto()))) return;
    if (o.filtro() && !forca) { if (orcamento <= 0) return situacao(); orcamento--; }
    busca(false);
  }
  function recarrega() { cursor = erro = ""; orcamento = PAGINAS_BUSCA; busca(true); }
  const mais = p.mais = () => puxa();               // outra lista na mesma página aposenta esta
  return { comeca(d, fora) { cursor = d.cursor || ""; if (fora) vistos.add(fora.chave); junta(d); situacao(); puxa(); }, nos: [e("div.situacao", {}, st, bt), g], recarrega, limpa() { todos = []; g.replaceChildren(); recarrega(); },
    filtra() { orcamento = PAGINAS_BUSCA; g.replaceChildren(...todos.filter(o.passa).map(o.desenha)); $("inicio").scrollTop = 0; situacao(); puxa(); } };
}
function paginaCategorias(p) {
  p.termo = p.termo || "";
  const l = paginada(p, { grade: "div.cats", nome: "categorias", vazio: "Nenhuma categoria encontrada.", filtro: () => "", passa: () => true, pede: c => pede("categorias", p.plataforma, c, p.termo),
    desenha: c => e("button.cat", { title: c.nome, onclick: () => entra({ tipo: "categoria", plataforma: p.plataforma, cat: { id: c.id, slug: c.slug, nome: c.nome } }) }, fundo(e("span.cartaz", {}, c.capa ? "" : c.nome[0]), c.capa), e("b", {}, c.nome), e("small", {}, c.publico)) });
  $("cabeca").replaceChildren(titulo("Categorias", campo("Procurar categoria…", p.termo, 350, t => { if (t !== p.termo) { p.termo = t; l.recarrega(); } })));
  $("corpo").replaceChildren(...l.nos); l.recarrega();
}
function paginaCategoria(p) {
  const ordens = A.ordens[p.plataforma]; p.texto = p.texto || ""; p.idioma = p.idioma || ""; p.ordem = p.ordem || ordens[0][0];
  let palavras = semAcento(p.texto).split(/\s+/).filter(Boolean);
  // filtrando por texto, páginas maiores acham resultados mais rápido
  const l = paginada(p, { grade: "div.grade", nome: "lives", vazio: "Nenhuma live ao vivo com estes filtros agora.", filtro: () => p.texto, passa: c => palavras.every(t => c.texto.includes(t)), desenha: cartao,
    pede: c => pede("lives_categoria", p.plataforma, p.cat, c, p.texto ? 100 : 50, p.idioma, p.ordem) });
  $("cabeca").replaceChildren(titulo(p.cat.nome), e("div.filtros", {}, campo("Procurar por canal, título ou tag…", p.texto, 250, t => { p.texto = t; palavras = semAcento(t).split(/\s+/).filter(Boolean); l.filtra(); }),
    escolha("Idioma das lives", A.idiomas, p.idioma, v => { p.idioma = v; l.limpa(); }), escolha("Ordem das lives", ordens, p.ordem, v => { p.ordem = v; l.limpa(); })));
  $("corpo").replaceChildren(...l.nos); l.recarrega();
}

// a primeira página já veio com `d`; as seguintes chegam ao rolar
const listaVitrine = (p, nome, shorts) => paginada(p, { grade: "div.grade", nome, vazio: "", filtro: () => "", passa: () => true, desenha: cartao, shorts, pede: c => pede("vitrine", p.plataforma, A.idioma, c) });
function pintaVitrine(d) {
  const p = A.pagina, h = d.itens.find(i => i.aovivo && i.miniatura), corpo = [];
  if (h) {
    // a capa grande: a Twitch e o YouTube têm versões maiores no mesmo endereço
    fundo($("fundo"), h.miniatura.replace(/-\d+x\d+\.jpg/, "-1280x720.jpg")); $("fundo").classList.add("on");
    $("cabeca").replaceChildren(e("div.heroi", {}, e("p.vivo", {}, h.publico || "ao vivo"), e("h1", {}, h.titulo || h.canal), e("p", {}, [h.canal, h.categoria].filter(Boolean).join(" · ")),
      e("div.acoes", {}, e("button.bt.forte", { onclick: () => toca(h.chave) }, ic("play"), "Assistir"), e("button.bt", { onclick: () => abreCanal(h.plataforma, h.ref) }, "Ver canal"))));
  } else $("cabeca").replaceChildren(titulo(d.titulo));
  if (d.aviso) corpo.push(e("div.faixa", {}, e("span", {}, d.aviso), e("button.bt.forte", { onclick: () => manda("entrar", A.plataforma) }, "Entrar")));
  const resto = d.itens.filter(i => i !== h);
  const agora = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  if (d.assuntos && d.assuntos.length) return pintaInicioYt(d, h, agora);
  const l = (resto.length || d.cursor) && listaVitrine(p, p.plataforma === "youtube" ? "vídeos" : "lives");
  corpo.push(e("div.cabH2", {}, e("h2", {}, d.titulo), e("small", {}, `atualizado às ${agora}`),
    A.pagina.plataforma === "kick" && escolha("Idioma das lives em destaque", A.idiomasDestaque, A.idioma, v => { A.idioma = v; carrega(); })), ...l ? l.nos.reverse() : [e("div.vazio", {}, A.pagina.plataforma === "kick" ? "Nenhuma live em destaque encontrada para este idioma." : "Nada ao vivo agora.")]);
  $("corpo").replaceChildren(...corpo); if (l) l.comeca(d, h);
}
function pintaInicioYt(d, destaque, agora) {
  const p = A.pagina, conta = e("small"), area = e("div"); let vez = 0;
  const mostra = (x, fora, nome) => {
    conta.textContent = `atualizado às ${agora}`;
    const fila = e("div.fila"), topo = e("div", { hidden: true }, e("h2", {}, "Shorts"), fila, e("h2", {}, "Vídeos"));
    const l = (x.cursor || x.itens.some(i => i !== fora)) && listaVitrine(p, "vídeos", s => { fila.append(...s.map(short)); topo.hidden = false; });
    if (l) { area.replaceChildren(topo, ...l.nos.reverse()); return l.comeca(x, fora); }
    p.mais = null;
    area.replaceChildren(...prateleira(x.shorts), ...[e("div.vazio", {}, x.shorts.length ? "Nenhum vídeo longo neste assunto." : nome ? `Nada em “${nome}” agora.` : "O YouTube não trouxe recomendações para esta conta agora. Veja as Inscrições.")]);
  };
  const chips = d.assuntos.map((a, i) => e("button" + (i ? "" : ".on"), { onclick: async ev => {
    const meu = ++vez; chips.forEach(b => b.classList.toggle("on", b === ev.currentTarget));
    if (!a.token) return mostra(d, destaque);
    conta.textContent = `Carregando “${a.nome}”…`;
    try { const x = await pede("assunto", a.token); if (meu === vez) mostra(x, null, a.nome); } catch (x) { if (meu === vez) conta.textContent = `Não deu para carregar “${a.nome}”: ${x.message}`; }
  } }, a.nome));
  $("corpo").replaceChildren(e("div.cabH2", {}, e("h2", {}, d.titulo), conta), e("div.secoes.assuntos", {}, chips), area);
  mostra(d, destaque);
}
function pintaBusca(d) {
  const linhasC = d.canais.map(c => linhaCanal(c, [c.aovivo ? "Ao vivo agora" : "", c.categoria, c.detalhe].filter(Boolean).join(" · ")));
  $("corpo").replaceChildren(...(linhasC.length ? [e("h2", {}, "Canais"), ...linhasC] : []), ...(d.itens.length ? [e("h2", {}, "Vídeos"), grade(d.itens)] : []), ...(linhasC.length || d.itens.length ? [] : [e("div.vazio", {}, "Nada encontrado. Tente outro nome.")]));
}
function pintaCanal(d) {
  if (d.capa) { fundo($("fundo"), d.capa); $("fundo").classList.add("on"); }
  const yt = d.plataforma === "youtube", bt = e("button.bt", { onclick: () => segue(d.plataforma, d.ref, d.nome, !d.seguindo, bt) }), p = A.pagina;
  const principal = yt && (d.aovivo || d.itens[0]), oque = d.aovivo ? "a live" : "o vídeo mais recente";
  p.segue = v => { d.seguindo = v; bt.textContent = yt ? (v ? "Inscrito" : "Inscrever-se") : v ? "Seguindo" : "Seguir"; bt.classList.toggle("forte", !v); };
  p.segue(!!d.seguindo);
  $("cabeca").replaceChildren(e("div.pagina", {}, btVoltar(), avatar(d.avatar, d.nome, ".g"), e("div.txt", {}, e("h1", {}, d.nome, d.verificado && e("span.verif", { title: "Canal verificado", role: "img", "aria-label": "Canal verificado" }, ic("certo"))), e("p", {}, d.detalhe), !d.linhas && e("p", {}, d.sobre)),
    principal && e("button.bt.forte", { title: `Assistir ${oque}`, onclick: () => toca(principal.chave) }, ic("play"), "Assistir"), principal && e("button.ic", { "aria-label": `Abrir ${oque} em nova tela`, title: `Abrir ${oque} em nova tela`, style: "background:var(--p2)", onclick: () => toca(principal.chave, true) }, ic("mais")), bt));
  const vivo = d.aovivo ? [e("div.cabH2", {}, e("h2", {}, "Ao vivo agora"), e("small", {}, d.live || "")), grade([d.aovivo])] : [];
  if (d.linhas) {
    const videos = e("div", {}, d.itens.length ? grade(d.itens) : e("div.vazio", {}, d.falhou ? "Os vídeos deste canal não carregaram. Atualize a página para tentar de novo." : "Nenhum vídeo publicado neste canal."));
    const sobre = e("div.sobre", { hidden: true }, e("p", {}, d.sobre || "Este canal não tem descrição."), d.linhas.map(t => e("p.fraco", {}, t)), d.redes.length > 0 && e("div.opcoes", {}, d.redes.map(r => e("button.bt", { title: r.url, onclick: () => manda("link", r.url) }, r.nome))));
    const vivos = d.vivos && e("div", { hidden: true }, d.vivos.length ? grade(d.vivos) : e("div.vazio", {}, "Nenhuma live neste canal."));
    const alvos = [["Vídeos" + (d.itens.length ? ` (${d.itens.length})` : ""), videos], vivos && [`Ao Vivo (${d.vivos.length})`, vivos], ["Sobre", sobre]].filter(Boolean);
    const abas = alvos.map(([nome, alvo], i) => e("button" + (i ? "" : ".on"), { role: "tab", onclick: ev => { abas.forEach(b => b.classList.toggle("on", b === ev.currentTarget)); alvos.forEach(([, x]) => x.hidden = x !== alvo); } }, nome));
    return $("corpo").replaceChildren(...vivo, e("div.secoes", { role: "tablist" }, abas), ...alvos.map(x => x[1]));
  }
  $("corpo").replaceChildren(...vivo, e("h2", {}, d.itens.length ? "Vídeos" : d.falhou ? "Os vídeos deste canal não carregaram. Atualize a página para tentar de novo." : "Nenhum vídeo publicado neste canal."), grade(d.itens));
}

let contaAnt = "";
function pintaConta() {
  const c = logado(), chave = JSON.stringify([A.plataforma, c]);
  if (chave === contaAnt) return;                    // refazer a cada estado faria a foto piscar
  contaAnt = chave;
  $("conta").replaceChildren(c ? avatar(c.avatar, c.nome, ".m") : ic("conta"), e("span", {}, c ? c.nome : "Entrar"), icone(e("i.seta"), "abaixo"));
  $("conta").title = c ? `${nomePlat()}: ${c.nome}` : "Contas da Kick, Twitch e YouTube"; $("conta").classList.toggle("com", !!c);
}
function pintaVersao(v) {
  $("versao").hidden = !v; if (!v) return;
  const b = $("versaoBt"), t = { nova: "", baixando: `Baixando ${v.pct}%`, pronta: "Reiniciando…", erro: "Tentar novamente" }[v.fase];
  b.lastElementChild.replaceChildren(...(t ? [t] : [e("em", {}, "Atualizar para "), "v" + v.versao]));
  b.title = v.texto || `Nova versão disponível: v${v.versao}`; b.disabled = v.fase === "baixando" || v.fase === "pronta"; $("versaoX").hidden = b.disabled;
}
function menuContas() {
  const acao = (nome, dica, faz) => e("button.bt", { role: "menuitem", title: dica, onclick: () => { fechaMenu(); faz(); } }, nome);
  abreMenu($("conta"), [
    ...A.plataformas.filter(p => p.id !== "music").map(p => {            // o YouTube Music usa a conta do YouTube
      const c = A.st.contas[p.id];
      return e("div.conta", {}, avatar(c && c.avatar, c ? c.nome : p.nome, ".m"), e("div.txt", {}, e("b", {}, c ? c.nome : p.nome), e("small", { title: c && c.detalhe }, c ? [p.nome, c.detalhe].filter(Boolean).join(" · ") : "Sem conta conectada")),
        c ? [acao("Trocar", p.id === "youtube" ? "Trocar de conta ou canal" : `Trocar de conta: ${p.nome}`, () => manda("entrar", p.id)), acao("Sair", `Sair da conta: ${p.nome}`, () => manda("sair", p.id))] : acao("Entrar", `Entrar: ${p.nome}`, () => manda("entrar", p.id)));
    }), e("hr"), { icone: "baixar", nome: "Buscar atualização", faz: () => manda("procurar_versao") }, { icone: "play", nome: "Ver o tour", faz: () => abreTour() }, videoNoPlayer() && { icone: "ajustes", nome: "Ver o tour do vídeo", faz: () => abreTour(PASSOS_VIDEO) }, { icone: "problema", nome: "Relatar problema", faz: () => manda("relatar") }].filter(Boolean), true);
}

// com um vídeo já aberto, o clique pergunta onde abrir em vez de trocar o que está tocando
function abreSeguido(c, botao) {
  if (!c.aovivo || !c.tocavel) return abreCanal(c.plataforma, c.ref);
  const { telas } = A.st, igual = (a, b) => (a || "").toLowerCase() === (b || "").toLowerCase();
  if (!telas.length || telas.some(t => t.plataforma === c.plataforma && igual(t.ref, c.ref))) return toca(c.chave);
  const cheio = telas.length > 3;
  abreMenu(botao, [
    { icone: "mais", nome: cheio ? "Nova tela (limite de 4)" : "Abrir em nova tela", fora: cheio, faz: () => toca(c.chave, true) },
    { icone: "play", nome: `Trocar ${A.sel ? A.sel.canal || "a tela atual" : "a tela atual"}`, faz: () => toca(c.chave) },
    { icone: "conta", nome: "Ver canal", faz: () => abreCanal(c.plataforma, c.ref) }]);
}
let donoMenu = null;
function abreMenu(botao, opcoes, contas) {
  const m = $("menu");
  if (donoMenu === botao) return fechaMenu();
  donoMenu = botao;
  m.classList.toggle("contas", !!contas); document.body.classList.toggle("menuContas", !!contas);
  m.replaceChildren(...opcoes.map(o => o instanceof Node ? o : e("button", { role: "menuitem", disabled: o.fora, onclick: () => { fechaMenu(); o.faz(); } }, ic(o.icone), e("span", {}, o.nome))));
  m.hidden = false; $("conta").setAttribute("aria-expanded", botao === $("conta"));
  const b = botao.getBoundingClientRect(), r = m.getBoundingClientRect(), v = $("mini").getBoundingClientRect();
  let x = Math.max(12, Math.min(b.x + b.width / 2 - r.width / 2, innerWidth - r.width - 12));
  let y = b.bottom + 4 + r.height > innerHeight - 8 ? Math.max(8, b.y - r.height - 4) : b.bottom + 4;
  if (contas) { x = innerWidth - r.width - 16; y = 70; }
  // o minivídeo é nativo e ficaria por cima do menu
  if (v.width && x + r.width > v.x && y + r.height > v.y && y < v.bottom) x = Math.max(12, v.x - r.width - 8);
  m.style.left = x + "px"; m.style.top = y + "px";
  m.querySelector("button:enabled").focus({ focusVisible: false });
}
function fechaMenu() { donoMenu = null; $("conta").setAttribute("aria-expanded", "false"); $("menu").hidden = true; document.body.classList.remove("menuContas"); }

const convite = (p, texto = "Entre para ver os canais que você segue e conversar no chat.") => e("div.faixa", {}, e("span", {}, `Sem conta conectada: ${nomePlat(p)}. ${texto}`), e("button.bt.forte", { onclick: () => manda("entrar", p) }, "Conectar"));
const ninguem = "Você ainda não segue ninguém aqui.";
let seg = null, segQuando = 0;                 // última lista de seguidos: {p, lista, erro}
function marcaTocando() {
  const abertos = new Set(A.st.telas.map(t => `${t.plataforma}:${(t.ref || "").toLowerCase()}`));
  marcaDepois();
  document.querySelectorAll("[data-canal]").forEach(x => x.classList.toggle("tocando", abertos.has(x.dataset.canal)));
}
const chaveCanal = c => `${c.plataforma}:${(c.ref || "").toLowerCase()}`;
function pintaSeguindo() {
  const p = A.pagina.plataforma, s = seg && seg.p === p ? seg : null, corpo = [];
  $("cabeca").replaceChildren(titulo("Seguindo"));
  if (!A.st.contas[p]) corpo.push(convite(p));
  else if (!s) corpo.push(e("div.vazio", {}, "Carregando…"));
  else {
    if (s.erro) corpo.push(e("div.faixa", {}, e("span", {}, `Os canais seguidos não carregaram. ${s.erro}`), e("button.bt", { onclick: () => carregaSeguidos() }, "Tentar de novo")));
    else if (!s.lista.length) corpo.push(e("div.vazio", {}, ninguem));
    const vivos = s.lista.filter(c => c.aovivo).length;
    if (s.lista.length) corpo.push(e("div.situacao", {}, e("span", {}, `${s.lista.length} canais · ${vivos} ao vivo${s.lista.some(c => c.incompleta) ? " · a Twitch não entregou todos os canais offline" : ""}`)));
    corpo.push(...s.lista.map(c => linhaCanal(c, [c.aovivo ? c.publico || "Ao vivo" : "Offline", c.categoria].filter(Boolean).join(" · "), c.aovivo ? c.titulo : "")));
  }
  $("corpo").replaceChildren(...corpo); marcaTocando();
}
function linhaCanal(c, detalhe, titulo) {
  return e("div.linha" + (c.aovivo ? "" : ".off"), { "data-canal": chaveCanal(c), onclick: ev => { if (!ev.target.closest("button")) abreCanal(c.plataforma, c.ref); } }, avatar(c.avatar, c.canal, ".p"),
    e("div.txt", {}, e("button", { onclick: () => abreCanal(c.plataforma, c.ref) }, e("b", {}, c.canal)), titulo && e("span.tit", { title: titulo }, titulo), e("small" + (c.aovivo ? ".vivo" : ""), {}, detalhe)),
    c.aovivo && c.tocavel && e("button.bt.forte", { onclick: () => toca(c.chave) }, ic("play"), "Assistir"), c.aovivo && c.tocavel && e("button.ic", { "aria-label": "Abrir em nova tela", title: "Nova tela", onclick: () => toca(c.chave, true) }, ic("mais")));
}

async function carregaSeguidos(limpa) {
  const p = A.plataforma, alvo = $("seguidos");
  if (limpa) { alvo.replaceChildren(); seg = null; }
  if (p === "music") return;
  let lista = [], erro = "";
  segQuando = Date.now();
  try { lista = await pede("seguidos", p); } catch (x) { erro = x.message; }
  if (p !== A.plataforma) return;
  seg = { p, erro, lista: erro && seg ? seg.lista : lista };       // com erro, a lista anterior continua à vista
  if (A.pagina.tipo === "seguindo") { const y = $("inicio").scrollTop; pintaSeguindo(); $("inicio").scrollTop = y; }
  if (erro) return alvo.replaceChildren(e("div.faixa", {}, e("span", {}, `Os canais seguidos não carregaram. ${erro}`), e("button.bt", { onclick: () => carregaSeguidos() }, "Tentar de novo")));
  // no YouTube, o convite para entrar já vem com a vitrine
  if (!logado() && p !== "youtube") return alvo.replaceChildren(convite(p));
  if (!lista.length && logado()) return alvo.replaceChildren(e("h2", {}, p === "youtube" ? "Inscrições" : "Canais seguidos"), e("p.fraco", {}, p === "youtube" ? "Nenhum canal inscrito recente." : ninguem));
  const rolagem = alvo.querySelector(".fila")?.scrollLeft || 0;
  alvo.replaceChildren(...(lista.length ? [e("h2", {}, p === "youtube" ? "Inscrições" : "Canais seguidos"), e("div.fila", {}, lista.map(c => e("button.pessoa" + (c.aovivo ? ".on" : ".off"), { title: c.titulo || c.canal, "data-canal": chaveCanal(c), "aria-haspopup": c.aovivo ? "menu" : null, onclick: ev => abreSeguido(c, ev.currentTarget) }, avatar(c.avatar, c.canal), e("b", {}, c.canal), e("small", {}, c.aovivo ? c.numero || "ao vivo" : "offline"))))] : []));
  if (rolagem) alvo.querySelector(".fila").scrollLeft = rolagem;
  marcaTocando();
}

// ---- chat ----
const linhas = new Map();
let grudado = true, chatTopo = 0, chatAltura = 0;
function gruda() { const cx = $("mensagens"); cx.scrollTop = cx.scrollHeight; chatTopo = cx.scrollTop; chatAltura = cx.clientHeight; }
const botaoRaid = (tela, chave, nome) => e("button.bt.raid", { title: `Assistir ${nome}`, onclick: ev => { ev.stopPropagation(); $("aviso").hidden = true; tenta(pede("raid", tela, chave).then(t => { if (t !== null) mostra("player"); })); } }, `Assistir ${nome}`);
function corpoMsg(m) {
  if (m.nota) return [m.nota, m.raid && botaoRaid(A.chat.tela, m.id, m.raid)];
  return [m.hora && e("time", {}, m.hora), m.resposta && e("small", {}, "↪ " + m.resposta), m.selo && e("span.sel", { style: `background:${m.seloCor}` }, m.selo), e("b", { style: `color:${m.cor}` }, m.autor),
    ...m.partes.map(p => p.t === "img" ? e("img", { src: p.u, alt: p.v, title: p.v }) : p.t === "link" ? e("a", { onclick: () => manda("link", p.u), title: p.u }, p.v) : p.v), m.rodape && e("small.rodape", {}, m.rodape), m.erro && e("small.erro", {}, m.erro)];
}
let naoLidas = 0;
function pintaNovas() { if (grudado) naoLidas = 0; $("novasBt").hidden = grudado; $("novasBt").textContent = naoLidas > 1 ? `${naoLidas} mensagens novas` : naoLidas ? "1 mensagem nova" : "Ver as mais novas"; }
function poe(novas) {
  const cx = $("mensagens");
  for (const m of novas) {
    if (!grudado && !m.nota && !linhas.has(m.id)) naoLidas++;
    const el = e("div.m" + (m.nota ? ".nota." + m.tom : "") + (m.pendente ? ".pend" : ""), {}, corpoMsg(m)), velho = linhas.get(m.id);
    if (velho) velho.replaceWith(el); else cx.append(el);
    linhas.set(m.id, el);
  }
  pintaNovas();
  while (linhas.size > 400 && grudado) { const [k, el] = linhas.entries().next().value; el.remove(); linhas.delete(k); }
  if (grudado) gruda();
}
const rascunhos = new Map(), chaveChat = c => c.tela + c.titulo;
function abreChat(d) {
  // cada chat guarda o próprio rascunho: trocar de tela não leva o texto para o canal errado
  if (A.chat) rascunhos.set(chaveChat(A.chat), $("msg").value);
  $("msg").value = d && rascunhos.get(chaveChat(d)) || "";
  A.chat = d; A.emotes = null; $("emotes").hidden = true; linhas.clear(); $("mensagens").textContent = ""; grudado = true; pintaNovas(); mudouTexto();
  if (d) poe(d.mensagens);
  pintaChat();
}
function pintaChat() {
  const c = A.chat, abrindo = A.sel && ["resolving", "loading", "waiting"].includes(A.sel.estado);
  $("chatTitulo").textContent = c ? c.titulo + (c.estado === "connected" ? "" : c.estado === "offline" ? " (desconectado)" : " (conectando…)") : abrindo ? "O chat abre junto com o vídeo." : A.sel && A.sel.chat === "fechado" ? "Você fechou o chat desta tela." : "Este vídeo não tem chat.";
  $("fecharChat").hidden = !c; $("abrirChat").hidden = !!c || !(A.sel && A.sel.chat === "fechado");
  const comChat = A.st.telas.filter(t => t.chat); $("telasChat").hidden = comChat.length < 2;
  const chaveT = JSON.stringify(comChat.map(t => [t.tela, t.sel, t.canal, t.chat]));
  if ($("telasChat").dataset.k !== chaveT) {
    $("telasChat").dataset.k = chaveT;
    $("telasChat").replaceChildren(...comChat.map(t => e("button" + (t.sel ? ".on" : "") + (t.chat === "fechado" ? ".fora" : ""), { role: "tab", "aria-selected": String(t.sel), title: `Chat de ${t.canal || t.titulo}`, onclick: () => manda("selecionar", t.tela) }, e("i", { style: `background:${(A.plataformas.find(p => p.id === t.plataforma) || {}).cor}` }), e("span", {}, t.canal || t.titulo))));
  }
  $("mensagens").dataset.vazio = c ? c.vazio : "";
  const f = c && c.fixada; $("fixada").hidden = !f; if (f) $("fixada").replaceChildren(e("div", {}, "📌 ", corpoMsg(f)), e("button.ic", { title: "Esconder", "aria-label": "Esconder a mensagem fixada", onclick: () => manda("esconder_fixada") }, ic("fechar")));
  $("regras").hidden = !(c && c.regras); $("regras").textContent = c ? c.regras : "";
  $("restricao").hidden = !(c && c.restricao); $("restricao").textContent = c ? c.restricao : "";
  pintaEnquete(c && c.enquete); pintaEnvio();
  if (c && A.emotes && A.nEmotes !== c.nEmotes) { A.emotes = null; if (!$("emotes").hidden) carregaEmotes(); }
  $("escreve").hidden = !(c && c.logado); $("entrarChat").hidden = !c || c.logado; $("emoteBt").hidden = !c; if (c) $("msg").placeholder = c.dica;
}
function largura(px) { A.largura = Math.max(300, Math.min(460, Math.round(px))); document.documentElement.style.setProperty("--largura", A.largura + "px"); }

// ---- escrever ----
let relogioTexto;
function mudouTexto() {
  const i = $("msg"); i.style.height = "auto"; i.style.height = Math.min(130, i.scrollHeight) + "px";
  $("enviarBt").disabled = !i.value.trim();
  clearTimeout(relogioTexto);
  if (!i.value.trim()) { A.conta = null; return pintaEnvio(); }
  relogioTexto = setTimeout(async () => { const t = i.value, c = await pede("partes", t).catch(() => null); if (i.value === t) { A.conta = c; pintaEnvio(); } }, 120);
}
function pintaEnvio() {
  const el = $("conta-letras"), c = A.conta, [feitas, total] = A.chat ? A.chat.envio : [0, 0];
  el.textContent = total > 1 ? `Enviando ${feitas} de ${total}…` : c && c.partes > 1 ? `Texto longo: será enviado em ${c.partes} partes` : c && c.partes ? `${c.letras} de ${c.limite} caracteres` : "";
  el.classList.toggle("longo", total > 1 || !!(c && c.partes > 1)); el.hidden = !el.textContent;
}

// ---- enquete ----
let enqueteAnt = "";
const partes = l => l.map(p => p.t === "img" ? e("img", { src: p.u, alt: p.v }) : p.v);
function pintaEnquete(q) {
  const chave = JSON.stringify(q || null);
  if (chave === enqueteAnt) return;                  // refazer a cada voto perderia o clique em andamento
  enqueteAnt = chave; $("enquete").hidden = !q;
  if (!q) return $("enquete").replaceChildren();
  $("enquete").replaceChildren(
    e("div.cabE", {}, e("b", {}, q.fechada ? "Resultado" : "Enquete"), e("small", {}, q.sobre), e("button.ic", { title: "Ocultar esta enquete", "aria-label": "Ocultar esta enquete", onclick: () => manda("esconder_enquete") }, ic("fechar"))),
    e("p", {}, partes(q.pergunta)),
    ...q.opcoes.map(o => e("button.opcao" + (o.minha ? ".minha" : ""), { disabled: !q.pode, "aria-pressed": o.minha, style: `--pct:${Math.max(0, o.pct)}%`, onclick: () => manda("votar", o.i) }, e("span", {}, o.minha && ic("certo"), partes(o.partes)), o.pct >= 0 && e("small", {}, o.pct + "%"))),
    e("div.pe" + (q.erro ? ".erro" : ""), {}, e("small", {}, q.texto), q.refazer >= 0 && e("button.bt", { onclick: () => manda("votar", q.refazer) }, "Tentar de novo"), !q.logado && !q.fechada && e("button.bt.forte", { onclick: () => manda("entrar", "youtube") }, "Entrar para votar")));
}

// ---- emotes ----
function abreEmotes() { const cx = $("emotes"); cx.hidden = !cx.hidden; if (!cx.hidden) { if (A.emotes) pintaEmotes(); else carregaEmotes(); } }
async function carregaEmotes() {
  $("emotes").replaceChildren(e("p", {}, "Carregando…"));
  const chat = A.chat, n = chat && chat.nEmotes, l = await pede("emotes").catch(() => []);
  if (chat && A.chat && chat.tela !== A.chat.tela) return;
  A.emotes = l; A.nEmotes = n; A.emoteAba = 0; pintaEmotes();
}
function pintaEmotes() {
  const cx = $("emotes"), area = e("div.gradeE"), pe = e("div");
  if (!A.emotes.length) return cx.replaceChildren(e("p", {}, "Este chat não tem emotes."));
  let mostrados = 0, lista = [];
  const mais = () => {
    area.append(...lista.slice(mostrados, mostrados + 240).map(m => e("button" + (m.u ? "" : ".uni"), { type: "button", title: m.nome + (m.inscritos ? " (apenas inscritos)" : ""), onclick: () => insere(m) }, m.u ? e("img", { src: m.u, alt: m.nome, loading: "lazy" }) : m.nome)));
    mostrados = Math.min(lista.length, mostrados + 240);
    pe.replaceChildren(...(mostrados < lista.length ? [e("button.bt.larga", { type: "button", onclick: mais }, `Mostrar mais (${lista.length - mostrados})`)] : []));
  };
  const enche = () => {
    const t = busca.value.trim().toLowerCase();
    lista = t ? A.emotes.flatMap(s => s.emotes).filter(m => m.nome.toLowerCase().includes(t)) : A.emotes[A.emoteAba].emotes;
    abas.forEach((b, i) => b.classList.toggle("on", !t && i === A.emoteAba));
    mostrados = 0; area.replaceChildren(); mais();
    if (!lista.length) pe.replaceChildren(e("p", {}, `Nenhum emote encontrado para “${busca.value.trim()}”.`));
  };
  const busca = e("input", { type: "search", placeholder: "Buscar emote", "aria-label": "Buscar emote", oninput: enche });
  const abas = A.emotes.map((s, i) => e("button", { type: "button", onclick: () => { A.emoteAba = i; busca.value = ""; enche(); } }, `${s.titulo} (${s.emotes.length})`));
  cx.replaceChildren(busca, e("div.abasE", {}, abas), e("div.rolaE", {}, area, pe)); enche();
}
function insere(m) {                                 // entra onde está o cursor
  const i = $("msg"), antes = i.value.slice(0, i.selectionStart);
  i.setRangeText(m.u ? (antes && !/\s$/.test(antes) ? " " : "") + m.insere + " " : m.insere, i.selectionStart, i.selectionEnd, "end");
  i.focus(); mudouTexto();
}

// ---- teclado ----
function atalho(t) {
  if (tourAberto()) return t === "esc" ? fechaTour() : undefined;
  if (TECLAS_MUSICA[t]) return TECLAS_MUSICA[t]();
  if (t === "esc") { if (!$("veu").hidden) return fechaDialogo(); if (donoMenu) fechaMenu(); else if (A.st.cheia) manda("cheia"); else if (!$("emotes").hidden) $("emotes").hidden = true; else if (A.vista === "player") mostra("inicio"); else if (M.aberto) abreTocando(false); else volta(); return; }
  if (A.vista !== "player" && M.st && M.st.faixa && teclaDaMusica(t)) return;
  if (!A.sel) return;
  if (t === "topo") return trocaTopo();
  if (t === "s") return pulaAnuncio();
  const passo = { espaco: ["pausar"], m: ["mudo"], f: ["cheia"], r: ["rever"], p: ["pip"], n: ["estatisticas"], esquerda: ["pular", -10], direita: ["pular", 10], cima: ["volume_passo", 5], baixo: ["volume_passo", -5] }[t];
  if (passo) manda(...passo);
  else if (t === "c") { A.painel = !A.painel; pinta(); }
  else if (A.st.telas[t - 1]) manda("selecionar", A.st.telas[t - 1].tela);
}
const TECLAS = { " ": "espaco", ArrowLeft: "esquerda", ArrowRight: "direita", ArrowUp: "cima", ArrowDown: "baixo", Escape: "esc", 1: "1", 2: "2", 3: "3", 4: "4", m: "m", f: "f", c: "c", r: "r", p: "p", n: "n", s: "s", MediaPlayPause: "mTocar", MediaPlay: "mTocar", MediaPause: "mTocar", MediaTrackNext: "mProxima", MediaTrackPrevious: "mAnterior" };
// com o vídeo no canto, setas e espaço são da página; som, tela cheia e Esc valem sempre
const valeAqui = t => A.vista === "player" || ["esc", "m", "f", "p"].includes(t) || !!TECLAS_MUSICA[t] || !!(M.st && M.st.faixa && ["espaco", "esquerda", "direita"].includes(t));
// clique de mouse não deixa o foco no botão: senão o espaço repetiria o último botão (ex.: Fechar)
addEventListener("click", ev => { const b = ev.target.closest && ev.target.closest("button"); if (b && ev.detail > 0 && document.activeElement === b) b.blur(); });
addEventListener("keydown", ev => {
  const t = TECLAS[ev.key.length === 1 ? ev.key.toLowerCase() : ev.key], el = ev.target, texto = el.matches && el.matches("input:not([type=range]), select, textarea");
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "b") { ev.preventDefault(); return trocaTopo(); }
  if (!t || ev.ctrlKey || ev.altKey || ev.metaKey) return;
  if (texto) { if (t === "esc") el.blur(); return; }
  if (t === "espaco" && el.matches && el.matches("button")) return;        // espaço aciona o botão focado
  if (!valeAqui(t)) return;
  ev.preventDefault(); atalho(t);
});

// ---- ligações ----
function liga() {
  document.querySelectorAll("i[data-i]").forEach(i => icone(i, i.dataset.i));
  const clique = { marca: () => vaiPara(A.plataforma), irPlayer: () => mostra(A.vista === "player" ? "inicio" : "player"), atualizar: () => { if (A.vista === "player") mostra("inicio"); carrega(); carregaSeguidos(); },
    pausar: () => manda("pausar"), miniPausa: () => manda("pausar"), rever: () => manda("rever"), pulaAnuncio, mudo: () => manda("mudo"), destaque: () => manda("destaque"), cheia: () => manda("cheia"), pip: () => manda("pip"), stats: () => manda("estatisticas"),
    nova: () => { mostra("inicio"); avisa("Escolha uma live e clique em “Nova tela” no cartão."); }, painelBt: () => { A.painel = !A.painel; pinta(); },
    fecharTela: () => manda("fechar", A.sel.tela), miniFecha: () => manda("fechar", A.sel.tela), miniAbre: () => mostra("player"), miniNome: () => mostra("player"), dCanal: () => abreCanal(A.sel.plataforma, A.sel.ref),
    entrarChat: () => manda("entrar", A.sel.plataforma), emoteBt: abreEmotes, novasBt: () => { grudado = true; pintaNovas(); gruda(); }, aviso: () => { $("aviso").hidden = true; if ($("aviso").dataset.relatar) manda("relatar"); },
    limpaBusca: () => { $("busca").value = ""; $("busca").focus(); }, fecharChat: () => manda("fechar_chat", A.sel.tela), abrirChat: () => manda("abrir_chat", A.sel.tela),
    inscrever: ev => { const d = A.video.dados; segue("youtube", d.ref, d.canal, !d.inscrito, ev.currentTarget); },
    conta: menuContas, versaoBt: () => manda("atualizar_app"), versaoX: () => manda("dispensar_versao") };
  for (const [id, fn] of Object.entries(clique)) $(id).onclick = fn;
  document.querySelectorAll(".abas button").forEach(b => b.onclick = () => { A.aba = b.dataset.aba; pinta(); });
  $("formBusca").onsubmit = ev => { ev.preventDefault(); const t = $("busca").value.trim(); fechaSugestoes(); if (!t) return; abreTocando(false);
    if (/^(https?:\/\/)?music\.youtube\.com\//i.test(t) && A.plataforma !== "music") { guarda(); trocaPlataforma("music"); $("busca").value = t; }
    const p = { tipo: "busca", plataforma: A.plataforma, termo: t }, igual = chavePagina(A.pagina) === chavePagina(p); visitadas.delete(chavePagina(p));      // buscar de novo traz resultados novos
    if (igual) { mostra("inicio"); carrega(); } else entra(p); };
  $("escreve").onsubmit = ev => { ev.preventDefault(); const t = $("msg").value; if (t.trim()) { $("msg").value = ""; mudouTexto(); $("emotes").hidden = true; grudado = true; pintaNovas(); tenta(pede("enviar", t)); } };
  $("msg").oninput = mudouTexto;
  $("msg").onkeydown = ev => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $("escreve").requestSubmit(); } };
  const b = $("borda"); b.onpointerdown = ev => {
    b.setPointerCapture(ev.pointerId); b.classList.add("on");
    b.onpointermove = m => { largura(innerWidth - 16 - m.clientX); ajusta(); };
    b.onpointerup = b.onpointercancel = () => { b.onpointermove = b.onpointerup = b.onpointercancel = null; b.classList.remove("on"); manda("largura", A.largura); };
  };
  const v = $("volume"); v.oninput = () => { A.arrastaVol = true; faixa(v, +v.value, 100); manda("volume", +v.value); }; v.onchange = () => { A.arrastaVol = false; v.blur(); };
  // soltar no ponto de partida não gera "change"
  const solta = () => { A.arrastaVol = false; if (A.arrasta) { A.arrasta = false; A.pos = +t.value; manda("posicao", A.pos); } };
  addEventListener("pointerup", solta); addEventListener("pointercancel", solta); addEventListener("blur", solta);
  const t = $("tempo"); t.oninput = () => { A.arrasta = true; A.pos = +t.value; pintaTempo(); }; t.onchange = () => { solta(); t.blur(); }; t.onblur = solta;
  const cx = $("mensagens"); cx.onscroll = () => {
    if (cx.scrollHeight - cx.scrollTop - cx.clientHeight < 40) grudado = true;
    else if (cx.scrollTop < chatTopo && cx.clientHeight === chatAltura) grudado = false;      // só a pessoa rola para cima; a caixa mudar de tamanho não conta
    else if (grudado) gruda();
    chatTopo = cx.scrollTop; chatAltura = cx.clientHeight; pintaNovas();
  };
  cx.addEventListener("load", () => { if (grudado) gruda(); }, true);   // emote carregou e empurrou o texto
  $("inicio").onscroll = () => { if (A.pagina.mais) A.pagina.mais(); const y = $("inicio").scrollTop; if (!$("inicio").hidden) A.pagina.rolagem = y; $("topo").classList.toggle("solido", y > 40); $("fundo").style.opacity = y > 40 ? Math.max(0, .8 - y / 320) : ""; };
  addEventListener("pointerdown", ev => { if (donoMenu && !$("menu").contains(ev.target) && !donoMenu.contains(ev.target)) fechaMenu(); });
  addEventListener("scroll", ev => { if (donoMenu && ev.target !== $("mensagens")) fechaMenu(); }, true); addEventListener("resize", fechaMenu);
  $("menu").onkeydown = ev => { const d = { ArrowDown: 1, ArrowUp: -1 }[ev.key]; if (!d) return; const l = [...$("menu").querySelectorAll("button:enabled")]; ev.preventDefault(); ev.stopPropagation(); l[(l.indexOf(document.activeElement) + d + l.length) % l.length].focus(); };
  addEventListener("resize", ajusta); new ResizeObserver(ajusta).observe($("palco"));
  ligaMusica(); ligaTour();
  new ResizeObserver(() => { if (grudado) gruda(); }).observe(cx);          // a tela cheia e a janela menor mudam a altura do chat
  setInterval(() => { if (!logado() || document.hidden) return; if (A.pagina.tipo === "inscricoes") { if (A.vista === "inicio") renova(); } else carregaSeguidos(); }, 60000);
}
// só depois do musica.js: o canal pode responder entre um arquivo e outro, e a página abriria vazia
addEventListener("DOMContentLoaded", () => new QWebChannel(qt.webChannelTransport, async canal => {
  ponte = canal.objects.ponte;
  ponte.evento.connect((nome, json) => eventos[nome] && eventos[nome](JSON.parse(json)));
  liga();
  const d = await pede("iniciar");
  if (d.largura) largura(d.largura);
  A.semTopo = d.semTopo;
  A.plataformas = d.plataformas; A.st.contas = d.contas; A.ordens = d.ordens; A.idiomas = d.idiomas; A.idiomasDestaque = d.idiomasDestaque;
  const a = d.abrir;                                  // canal ou vídeo pedido na linha de comando
  vaiPara(a ? a.plataforma : d.plataforma);
  if (a && a.tipo === "canal") abreCanal(a.plataforma, a.alvo);
  else if (a) entra({ tipo: "busca", plataforma: a.plataforma, termo: a.tipo === "video" ? ({ twitch: "https://www.twitch.tv/videos/", kick: "https://kick.com/" }[a.plataforma] || "https://youtu.be/") + a.alvo : a.alvo });
  T.sempre = d.tourLigado; T.video = d.tourVideo; if (d.tour) abreTour();
}));
