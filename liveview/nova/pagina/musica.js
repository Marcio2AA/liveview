"use strict";
// YouTube Music, seção da aba YouTube. Usa as peças do app.js (e, ic, fundo, pede, manda, abreMenu, avisa…) e guarda o próprio estado em M.
const M = { st: null, fila: [], pos: 0, dur: 0, arrasta: false, arrastaVol: false, aberto: false, aba: "fila", letra: null, relacionados: null };
const SECOES_MUSIC = [["vitrine", "Início"], ["explorar", "Explorar"], ["biblioteca", "Biblioteca"], ["ouvidas", "Histórico"]];
const ABAS_BIBLIOTECA = [["playlists", "Playlists"], ["musicas", "Músicas"], ["albuns", "Álbuns"], ["artistas", "Artistas"], ["inscricoes", "Inscrições"], ["podcasts", "Podcasts"]];
const PRIVACIDADE = [["PRIVATE", "Particular"], ["UNLISTED", "Não listada"], ["PUBLIC", "Pública"]];
const naConta = () => !!A.st.contas.music;
const comConta = faz => naConta() ? faz() : manda("entrar", "music");
const linkMusic = x => "https://music.youtube.com/" + (x.id ? "watch?v=" + x.id : x.ref && x.ref.startsWith("VL") ? "playlist?list=" + x.ref.slice(2) : x.ref && x.ref.startsWith("UC") ? "channel/" + x.ref : x.ref ? "browse/" + x.ref : "playlist?list=" + (x.toca || x.lista || ""));
const deLista = x => (x.toca || x.lista || (x.ref && x.ref.startsWith("VL") ? x.ref.slice(2) : ""));

// ---- ir a uma página ----
function abreNoMusic(ref, params) {
  if (!ref) return;
  abreTocando(false);
  const p = { tipo: "navega", plataforma: "music", ref, params: params || "" };
  if (A.plataforma === "music" && A.pagina && chavePagina(A.pagina) === chavePagina(p)) return mostra("inicio");
  guarda();                                         // antes de trocar a plataforma: a página que sai ainda é a da outra
  trocaPlataforma("music"); A.trilha.push(A.pagina); abrePagina(p);
}
function abreItem(x, ctx) {
  if (x.fora) return avisa("Esta música não está disponível.", "erro");
  if (x.id) return tocaFaixa(x, ctx);
  if (x.ref) return abreNoMusic(x.ref, x.params);
  if (deLista(x)) return tocaLista(x);
}
const tocaFaixa = (x, ctx) => tenta(pede("mus_tocar", x, ctx || { lista: x.lista, params: x.params }));
const tocaLista = (x, aleatorio) => tenta(pede("mus_tocar", null, { lista: deLista(x), params: x.tipo === "mix" ? x.params : "", aleatorio: !!aleatorio }));
const tocaPonto = p => p.id ? tenta(pede("mus_tocar", { id: p.id, tipo: "faixa", titulo: "Carregando…", artistas: [], artista: "", capa: "", dur: "" }, { lista: p.lista, params: p.params })) : tocaLista({ toca: p.lista, params: p.params, tipo: "mix" });
const criaMix = x => x.id ? tocaFaixa(x, { lista: "RDAMVM" + x.id, params: "wAEB" }) : tenta(pede("mus_tocar", null, { lista: "RDAMPL" + deLista(x), params: "wAEB" }));

// ---- carregar ----
async function carregaMusica(p, meu) {
  $("seguidos").hidden = true; $("fundo").classList.remove("on");
  const pronto = () => { if (meu === pedido) $("atualizar").disabled = false; };
  const nome = (SECOES_MUSIC.find(s => s[0] === p.tipo) || [])[1];
  if (p.tipo === "biblioteca") p.aba = p.aba || "playlists";
  const cab = [titulo(p.tipo === "busca" ? `Busca: ${p.termo}` : p.tipo === "vitrine" ? "YouTube Music" : nome || "YouTube Music",
    p.tipo === "biblioteca" && naConta() && e("button.bt.forte", { onclick: () => dialogoPlaylist() }, ic("mais"), "Nova playlist"))];
  if (p.tipo === "biblioteca" && naConta()) cab.push(e("div.secoes.assuntos", {}, ABAS_BIBLIOTECA.map(([k, n]) => e("button" + (k === p.aba ? ".on" : ""), { onclick: () => { p.aba = k; carrega(); } }, n))));
  $("cabeca").replaceChildren(...cab);
  if ((p.tipo === "biblioteca" || p.tipo === "ouvidas") && !naConta()) { pronto(); return $("corpo").replaceChildren(convite("youtube", p.tipo === "ouvidas" ? "Entre para ver o que você ouviu." : "Entre para ver suas playlists, músicas, álbuns e artistas.")); }
  $("corpo").replaceChildren(e("div.vazio", {}, "Carregando…")); $("atualizar").disabled = true;
  try {
    const d = p.tipo === "busca" ? await pede("mus_busca", p.termo, p.filtro || "") : await pede("mus_pagina", p.tipo, p.tipo === "biblioteca" ? p.aba : p.ref || "", p.params || "");
    if (meu !== pedido) return;
    if (d.link) {
      A.pagina = A.trilha.pop() || { tipo: "vitrine", plataforma: "music" }; $("busca").value = "";
      if (d.link.tipo === "pagina") { A.trilha.push(A.pagina); return abrePagina({ tipo: "navega", plataforma: "music", ref: d.link.ref, params: "" }); }
      pintaSecoes(); carrega(); return tocaPonto(d.link);
    }
    pintaPaginaMusica(p, d, cab);
  } catch (x) {
    if (meu === pedido) p.falhou = true, $("corpo").replaceChildren(e("div.vazio", {}, `Não deu para carregar. ${x.message}`, e("br"), e("button.bt.forte", { onclick: carrega }, "Tentar de novo")));
  } finally { pronto(); }
}

function pintaPaginaMusica(p, d, cab) {
  const c = d.cab || {}, corpo = [];
  if (p.tipo === "navega") cab = c.tipo === "artista" ? cabArtista(c) : c.tipo === "lista" ? cabLista(p, c, d) : [titulo(c.titulo || "YouTube Music")];
  if (p.tipo === "vitrine" && !naConta()) corpo.push(e("div.faixa", {}, e("span", {}, "Entre na sua conta do YouTube para ver suas recomendações, playlists e o que você curtiu."), e("button.bt.forte", { onclick: () => manda("entrar", "music") }, "Entrar")));
  if (p.tipo === "vitrine" && d.assuntos.length) cab.push(e("div.secoes.assuntos", {}, d.assuntos.map(a => { const on = a.params === p.params; return e("button" + (on ? ".on" : ""), { "aria-pressed": on, onclick: () => { p.params = on ? "" : a.params; carrega(); } }, a.nome); })));
  if (p.tipo === "busca") cab.push(e("div.secoes.assuntos", {}, [["", "Tudo"], ...d.filtros].map(([k, n]) => e("button" + (k === (p.filtro || "") ? ".on" : ""), { onclick: () => { p.filtro = k; carrega(); } }, n))));
  if (d.paises) cab.push(e("div.filtros", {}, escolha("País das paradas", d.paises.opcoes, d.paises.atual, v => { p.params = v; carrega(); })));
  $("cabeca").replaceChildren(...cab);
  const ctx = { pagina: p, cab: c, lista: c.tipo === "lista" ? c.lista : "", itens: c.minha ? d.secoes.flatMap(s => s.itens).filter(i => i.svid) : [] };
  const alvo = e("div.mPagina"); alvo.append(...d.secoes.flatMap(s => secaoMusica(s, ctx)));
  corpo.push(alvo);
  if (!d.secoes.length) corpo.push(e("div.vazio", {}, naConta() || !d.aviso ? { biblioteca: "Nada aqui ainda. O que você salvar no YouTube Music aparece nesta lista.", ouvidas: "Você ainda não ouviu nada nesta conta.", busca: "Nada encontrado. Tente outro nome." }[p.tipo] || "Esta página está vazia." : d.aviso));
  // as listas de uma seção só (playlist, busca filtrada, biblioteca) continuam na própria lista; as páginas, com mais seções
  const ultima = d.secoes.findLast(s => s.continua), pe = e("div.situacao.mPe", { hidden: true });
  let ficha = ultima ? ultima.continua : "", depois = d.mais, lista = ultima && alvo.querySelector(`[data-continua="1"]`), puxando = false;
  corpo.push(pe); $("corpo").replaceChildren(...corpo); marcaMusica();
  if (!ficha) { ficha = depois; depois = ""; lista = null; }
  p.mais = async forca => {
    if (!ficha || puxando || A.pagina !== p || (!forca && !perto())) return;
    puxando = true; pe.hidden = false; pe.replaceChildren(e("span", {}, "Carregando mais…"));
    let r; try { r = await pede("mus_mais", ficha, p.tipo === "busca"); } catch (x) { pe.replaceChildren(e("span.erro", {}, `Não deu para carregar mais. ${x.message}`), e("button.bt", { onclick: () => { puxando = false; p.mais(true); } }, "Tentar de novo")); return; }
    if (c.minha) ctx.itens.push(...r.itens.filter(i => i.svid));
    if (lista && r.itens.length) lista.append(...r.itens.map(x => lista.dataset.forma === "cartoes" ? cartaoMusica(x, ctx) : linhaMusica(x, ctx)));
    else alvo.append(...r.secoes.flatMap(s => secaoMusica(s, ctx)), ...(r.itens.length ? secaoMusica({ titulo: "", forma: "faixas", itens: r.itens }, ctx) : []));
    ficha = r.mais; if (!ficha && depois) { ficha = depois; depois = ""; lista = null; }
    puxando = false; pe.hidden = true; marcaMusica(); p.mais();
  };
  p.mais();
}

function cabArtista(c) {
  if (c.capa) { fundo($("fundo"), c.capa); $("fundo").classList.add("on"); }
  const bt = e("button.bt", { onclick: () => comConta(() => { bt.disabled = true; tenta(pede("mus_inscrever", c.canal, !c.inscrito).then(() => { c.inscrito = !c.inscrito; pinta(); avisa(c.inscrito ? `Inscrito em ${c.titulo}.` : `Inscrição cancelada em ${c.titulo}.`); })).then(() => bt.disabled = false); }) });
  const pinta = () => { bt.textContent = c.inscrito ? "Inscrito" : "Inscrever-se"; }; pinta();
  const sobre = e("p.mSobre", { title: "Mostrar ou recolher", onclick: () => sobre.classList.toggle("toda") }, c.sobre);
  return [e("div.heroi", {}, e("div", {}, btVoltar()), e("h1", {}, c.titulo), e("p", {}, [c.sub, c.inscritos].filter(Boolean).join(" · ")), c.sobre && sobre,
    e("div.acoes", {}, c.aleatorio && e("button.bt.forte", { onclick: () => tocaPonto(c.aleatorio) }, ic("aleatorio"), "Aleatório"), c.radio && e("button.bt", { onclick: () => tocaPonto(c.radio) }, ic("radio"), "Rádio"), c.canal && bt))];
}
function cabLista(p, c, d) {
  const alvo = { ref: p.ref, toca: c.lista, titulo: c.titulo, tipo: "playlist" }, temFaixas = d.secoes.some(s => s.itens.some(i => i.id));
  const guarda = e("button.bt", { onclick: () => comConta(() => { guarda.disabled = true; tenta(pede("mus_salvar_lista", c.lista, !c.salvo).then(() => { c.salvo = !c.salvo; pinta(); avisa(c.salvo ? "Salvo na biblioteca." : "Removido da biblioteca."); })).then(() => guarda.disabled = false); }) });
  const pinta = () => guarda.replaceChildren(ic(c.salvo ? "certo" : "mais"), c.salvo ? "Na biblioteca" : "Salvar na biblioteca"); pinta();
  const sobre = e("p.mSobre", { title: "Mostrar ou recolher", onclick: () => sobre.classList.toggle("toda") }, c.sobre);
  const primeira = () => { const f = d.secoes.flatMap(s => s.itens).find(i => i.id && !i.fora); return f && tocaFaixa(completaFaixa(f, c), { lista: c.lista }); };
  return [e("div.mCab", {}, btVoltar(), fundo(e("span.mCapaG"), c.capa), e("div.txt", {}, e("p", {}, c.sub), e("h1", {}, c.titulo), e("p", {}, ...creditos(c.artistas, c.artista), c.sub2 && `${c.artista || (c.artistas || []).length ? " · " : ""}${c.sub2}`), c.minha && e("p", {}, (PRIVACIDADE.find(x => x[0] === c.privacidade) || [])[1]), c.sobre && sobre,
    e("div.acoes", {}, temFaixas && c.lista && e("button.bt.forte", { onclick: primeira }, ic("play"), "Tocar"), temFaixas && c.lista && e("button.bt", { onclick: () => tocaLista(alvo, true) }, ic("aleatorio"), "Aleatório"), c.salvavel && c.lista && guarda,
      c.minha && e("button.bt", { onclick: () => dialogoPlaylist({ lista: p.ref, nome: c.titulo, descricao: c.descricao, privacidade: c.privacidade }) }, ic("lapis"), "Editar"),
      c.lista && e("button.ic", { "aria-label": "Mais opções", title: "Mais opções", "aria-haspopup": "menu", style: "background:var(--p2)", onclick: ev => abreMenu(ev.currentTarget, [...menuLista(alvo), ...(c.minha ? [{ icone: "lixo", nome: "Apagar playlist", faz: () => confirma(`Apagar a playlist “${c.titulo}”? Isso não pode ser desfeito.`, "Apagar", () => pede("mus_apagar", p.ref).then(() => { avisa("Playlist apagada."); esqueceBiblioteca(); if (A.pagina === p) { visitadas.delete(chavePagina(p)); A.trilha.length ? voltaSem(p) : vaiPara("music"); } })) }] : [])]) }, ic("pontos")))))];
}
function voltaSem(p) { volta(); visitadas.delete(chavePagina(p)); }
const esqueceBiblioteca = () => { for (const x of [...visitadas.values(), ...A.trilha]) if (x.plataforma === "music" && x.tipo === "biblioteca") x.guardado = null; };

// ---- seções e itens ----
const creditos = (artistas, texto) => artistas && artistas.length ? artistas.flatMap((a, i) => [i ? ", " : "", e("button.mLink", { onclick: ev => { ev.stopPropagation(); abreNoMusic(a.ref); } }, a.nome)]) : [texto || ""];
// as linhas do álbum vêm sem capa nem artista: isso está no cabeçalho da página
const completaFaixa = (x, c) => c && c.tipo === "lista" ? { ...x, capa: x.capa || c.capa, artistas: x.artistas && x.artistas.length ? x.artistas : c.artistas, artista: x.artista || c.artista } : x;
function secaoMusica(s, ctx) {
  const cab = (s.titulo || s.mais || s.tudo) && e("div.cabH2", {}, e("h2", {}, s.titulo), e("small", {}, s.acima), s.tudo && e("button.bt", { onclick: () => tocaPonto(s.tudo) }, "Tocar tudo"), s.mais && e("button.bt", { onclick: () => abreNoMusic(s.mais.ref, s.mais.params) }, "Mostrar tudo"));
  if (s.forma === "texto") return [cab, e("p.mTexto", {}, s.texto)].filter(Boolean);
  const marca = { "data-forma": s.forma, "data-continua": s.continua ? "1" : null };
  if (s.forma === "botoes") return [cab, e("div.mBotoes", marca, s.itens.map(b => e("button", { style: b.cor ? `border-left-color:${b.cor}` : "", onclick: () => abreNoMusic(b.ref, b.params) }, b.titulo)))].filter(Boolean);
  if (s.forma === "fila") return [cab, e("div.fila.mFileira", marca, s.itens.map(x => cartaoMusica(x, ctx)))].filter(Boolean);
  if (s.forma === "cartoes") return [cab, e("div.mGrade", marca, s.itens.map(x => cartaoMusica(x, ctx)))].filter(Boolean);
  if (s.forma === "colunas") return [cab, e("div.mColunas", marca, s.itens.map(x => linhaMusica(x, ctx)))].filter(Boolean);
  if (s.forma === "destaque") return [cab, e("div.mDestaque", {}, cartaoDestaque(s.itens[0], ctx), e("div", marca, s.itens.slice(1).map(x => linhaMusica(x, ctx))))].filter(Boolean);
  const ordens = s.ordens && s.ordens.some(o => o.ref) && e("div.filtros", {}, escolha("Ordem da playlist", s.ordens.map((o, i) => [String(i), o.nome]), String(s.ordens.findIndex(o => o.on)), v => { const o = s.ordens[v]; if (o.ref) { ctx.pagina.params = o.params; carrega(); } }));
  return [cab, ordens, e("div.mLinhas", marca, s.itens.map(x => linhaMusica(x, ctx)))].filter(Boolean);
}
const redonda = x => x.tipo === "artista" || x.tipo === "perfil";
const E18 = () => e("span.mE", { title: "Conteúdo explícito" }, "E");
const botaoMenu = (x, ctx) => e("button.ic.mMais", { "aria-label": "Mais opções", title: "Mais opções", "aria-haspopup": "menu", onclick: ev => { ev.stopPropagation(); abreMenu(ev.currentTarget, menuItem(x, ctx)); } }, ic("pontos"));
function cartaoMusica(x, ctx) {
  const capa = fundo(e("button.mCapaC" + (redonda(x) ? ".redonda" : "") + (x.larga ? ".larga" : ""), { "aria-label": x.titulo, onclick: () => abreItem(x, null) }), x.capa);
  return e("article.mCartao" + (x.larga ? ".larga" : ""), { "data-mid": x.id || null, title: [x.titulo, x.sub].filter(Boolean).join("\n") }, capa,
    !x.id && deLista(x) && !redonda(x) && e("button.ic.forte.mPlay", { "aria-label": `Tocar ${x.titulo}`, title: "Tocar", onclick: () => tocaLista(x) }, ic("play")), botaoMenu(x, ctx),
    e("b", {}, x.explicito && E18(), x.titulo), e("small", {}, x.sub));
}
function cartaoDestaque(x, ctx) {
  return e("div.mMelhor", { "data-mid": x.id || null }, fundo(e("button.mCapaC" + (redonda(x) ? ".redonda" : ""), { "aria-label": x.titulo, onclick: () => abreItem(x) }), x.capa), e("div.txt", {}, e("b", {}, x.titulo), e("small", {}, x.sub),
    e("div.acoes", {}, e("button.bt.forte", { onclick: () => x.id ? tocaFaixa(x) : x.ref && redonda(x) ? abreItem(x) : tocaLista(x) }, ic(redonda(x) ? "conta" : "play"), redonda(x) ? "Abrir" : "Tocar"), botaoMenu(x, ctx))));
}
const linhaDe = new WeakMap();
// a linha sai na hora: logo depois de remover, o YouTube ainda pode devolver a lista antiga
function tiraLinha(x, ctx) {
  const l = linhaDe.get(x), n = ctx.itens.indexOf(x);
  if (l) l.remove();
  if (n >= 0) ctx.itens.splice(n, 1);
}
function linhaMusica(x, ctx) {
  const c = ctx && ctx.cab, toca = () => abreItem(x.id ? completaFaixa(x, c) : x, x.id && ctx && ctx.lista ? { lista: ctx.lista } : null);
  const album = x.album && e("button.mLink", { onclick: ev => { ev.stopPropagation(); abreNoMusic(x.album.ref); } }, x.album.nome);
  // a legenda da busca já traz artista, álbum e tempo; nas outras listas eles têm lugar próprio
  const legenda = x.id && x.artistas.length ? [...creditos(x.artistas), x.extra && ` · ${x.extra}`] : [x.sub, x.id && x.extra && x.tipo !== "episodio" && `${x.sub ? " · " : ""}${x.extra}`];
  const linha = e("div.mLinha" + (x.fora ? ".fora" : ""), { "data-mid": x.id || null, title: x.titulo, onclick: ev => { if (!ev.target.closest("button")) toca(); } },
    x.n && e("span.mN", {}, x.n, x.tendencia && e("i", { title: x.tendencia === "sobe" ? "Subiu" : "Desceu" }, x.tendencia === "sobe" ? "▲" : "▼")),
    fundo(e("button.mCapaP" + (redonda(x) ? ".redonda" : "") + (x.capa ? "" : ".sem"), { "aria-label": `${x.id ? "Tocar" : "Abrir"} ${x.titulo}`, onclick: toca }, x.id && ic("play")), x.capa),
    e("div.txt", {}, e("button.mNome", { onclick: toca }, x.titulo), e("small", {}, x.explicito && E18(), legenda), x.visto > 0 && e("span.mVisto", { style: `--v:${Math.min(100, x.visto)}%` })),
    x.id && album && e("small.mAlbum", {}, album), x.dur && e("small.mDur", {}, x.dur), x.id && x.tipo !== "episodio" && botaoGostei(x), botaoMenu(x, ctx));
  linhaDe.set(x, linha); return linha;
}
function botaoGostei(x) {
  const b = e("button.ic.mCurte", { onclick: ev => { ev.stopPropagation(); gosta(x, x.gostei === "LIKE" ? "none" : "like").then(() => pinta()); } }, ic("gostei"));
  const pinta = () => { const on = x.gostei === "LIKE"; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); b.title = on ? "Remover Gostei" : "Gostei"; b.setAttribute("aria-label", b.title); }; pinta();
  return b;
}
async function gosta(x, acao) {
  if (!naConta()) return manda("entrar", "music");
  try { await pede("mus_gostei", x.id, acao, x.curte || ""); x.gostei = { like: "LIKE", dislike: "DISLIKE", none: "INDIFFERENT" }[acao]; avisa({ like: "Salva em “Músicas que gostei”.", dislike: "Você verá menos músicas como esta.", none: "Avaliação removida." }[acao]); }
  catch (er) { avisa(`Não foi possível avaliar: ${er.message}`, "erro", er.relatar); }
}

// ---- menus ----
const menuLista = x => [
  { icone: "aleatorio", nome: "Aleatório", faz: () => tocaLista(x, true) }, { icone: "radio", nome: "Criar mix", faz: () => criaMix(x) },
  { icone: "proxima", nome: "Tocar a seguir", faz: () => tenta(pede("mus_por", x, true)) }, { icone: "lista", nome: "Adicionar à fila", faz: () => tenta(pede("mus_por", x, false)) },
  { icone: "mais", nome: "Salvar na playlist", faz: () => comConta(() => dialogoSalvar({ lista: deLista(x), titulo: x.titulo })) }, { icone: "copiar", nome: "Copiar link", faz: () => manda("copiar", linkMusic(x)) }];
function menuItem(x, ctx) {
  const c = ctx && ctx.cab, op = [];
  if (!x.id) {
    if (redonda(x)) return [{ icone: "conta", nome: "Abrir", faz: () => abreItem(x) }, { icone: "copiar", nome: "Copiar link", faz: () => manda("copiar", linkMusic(x)) }];
    if (deLista(x)) op.push(...menuLista(x));
    if (x.salvo !== undefined && deLista(x)) op.splice(4, 0, { icone: x.salvo ? "certo" : "mais", nome: x.salvo ? "Remover da biblioteca" : "Salvar na biblioteca", faz: () => comConta(() => tenta(pede("mus_salvar_lista", deLista(x), !x.salvo).then(() => { x.salvo = !x.salvo; esqueceBiblioteca(); avisa(x.salvo ? "Salvo na biblioteca." : "Removido da biblioteca."); }))) });
    return op.length ? op : [{ icone: "copiar", nome: "Copiar link", faz: () => manda("copiar", linkMusic(x)) }];
  }
  const f = completaFaixa(x, c), minha = c && c.minha && x.svid;
  if (!x.uid) op.push({ icone: "proxima", nome: "Tocar a seguir", faz: () => tenta(pede("mus_por", f, true)) }, { icone: "lista", nome: "Adicionar à fila", faz: () => tenta(pede("mus_por", f, false)) });
  if (x.tipo !== "episodio") op.unshift({ icone: "radio", nome: "Criar mix", faz: () => criaMix(f) });
  op.push({ icone: "mais", nome: "Salvar na playlist", faz: () => comConta(() => dialogoSalvar({ video: x.id, titulo: x.titulo })) });
  if (x.fichas && x.fichas[x.salvo ? "tirar" : "salvar"]) op.push({ icone: x.salvo ? "certo" : "disco", nome: x.salvo ? "Remover da biblioteca" : "Salvar na biblioteca", faz: () => comConta(() => tenta(pede("mus_ficha", x.fichas[x.salvo ? "tirar" : "salvar"]).then(() => { x.salvo = !x.salvo; esqueceBiblioteca(); avisa(x.salvo ? "Salva na biblioteca." : "Removida da biblioteca."); }))) });
  if (x.album) op.push({ icone: "disco", nome: "Ir para o álbum", faz: () => abreNoMusic(x.album.ref) });
  if (f.artistas && f.artistas[0]) op.push({ icone: "conta", nome: "Ir para o artista", faz: () => abreNoMusic(f.artistas[0].ref) });
  if (x.tipo === "episodio" && x.ref) op.push({ icone: "disco", nome: "Sobre o episódio", faz: () => abreNoMusic(x.ref) });
  op.push({ icone: "copiar", nome: "Copiar link", faz: () => manda("copiar", linkMusic({ id: x.id })) });
  if (minha) {
    const n = ctx.itens.indexOf(x), move = antes => () => tenta(pede("mus_ordenar", ctx.pagina.ref, x.svid, antes).then(() => { if (A.pagina === ctx.pagina) carrega(); }));
    if (n > 0) op.push({ icone: "acima", nome: "Mover para cima", faz: move(ctx.itens[n - 1].svid) });
    if (n >= 0 && n < ctx.itens.length - 1) op.push({ icone: "abaixo", nome: "Mover para baixo", faz: move(ctx.itens[n + 2] ? ctx.itens[n + 2].svid : "") });
  }
  const tirar = c && c.tipo === "lista" && (x.tirar || (minha && { lista: ctx.pagina.ref, video: x.id, svid: x.svid }));
  if (tirar) op.push({ icone: "fechar", nome: "Remover da playlist", faz: () => comConta(() => tenta(pede(...(tirar.curte ? ["mus_gostei", x.id, "none", tirar.curte] : ["mus_remover", tirar.lista, tirar.video, tirar.svid])).then(() => {
    if (tirar.curte) x.gostei = "INDIFFERENT";
    avisa(`“${x.titulo}” saiu da playlist.`); tiraLinha(x, ctx);
  }))) });
  if (x.ficha_historico) op.push({ icone: "lixo", nome: "Remover do histórico", faz: () => tenta(pede("mus_ficha", x.ficha_historico).then(() => { avisa("Removida do histórico."); if (A.pagina === ctx.pagina) carrega(); })) });
  return op;
}

// ---- diálogos ----
let antesDoDialogo = null;
function abreDialogo(nos, aoEnviar) {
  antesDoDialogo = document.activeElement;
  $("dialogo").replaceChildren(...nos); $("veu").hidden = false; pinta();
  $("dialogo").onsubmit = ev => { ev.preventDefault(); aoEnviar && aoEnviar(); };
  const foco = $("dialogo").querySelector("input, button:not(.ic)"); if (foco) foco.focus();
}
function fechaDialogo() { $("veu").hidden = true; $("dialogo").replaceChildren(); if (antesDoDialogo && antesDoDialogo.isConnected) antesDoDialogo.focus({ focusVisible: false }); antesDoDialogo = null; pinta(); }
// o diálogo só fecha quando dá certo: em caso de erro, o que foi digitado continua ali
function envia(promessa, depois) {
  const bts = $("dialogo").querySelectorAll("button"); bts.forEach(b => b.disabled = true);
  promessa.then(r => { fechaDialogo(); depois && depois(r); }, x => { bts.forEach(b => b.disabled = false); avisa(x.message, "erro", x.relatar); });
}
const botoesDialogo = nome => e("div.acoes", {}, e("button.bt", { type: "button", onclick: fechaDialogo }, "Cancelar"), e("button.bt.forte", { type: "submit" }, nome));
const confirma = (texto, nome, faz) => abreDialogo([e("h2", {}, texto), botoesDialogo(nome)], () => envia(faz()));
function dialogoPlaylist(p, com) {                     // sem `p`, cria; `com` = {video} ou {lista} que já entra nela
  const nome = e("input.campo", { "aria-label": "Nome", placeholder: "Nome", maxlength: 150, value: p ? p.nome : "" }), desc = e("textarea.campo", { "aria-label": "Descrição", placeholder: "Descrição (opcional)", rows: 3, maxlength: 5000 });
  desc.value = p && p.descricao || "";
  const priv = escolha("Privacidade", PRIVACIDADE, p ? p.privacidade : "PRIVATE", () => {});
  abreDialogo([e("h2", {}, p ? "Editar playlist" : "Nova playlist"), nome, desc, priv, botoesDialogo(p ? "Salvar" : "Criar")], () => {
    if (!nome.value.trim()) return nome.focus();
    if (p) return envia(pede("mus_editar", p.lista, nome.value, desc.value, priv.value), () => { avisa("Playlist salva."); esqueceBiblioteca(); if (A.plataforma === "music" && A.pagina.ref === p.lista) carrega(); });
    envia(pede("mus_criar", nome.value, desc.value, priv.value, com && com.video || "", com && com.lista || ""), id => { avisa(`Playlist “${nome.value.trim()}” criada.`); esqueceBiblioteca(); if (com) return; abreNoMusic("VL" + id); });
  });
}
async function dialogoSalvar(com) {
  const lista = e("div.mEscolhe", {}, e("p.fraco", {}, "Carregando suas playlists…")), nova = e("button.bt", { type: "button", onclick: () => dialogoPlaylist(null, com) }, ic("mais"), "Nova playlist");
  abreDialogo([e("h2", {}, `Salvar “${com.titulo}”`), lista, e("div.acoes", {}, e("button.bt", { type: "button", onclick: fechaDialogo }, "Cancelar"), nova)]);
  let l; try { l = await pede("mus_playlists", com.video || ""); } catch (x) { return lista.replaceChildren(e("p.fraco", {}, `Não deu para carregar. ${x.message}`)); }
  if (!lista.isConnected) return;
  lista.replaceChildren(...(l.length ? l.map(p => e("button", { type: "button", onclick: () => envia(pede("mus_adicionar", p.lista, com.video || "", com.lista || ""), () => avisa(`Salvo em “${p.nome}”.`)) }, e("b", {}, p.nome), e("small", {}, p.tem ? "Já está nesta playlist" : p.sub))) : [e("p.fraco", {}, "Você ainda não tem playlists.")]));
}

// ---- barra do player ----
eventos.mus = d => {
  const antes = M.st && M.st.faixa && M.st.faixa.id; M.st = d;
  if (d.faixa ? d.faixa.id !== antes : antes) { M.letra = M.relacionados = null; $("tLetra").replaceChildren(); $("tRelacionados").replaceChildren(); M.uidVisto = 0; }
  if (!d.faixa) abreTocando(false);
  pinta();
};
eventos["mus-fila"] = l => { M.fila = l; if (M.aberto && M.aba === "fila") pintaFila(); };
eventos["mus-tempo"] = d => { M.dur = d.dur; if (!M.arrasta) M.pos = d.pos; pintaTempoMusica(); };
function pintaTempoMusica() { faixa($("mTempo"), Math.min(M.pos, M.dur || M.pos), M.dur); $("mRelogio").textContent = `${relogio(M.pos)} / ${relogio(M.dur)}`; pintaVerso(); }
function pintaMusica() {
  const s = M.st, f = s && s.faixa, noInicio = A.vista === "inicio";
  const visivel = !!f && (noInicio || (s.junto && !!A.sel && !A.st.cheia));      // tocando junto, a barra acompanha a live ou o vídeo
  $("musica").hidden = !visivel; document.body.classList.toggle("comMusica", visivel);
  $("tocando").hidden = !(visivel && noInicio && M.aberto);
  $("mMenu").hidden = $("mVideo").hidden = !noInicio;      // o menu ficaria atrás do vídeo, que é nativo
  if (!f) return;
  const k = JSON.stringify([f.capa, f.titulo, f.artistas, f.artista, f.album]);
  if ($("mFaixa").dataset.k !== k) {                    // refazer a cada estado faria a capa piscar
    $("mFaixa").dataset.k = k;
    for (const id of ["mCapa", "tCapa"]) { $(id).style.backgroundImage = ""; fundo($(id), f.capa); }
    $("mTitulo").textContent = $("mTitulo").title = $("tTitulo").textContent = f.titulo;
    $("mArtista").replaceChildren(...creditos(f.artistas, f.artista), ...(f.album ? [" · ", e("button.mLink", { onclick: () => abreNoMusic(f.album.ref) }, f.album.nome)] : []));
    $("tArtista").replaceChildren(...creditos(f.artistas, f.artista));
  }
  icone($("mTocar").firstElementChild, s.tocando ? "pausa" : "play"); $("mTocar").title = s.tocando ? "Pausar (espaço)" : "Tocar (espaço)"; $("mTocar").classList.toggle("abrindo", s.carregando);
  const g = f.gostei || ""; for (const [id, v] of [["mGostei", "LIKE"], ["mNaoGostei", "DISLIKE"]]) { $(id).classList.toggle("on", g === v); $(id).setAttribute("aria-pressed", g === v); $(id).hidden = f.tipo === "episodio"; }
  const mudo = s.mudo || !s.volume; icone($("mMudo").firstElementChild, mudo ? "mudo" : "som"); $("mMudo").title = mudo ? "Ativar o som" : "Sem som";
  if (!M.arrastaVol) faixa($("mVolume"), s.mudo ? 0 : s.volume, 100);
  icone($("mRepetir").firstElementChild, s.repetir === "uma" ? "repete1" : "repetir"); $("mRepetir").classList.toggle("on", s.repetir !== "nao");
  $("mRepetir").title = { nao: "Repetir: desligado", tudo: "Repetindo a fila", uma: "Repetindo esta música" }[s.repetir]; $("mRepetir").setAttribute("aria-label", $("mRepetir").title);
  $("mAleatorio").classList.toggle("on", s.aleatorio); $("mAleatorio").setAttribute("aria-pressed", s.aleatorio);
  icone($("mAbre").firstElementChild, M.aberto ? "abaixo" : "acima");
  marcaMusica(); if (M.aberto) pintaAbaTocando(); pintaTempoMusica();
}
function marcaMusica() {
  const f = M.st && M.st.faixa, id = f && f.id;
  document.querySelectorAll("[data-mid]").forEach(x => x.classList.toggle("tocando", !!id && (x.dataset.uid ? +x.dataset.uid === f.uid : x.dataset.mid === id)));
}
function menuDaMusica(ev) {
  const s = M.st, f = s.faixa;
  abreMenu(ev.currentTarget, [...menuItem(f, null), { icone: "depois", nome: s.timer ? `Temporizador: ${s.timer === "fim" ? "fim da faixa" : s.timer + " min"}` : "Temporizador", faz: () => abreAjustes() }, { icone: "ajustes", nome: "Velocidade e qualidade", faz: () => abreAjustes() },
    { icone: "som", nome: s.junto ? "Tocar um som por vez" : "Tocar junto com lives e vídeos", faz: () => manda("mus_junto", !s.junto) }]);
}
function abreAjustes() {
  const s = M.st, grupo = (nome, l, atual, faz) => [e("h2", {}, nome), e("div.opcoes", {}, l.map(([v, n]) => e("button.bt" + (v === atual ? ".forte" : ""), { type: "button", onclick: () => { faz(v); fechaDialogo(); } }, n)))];
  abreDialogo([...grupo("Temporizador", [[0, "Desligado"], [15, "15 min"], [30, "30 min"], [45, "45 min"], [60, "1 h"], ["fim", "Fim da faixa"]], s.timer === "fim" ? "fim" : s.timer ? -1 : 0, v => manda("mus_timer", v)),
    ...grupo("Velocidade", [.5, .75, 1, 1.25, 1.5, 2].map(v => [v, String(v).replace(".", ",") + "×"]), s.velocidade, v => manda("mus_velocidade", v)),
    ...grupo("Qualidade do som", [["alta", "Alta"], ["baixa", "Baixa (gasta menos dados)"]], s.qualidade, v => manda("mus_qualidade", v)),
    ...grupo("Com uma live ou vídeo aberto", [[false, "Um som por vez"], [true, "Tocar junto"]], s.junto, v => manda("mus_junto", v)),
    e("div.acoes", {}, e("button.bt", { type: "button", onclick: fechaDialogo }, "Fechar"))]);
}

// ---- tocando agora: fila, letra e relacionados ----
function abreTocando(sim) {
  sim = !!sim && !!(M.st && M.st.faixa);
  if (sim && A.vista === "player") mostra("inicio");
  if (sim === M.aberto) return;
  M.aberto = sim; M.uidVisto = 0; if (sim) pintaFila(); pinta();
}
function pintaAbaTocando() {
  document.querySelectorAll("#tLado .abas button").forEach(b => { const on = b.dataset.taba === M.aba; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); });
  $("tFila").hidden = M.aba !== "fila"; $("tLetra").hidden = M.aba !== "letra"; $("tRelacionados").hidden = M.aba !== "relacionados";
  if (M.aba === "letra") carregaLetra(); else if (M.aba === "relacionados") carregaRelacionados();
  else {
    const uid = M.st.faixa.uid, b = $("tFila").querySelector(".mContinuar"); if (b) b.setAttribute("aria-checked", String(M.st.continuar));
    if (M.uidVisto !== uid) { M.uidVisto = uid; const l = $("tFila").querySelector(`[data-uid="${uid}"]`); if (l) l.scrollIntoView({ block: "center" }); }
  }
}
let arrastada = 0;
function pintaFila() {
  const y = $("tFila").scrollTop;
  const linha = (f, i) => {
    const l = linhaMusica(f, null); l.dataset.uid = f.uid; l.draggable = true;
    const toca = ev => { if (ev.type !== "click" || !ev.target.closest(".mLink, .mMais, .mCurte, .mTira")) { ev.stopPropagation(); manda("mus_ir", f.uid); } };
    l.addEventListener("click", toca, true);
    const m = l.querySelector(".mMais"); m.onclick = ev => { ev.stopPropagation(); abreMenu(m, [...menuItem(f, null), { icone: "acima", nome: "Mover para cima", fora: i === 0, faz: () => manda("mus_mover", f.uid, i - 1) }, { icone: "abaixo", nome: "Mover para baixo", fora: i === M.fila.length - 1, faz: () => manda("mus_mover", f.uid, i + 1) }]); };
    l.append(e("button.ic.mTira", { "aria-label": "Tirar da fila", title: "Tirar da fila", onclick: ev => { ev.stopPropagation(); manda("mus_tirar", f.uid); } }, ic("fechar")));
    l.ondragstart = ev => { arrastada = f.uid; ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", f.titulo); };
    l.ondragover = ev => { if (arrastada && arrastada !== f.uid) { ev.preventDefault(); l.classList.add("alvo"); } };
    l.ondragleave = () => l.classList.remove("alvo"); l.ondragend = () => arrastada = 0;
    l.ondrop = ev => { ev.preventDefault(); l.classList.remove("alvo"); if (arrastada) manda("mus_mover", arrastada, i); arrastada = 0; };
    return l;
  };
  $("tFila").replaceChildren(e("button.chave.mContinuar", { role: "switch", "aria-checked": String(!!(M.st && M.st.continuar)), title: "No fim da fila, continua com músicas parecidas", onclick: () => manda("mus_continuar") }, e("span", {}, "Tocar músicas parecidas no fim da fila"), e("i")),
    e("div.acoes", {}, e("span.fraco", {}, `${M.fila.length} ${M.fila.length === 1 ? "música" : "músicas"}`), e("button.bt", { onclick: () => comConta(() => dialogoFila()) }, ic("mais"), "Salvar a fila")), ...M.fila.map(linha));
  $("tFila").scrollTop = y; marcaMusica();
}
function dialogoFila() {
  const nome = e("input.campo", { "aria-label": "Nome", placeholder: "Nome da playlist", maxlength: 150 });
  abreDialogo([e("h2", {}, "Salvar a fila como playlist"), nome, botoesDialogo("Criar")], () => { if (!nome.value.trim()) return nome.focus(); envia(pede("mus_salvar_fila", nome.value), () => { avisa(`Playlist “${nome.value.trim()}” criada.`); esqueceBiblioteca(); }); });
}
async function carregaLetra() {
  const id = M.st.faixa.id;
  if (M.letra && M.letra.id === id) return;
  const l = M.letra = { id }; $("tLetra").replaceChildren(e("div.vazio", {}, "Carregando…"));
  let d; try { d = await pede("mus_letra", id); } catch (x) { if (M.letra === l) { $("tLetra").replaceChildren(e("div.vazio", {}, `Não deu para carregar a letra. ${x.message}`, e("br"), e("button.bt.forte", { onclick: () => { M.letra = null; carregaLetra(); } }, "Tentar de novo"))); } return; }
  if (M.letra !== l) return;
  if (!d) return $("tLetra").replaceChildren(e("div.vazio", {}, "A letra desta música não está disponível."));
  l.linhas = d.linhas.map(([i, f, t]) => ({ i, f, el: e("button.verso", { onclick: () => { M.pos = i; manda("mus_posicao", i); } }, t || "♪") })); l.agora = -1;
  $("tLetra").replaceChildren(...(l.linhas.length ? l.linhas.map(x => x.el) : [e("p.mTexto", {}, d.texto)]), e("p.fraco", {}, d.fonte)); $("tLetra").scrollTop = 0; pintaVerso();
}
function pintaVerso() {
  const l = M.letra; if (!l || !l.linhas || !l.linhas.length || !M.aberto || M.aba !== "letra") return;
  let n = -1; for (let i = 0; i < l.linhas.length && l.linhas[i].i <= M.pos + .15; i++) n = i;
  if (n === l.agora) return;
  if (l.linhas[l.agora]) l.linhas[l.agora].el.classList.remove("on");
  l.agora = n; if (n < 0) return;
  l.linhas[n].el.classList.add("on"); const cx = $("tLetra"), el = l.linhas[n].el;
  if (!cx.matches(":hover") || Math.abs(el.offsetTop - cx.scrollTop - cx.clientHeight / 2) < cx.clientHeight) cx.scrollTo({ top: el.offsetTop - cx.clientHeight / 2 + el.offsetHeight / 2, behavior: "smooth" });
}
async function carregaRelacionados() {
  const id = M.st.faixa.id;
  if (M.relacionados && M.relacionados.id === id) return;
  const r = M.relacionados = { id }; $("tRelacionados").replaceChildren(e("div.vazio", {}, "Carregando…"));
  let l; try { l = await pede("mus_relacionados", id); } catch (x) { if (M.relacionados === r) { $("tRelacionados").replaceChildren(e("div.vazio", {}, `Não deu para carregar. ${x.message}`, e("br"), e("button.bt.forte", { onclick: () => { M.relacionados = null; carregaRelacionados(); } }, "Tentar de novo"))); } return; }
  if (M.relacionados !== r) return;
  $("tRelacionados").replaceChildren(...(l.length ? l.flatMap(s => secaoMusica(s, null)) : [e("div.vazio", {}, "Nada relacionado a esta música.")])); marcaMusica();
}

// ---- sugestões da busca ----
let relogioSugestao, vezSugestao = 0, noItem = -1;
function fechaSugestoes() { clearTimeout(relogioSugestao); vezSugestao++; noItem = -1; $("sugestoes").hidden = true; }
function pedeSugestoes() {
  clearTimeout(relogioSugestao); const t = $("busca").value.trim();
  if (A.plataforma !== "music" || !t || /^https?:/i.test(t)) return fechaSugestoes();
  const vez = ++vezSugestao;
  relogioSugestao = setTimeout(async () => {
    let d; try { d = await pede("mus_sugere", t); } catch { return; }
    if (vez !== vezSugestao || document.activeElement !== $("busca") || !(d.termos.length || d.itens.length)) return;
    const some = faz => ({ type: "button", role: "option", onmousedown: ev => ev.preventDefault(), onclick: () => { fechaSugestoes(); $("busca").blur(); faz(); } });
    noItem = -1; $("sugestoes").hidden = false;
    $("sugestoes").replaceChildren(...d.termos.map(x => e("button", some(() => { $("busca").value = x; $("formBusca").requestSubmit(); }), ic("buscar"), e("span", {}, x))),
      ...d.itens.map(x => e("button", some(() => abreItem(x)), fundo(e("span.mCapaP" + (redonda(x) ? ".redonda" : "")), x.capa), e("span", {}, x.titulo, e("small", {}, x.sub)))));
  }, 220);
}
function teclaNaBusca(ev) {
  const l = [...$("sugestoes").querySelectorAll("button")], d = { ArrowDown: 1, ArrowUp: -1 }[ev.key];
  if ($("sugestoes").hidden || !l.length) return;
  if (ev.key === "Escape") { ev.stopPropagation(); return fechaSugestoes(); }
  if (ev.key === "Enter" && l[noItem]) { ev.preventDefault(); return l[noItem].click(); }
  if (!d) return;
  ev.preventDefault(); noItem = (noItem + d + l.length + (noItem < 0 && d < 0 ? 1 : 0)) % l.length; l.forEach((b, i) => { b.classList.toggle("on", i === noItem); b.setAttribute("aria-selected", i === noItem); });
}

// ---- teclado e ligações ----
const daMusica = m => () => { if (M.st && M.st.faixa) manda(m); };
const TECLAS_MUSICA = { mTocar: daMusica("mus_alterna"), mProxima: daMusica("mus_proxima"), mAnterior: daMusica("mus_anterior") };
function teclaDaMusica(t) {                         // fora do player de vídeo, o teclado é da música
  const c = { espaco: ["mus_alterna"], esquerda: ["mus_pular", -10], direita: ["mus_pular", 10] }[t] || (t === "m" && !A.sel && ["mus_mudo"]);
  if (c) manda(...c); return !!c;
}
function ligaMusica() {
  const clique = { mTocar: () => manda("mus_alterna"), mProxima: () => manda("mus_proxima"), mAnterior: () => manda("mus_anterior"), mMudo: () => manda("mus_mudo"), mRepetir: () => manda("mus_repetir"), mAleatorio: () => manda("mus_aleatorio"),
    mFecha: () => manda("mus_fechar"), mAbre: () => abreTocando(!M.aberto), mCapa: () => abreTocando(!M.aberto), mTitulo: () => abreTocando(!M.aberto), mMenu: menuDaMusica, mVideo: () => tenta(pede("mus_video").then(t => { if (t !== null) mostra("player"); })),
    mGostei: () => gosta(M.st.faixa, M.st.faixa.gostei === "LIKE" ? "none" : "like").then(pinta), mNaoGostei: () => gosta(M.st.faixa, M.st.faixa.gostei === "DISLIKE" ? "none" : "dislike").then(pinta) };
  for (const [id, fn] of Object.entries(clique)) $(id).onclick = fn;
  document.querySelectorAll("#tLado .abas button").forEach(b => b.onclick = () => { M.aba = b.dataset.taba; M.uidVisto = 0; if (M.aba === "fila") pintaFila(); pinta(); });
  const t = $("mTempo"), solta = () => { M.arrastaVol = false; if (M.arrasta) { M.arrasta = false; M.pos = +t.value; manda("mus_posicao", M.pos); } };
  t.oninput = () => { M.arrasta = true; M.pos = +t.value; pintaTempoMusica(); }; t.onchange = () => { solta(); t.blur(); };
  addEventListener("pointerup", solta); addEventListener("pointercancel", solta); addEventListener("blur", solta);
  const v = $("mVolume"); v.oninput = () => { M.arrastaVol = true; faixa(v, +v.value, 100); manda("mus_volume", +v.value); }; v.onchange = () => { M.arrastaVol = false; v.blur(); };
  $("busca").addEventListener("input", pedeSugestoes); $("busca").addEventListener("keydown", teclaNaBusca); $("busca").addEventListener("blur", fechaSugestoes);
  $("veu").onpointerdown = ev => { if (ev.target === $("veu")) fechaDialogo(); };
  // o Tab não sai do diálogo
  $("dialogo").onkeydown = ev => { if (ev.key === "Escape") { ev.stopPropagation(); return fechaDialogo(); } if (ev.key !== "Tab") return; const l = [...$("dialogo").querySelectorAll("input, textarea, select, button:enabled")], a = l[0], z = l.at(-1); if (ev.shiftKey ? document.activeElement === a : document.activeElement === z) { ev.preventDefault(); (ev.shiftKey ? z : a).focus(); } };
}
