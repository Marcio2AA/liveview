"use strict";
// Tour de boas-vindas: um diálogo curto por função, com a parte da tela em destaque.
// `alvo` devolve o elemento destacado; sem ele (ou se estiver escondido), o diálogo fica no centro.
const miolo = el => { const r = document.createRange(); r.selectNodeContents(el); return r; };      // só os botões, sem a margem do topo
const PASSOS_TOUR = [
  { icone: "play", titulo: "Bem-vindo ao LiveView", texto: "Lives, vídeos e chats da Kick, Twitch e YouTube em um só lugar. Conheça o básico em menos de um minuto." },
  { icone: "grade", titulo: "Plataformas", texto: "Troque aqui entre Kick, Twitch e YouTube.", alvo: () => $("plataformas") },
  { icone: "lista", titulo: "Seções", texto: "Veja o que está em alta, as categorias e os canais que você segue. No YouTube, também o histórico e o Assistir mais tarde.", alvo: () => miolo($("secoes")) },
  { icone: "buscar", titulo: "Busca", texto: "Procure um canal ou vídeo, ou cole um link.", alvo: () => $("formBusca") },
  { icone: "conta", titulo: "Contas", texto: "Entre para seguir canais e conversar no chat. O login é feito no seu navegador.", alvo: () => $("conta") },
  { icone: "mais", titulo: "Assistir", texto: "Clique em um cartão para assistir. Com “Nova tela”, você vê até 4 ao mesmo tempo.", alvo: () => $("corpo").querySelector(".cartao"), rola: true },
  { icone: "ajustes", titulo: "Player", texto: "A barra embaixo do vídeo tem som, tela cheia e PiP, o vídeo em janela flutuante. Ao abrir um vídeo do YouTube, o tour continua nas abas Vídeo e Ajustes, ao lado." },
  { icone: "chat", titulo: "Chat", texto: "Fica ao lado do vídeo, com emotes e enquetes. Com várias telas, cada uma tem o seu." },
  { icone: "radio", titulo: "YouTube Music", texto: "Fica na aba YouTube. A música continua tocando enquanto você navega." },
  { icone: "stats", titulo: "Atalhos", teclas: [["Espaço", "Pausar"], ["M", "Som"], ["F", "Tela cheia"], ["C", "Chat"], ["P", "PiP"], ["1 a 4", "Trocar de tela"]] },
  { icone: "certo", titulo: "Tudo pronto", texto: "Para rever o tour, abra o menu de contas e escolha “Ver o tour”.", alvo: () => $("conta") },
];
// Painel ao lado de um vídeo do YouTube. O vídeo é nativo e cobre a página: aqui o diálogo nunca sai do painel.
const noPainel = sel => $("painel").querySelector(sel);
const ajuste = (nome, fim) => {                     // do título do grupo até o próximo título (ou até `fim`)
  const l = [...$("abaAjustes").children], i = l.findIndex(x => x.matches("h2") && x.textContent.startsWith(nome));
  if (i < 0) return null;
  let f = l.findIndex((x, n) => n > i && x.matches("h2") && (!fim || x.textContent.startsWith(fim))); if (f < 0) f = l.length;
  const r = document.createRange(); r.setStartBefore(l[i]); r.setEndAfter(l[f - 1]); return r;
};
const PASSOS_VIDEO = [
  { icone: "lista", titulo: "Ao lado do vídeo", texto: "No YouTube, o painel tem três abas: Chat, Vídeo e Ajustes.", alvo: () => noPainel(".abas") },
  { icone: "play", titulo: "Aba Vídeo", texto: "Título, visualizações e o canal, com o botão de inscrição.", aba: "video", alvo: () => noPainel("#abaVideo .canalV") },
  { icone: "gostei", titulo: "Gostei e Depois", texto: "Marque Gostei ou Não gostei e salve o vídeo em Assistir mais tarde.", aba: "video", alvo: () => noPainel("#abaVideo .opcoes") },
  { icone: "depois", titulo: "Próximos vídeos", texto: "Mais abaixo ficam a descrição e as sugestões. O botão + abre a sugestão em outra tela.", aba: "video", alvo: () => noPainel("#abaVideo .prox"), rola: true },
  { icone: "ajustes", titulo: "Aba Ajustes", texto: "Troque a qualidade, a velocidade e, quando houver, o idioma do áudio.", aba: "ajustes", alvo: () => ajuste("Qualidade", "Esta tela") || ajuste("Velocidade"), rola: true },
  { icone: "grade", titulo: "Esta tela", texto: "Recarregue o vídeo, abra o canal ou copie o link.", aba: "ajustes", alvo: () => ajuste("Esta tela"), rola: true },
  { icone: "certo", titulo: "Aparência e anúncios", texto: "Esconda as barras e escolha se o LiveView marca o anúncio dentro do vídeo, com o botão de pular.", aba: "ajustes", alvo: () => ajuste("Aparência", "fim"), rola: true },
];
const T = { i: 0, sempre: false, relogio: 0, antes: null, passos: PASSOS_TOUR, video: false, volta: null };
const tourAberto = () => !$("tour").hidden;
const videoNoPlayer = () => A.vista === "player" && !A.st.cheia && !A.st.pip && !!A.sel && A.sel.plataforma === "youtube" && !!A.sel.id;

// uma vez por abertura do app, no primeiro vídeo do YouTube que terminar de carregar
function talvezTourVideo() {
  if (T.video && T.sempre && videoNoPlayer() && A.sel.pronta && A.video.id === A.sel.id && A.video.dados && !tourAberto() && $("veu").hidden && !donoMenu) abreTour(PASSOS_VIDEO);
}
function abreTour(passos = PASSOS_TOUR) {
  if (tourAberto()) return;
  if (!$("veu").hidden) fechaDialogo();
  T.passos = passos;
  if (passos === PASSOS_VIDEO) { T.video = false; T.volta = { aba: A.aba, painel: A.painel }; A.painel = true; }
  else { abreTocando(false); mostra("inicio"); }   // o vídeo é nativo e ficaria por cima do tour
  T.antes = document.activeElement; T.i = 0; $("tour").hidden = false; pinta();
  T.relogio = setInterval(posicionaTour, 250);     // os cartões chegam da rede e mudam de lugar
  passoTour(0);
}
function fechaTour() {
  clearInterval(T.relogio); $("tour").hidden = true; $("tourCaixa").replaceChildren();
  if (T.volta) { A.aba = T.volta.aba; A.painel = T.volta.painel; T.volta = null; } else $("inicio").scrollTop = 0;
  if (T.antes && T.antes.isConnected) T.antes.focus({ focusVisible: false });
  T.antes = null; pinta();
}
function passoTour(i) {
  if (i >= T.passos.length) return fechaTour();
  T.i = Math.max(0, i);
  const p = T.passos[T.i], fim = T.i === T.passos.length - 1;
  if (p.aba && A.aba !== p.aba) { A.aba = p.aba; pinta(); }
  const chave = e("button.chave", { type: "button", role: "switch", "aria-checked": String(T.sempre), onclick: () => { T.sempre = !T.sempre; chave.setAttribute("aria-checked", T.sempre); manda("tour", T.sempre); } }, e("span", {}, "Mostrar sempre que o LiveView abrir"), e("i"));
  const segue = e("button.bt.forte", { type: "button", onclick: () => passoTour(T.i + 1) }, fim ? (T.volta ? "Entendi" : "Começar") : "Próximo");
  $("tourCaixa").replaceChildren(
    e("div.tourCab", {}, ic(p.icone), e("h2", { id: "tourTitulo" }, p.titulo), e("small", {}, `${T.i + 1} de ${T.passos.length}`)),
    p.teclas ? e("div.tourTeclas", { id: "tourTexto" }, p.teclas.map(([t, n]) => e("span", {}, e("kbd", {}, t), n))) : e("p", { id: "tourTexto" }, p.texto),
    chave,
    e("div.acoes", {}, !fim && e("button.bt.tourPula", { type: "button", onclick: fechaTour }, "Pular"), T.i > 0 && e("button.bt", { type: "button", onclick: () => passoTour(T.i - 1) }, "Voltar"), segue));
  const alvo = p.rola && p.alvo();
  if (alvo) (alvo instanceof Range ? alvo.startContainer.childNodes[alvo.startOffset] : alvo).scrollIntoView({ block: T.volta ? "start" : "center" }); else if (!T.volta) $("inicio").scrollTop = 0;
  posicionaTour(); segue.focus({ focusVisible: false });
}
function posicionaTour() {
  if (T.volta && !videoNoPlayer()) return fechaTour();                     // fechou o vídeo, tela cheia, PiP…
  const pn = T.volta && $("painel").getBoundingClientRect(), cx = $("tourCaixa");
  cx.style.width = pn ? pn.width - 16 + "px" : "";
  const p = T.passos[T.i], alvo = p.alvo && p.alvo(), a = alvo && alvo.getBoundingClientRect(), f = $("tourFoco"), c = cx.getBoundingClientRect();
  const tem = !!(a && a.width && a.bottom > 0 && a.top < innerHeight);
  f.classList.toggle("sem", !tem); if (!tem) f.style.cssText = "";
  let x = (innerWidth - c.width) / 2, y = (innerHeight - c.height) / 2;
  if (tem) {
    f.style.left = a.x - 6 + "px"; f.style.top = a.y - 6 + "px"; f.style.width = a.width + 12 + "px"; f.style.height = a.height + 12 + "px";
    x = a.x + Math.min(a.width, 400) / 2 - c.width / 2;
    if (a.bottom + 20 + c.height < innerHeight - 12) y = a.bottom + 20;
    else if (a.top - 20 - c.height > 12) y = a.top - 20 - c.height;
    else { y = a.top + a.height / 2 - c.height / 2; x = a.right + 20 + c.width < innerWidth - 12 ? a.right + 20 : a.left - 20 - c.width; }
  }
  if (pn) { x = pn.x + 8; y = Math.min(tem && a.top - 20 - c.height < pn.top ? a.bottom + 20 : y, pn.bottom - c.height - 8); }
  cx.style.left = Math.max(pn ? 0 : 12, Math.min(x, innerWidth - c.width - 12)) + "px"; cx.style.top = Math.max(12, Math.min(y, innerHeight - c.height - 12)) + "px";
}
function ligaTour() {
  $("tour").onpointerdown = ev => { if (!$("tourCaixa").contains(ev.target)) ev.preventDefault(); };      // clicar fora não tira o foco do diálogo
  $("tour").onkeydown = ev => {
    ev.stopPropagation();                          // os atalhos do player não valem aqui
    if (ev.key === "Escape") return fechaTour();
    if (ev.key === "ArrowRight") return T.i < T.passos.length - 1 && passoTour(T.i + 1);
    if (ev.key === "ArrowLeft") return T.i > 0 && passoTour(T.i - 1);
    if (ev.key !== "Tab") return;
    const l = [...$("tourCaixa").querySelectorAll("button")], a = l[0], z = l.at(-1);
    if (ev.shiftKey ? document.activeElement === a : document.activeElement === z) { ev.preventDefault(); (ev.shiftKey ? z : a).focus(); }
  };
  addEventListener("resize", () => tourAberto() && posicionaTour());
}
