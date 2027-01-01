# LiveView: detalhes técnicos

Texto completo que ficava na página inicial do projeto: funcionamento interno, histórico de mudanças,
verificações e empacotamento. O resumo está no [README](../README.md).

Aplicativo desktop para **Linux, Windows 11 e macOS ARM64** (Python + PySide6) para assistir e
participar de lives, vídeos e chats da **Kick**, **Twitch** e **YouTube** em um só lugar — com **um player central único**
(multiview de até 4 telas, misturando plataformas), chat da tela selecionada, login pela interface
usando o seu navegador de verdade (sem depender de navegador embutido), escolha de conta/canal do
YouTube e **bloqueio interno de anúncios da Twitch**. Identidade visual em cinza-escuro com
**laranja do app** (`#ff7a1a`) na logo e no contorno da live selecionada, mantendo a cor de cada
plataforma nas abas (Twitch roxo, Kick verde, YouTube vermelho).

## Interface (estilo TeleSpec)

```
┌──────────────────────┬──────────────────────────────────────────────┬───────────────────┐
│  ▶ LiveView  «  (avatar) │  [←] (avatar) Canal  AO VIVO · espectadores │  chat da tela     │
│  [Twitch][K][YouTube]│      título da live / vídeo                  │  selecionada      │
│  Buscar na …         │  ┌────────────────────────────────────────┐  │  (abas quando há  │
│  ♥ Seguindo / Início │  │  player central (1..4 telas, 16:9)      │  │   várias telas)   │
│  ↗ Em alta           │  │  Kick + Twitch + YouTube juntos         │  │                   │
│  CANAIS SEGUIDOS  ⟳  │  └────────────────────────────────────────┘  │  mensagens…       │
│   • canal ao vivo ● 208│  ▶ ❚❚ 🔊 ── AO VIVO  canal  ⚙ qualidade    │                   │
│     offline…         │  1x  áudio  ✕(fechar)  💬(chat)  ⛶          │  [mensagem…]      │
│  [Tocando agora ×]   │                                              │                   │
└──────────────────────┴──────────────────────────────────────────────┴───────────────────┘
```

- **Barra lateral (260 px)**: logo laranja com o "Live" em laranja + "View" claro e o play
  centralizado + botão de ocultar + **avatar** (abre o menu de contas:
  conectar/trocar de conta/sair em cada plataforma); **seletor de plataforma único e segmentado**
  (`Twitch | Kick | YouTube` — a escolhida mostra o nome e as outras só o selo); aviso “Sem conta …
  conectada” com botão **Conectar**; campo de **busca** da plataforma; itens de navegação
  (Kick/Twitch: **Em alta**, **Seguindo**; YouTube: **Início**, **Inscrições**, **Assistir mais
  tarde**); lista **CANAIS SEGUIDOS / INSCRIÇÕES DO YOUTUBE** (ao vivo primeiro, com ponto vermelho
  e espectadores; ao passar o mouse numa live aparecem **Canal ›** e **+** para abrir no multiview;
  clicar numa live toca no player; clicar num canal offline abre a página do canal); e o bloco
  **Tocando agora** quando o player está minimizado (clique volta ao player, ✕ fecha todas as telas).
- **Centro**: mostra as **páginas de navegação** da plataforma escolhida (Em alta/Início com
  cartões, Seguindo/Inscrições, Assistir mais tarde, Buscar, Canal, Vídeo) **ou** a página do
  **player central**. Ao tocar qualquer live/vídeo o centro vai para o player; o botão `←` (ou o
  “Tocando agora”) alterna entre o player e a navegação sem parar os vídeos.
- **Player central (único para as três plataformas)**: as telas ocupadas (até 4, de qualquer
  plataforma) são organizadas automaticamente em retângulos 16:9 que maximizam o vídeo (1 = área
  toda; 2 = lado a lado ou empilhadas; 3–4 = grade 2x2). Com 3–4 telas há o botão de alternar
  **grade / destaque** (a tela selecionada grande à esquerda e as demais numa coluna à direita).
  A tela selecionada ganha **borda laranja (cor do app)** e é a única com som; **um clique** em
  qualquer vídeo seleciona a tela na hora (os cliques atravessam a janela do mpv), clique duplo
  alterna tela cheia. O layout é recalculado junto com a janela (inclusive ao maximizar/redimensionar)
  e as janelas do mpv são sincronizadas com cada retângulo. Com uma só tela aparece a barra superior
  com voltar, avatar, nome do canal (clique abre a página do canal), selo AO VIVO, espectadores,
  categoria e título. A barra inferior controla a tela selecionada: **play/pause, mudo, volume,
  AO VIVO ou tempo + barra de seek (VOD/vídeo), qualidade** (lista todas, inclusive **1440p e
  2160p/4K** quando existem), **velocidade (0,25×–2×)**, **faixa de áudio** (dublagens/IA do
  YouTube), **fechar tela (✕)**, **mostrar/ocultar chat** e **tela cheia**. O mpv é iniciado sem
  menu de contexto no botão direito e sem atalhos/OSC próprios: tudo é controlado pela UI do app.
- **Estatísticas nerds (pop-up)**: o botão de gráfico no rodapé (ou **N**) abre uma janela
  flutuante com dados da **transmissão** e do **player**: espectadores agora, seguidores/inscritos,
  curtidas, categoria, início da live + tempo no ar, idioma, tags, IDs, qualidade/faixa de áudio
  selecionadas e origem do stream; e do mpv: resolução decodificada, tamanho na tela, FPS
  (estimado/contêiner/tela), codec e bitrate de vídeo/áudio, pixel/HDR, aceleração por hardware,
  frames perdidos, canais/taxa de amostragem, saída de vídeo/áudio, formato, buffer, estado do
  buffer, velocidade de download, tempo, velocidade e volume. As APIs usadas são: **Kick** —
  `GET /api/v2/channels/{slug}` (`livestream`: `viewer_count`, `start_time`, `language`, `tags`,
  `categories`, `is_mature`, além de `followers_count`); **Twitch** — GQL
  `user(login){ followers roles stream{ viewersCount createdAt game } }` + token/usher (e o proxy
  local anti-anúncio quando ativo); **YouTube** — InnerTube `player`
  (`videoDetails` + `microformat.playerMicroformatRenderer.liveBroadcastDetails.isLiveNow/startTimestamp`
  + `streamingData`) e `next` (assistindo agora, inscritos, curtidas), combinados com o yt-dlp.
- **Chat à direita (splitter redimensionável, 300–480 px, padrão 348 px)**: mostra o chat da tela
  selecionada, delimitado do vídeo por uma divisória de 5 px (realça em laranja ao arrastar); quando há várias telas, abas no
  topo permitem escolher o chat de qualquer uma delas. Em **vídeos do YouTube** o mesmo painel vira
  **Comentários**: lista os comentários (autor, texto, “há X anos”, gostei e respostas), e o
  compositor publica o seu comentário na conta conectada (`comment/create_comment` com o
  `createCommentParams` do vídeo). Quando a live/vídeo termina ou a tela é fechada, o chat ou os
  comentários fecham junto; ao substituir uma live por um vídeo na mesma tela, o chat antigo é
  descartado e os comentários abrem no lugar. Barra lateral, topo, barra de controles e chat usam a
  mesma superfície (`#18181b`), com o chat sem fundo preto misturado.

### Atalhos do player

- **1–4**: seleciona a 1ª…4ª tela aberta (Shift+1–4 também funciona)
- **Espaço**: play/pause · **M**: mudo · **←/→**: −10 s/+10 s (VOD/vídeo) · **↑/↓**: volume
- **C**: mostrar/ocultar chat · **N**: estatísticas nerds da tela selecionada
- **F**: tela cheia (modo cinema) · **Esc**: sair da tela cheia
- **P**: picture-in-picture (vídeo numa janela flutuante sempre no topo; arraste para mover, bordas para
  redimensionar, clique duplo ou **Esc** para voltar)
- **Ctrl+B** (ou o botão no rodapé): mostrar/ocultar a barra lateral de canais

## Funcionalidades

| Pedido | Como o LiveView atende |
| --- | --- |
| 1. Login pela UI, como na Kick | Menu do avatar (ou botão **Conectar** na barra lateral). O app abre o site no seu navegador padrão (Firefox, Zen, LibreWolf, Chrome, Chromium, Brave, Edge, GNOME Web…) e lê os cookies de sessão direto do banco de cookies do perfil, validando antes de aceitar. **Kick:** `session_token`; **Twitch:** `auth-token`; **YouTube:** cookies da conta Google/YouTube. |
| YouTube: contas Google e **canais** de cada uma | O login do YouTube lista **todas as contas Google logadas** nos perfis do navegador e **todos os canais de cada conta** — o canal pessoal e os **canais de marca** (`account/accounts_list`, normal e “Mudar de canal”, confirmados em `account/account_menu` com `X-Goog-AuthUser` + `X-Goog-PageId`). Se houver mais de uma opção, aparece uma lista (nome do canal, @handle, inscritos, e-mail, “canal de marca”) para você **escolher qual canal usar**. Dá para trocar depois em avatar → YouTube → **Trocar conta / canal…**. Inscrições, curtidas e “Assistir mais tarde” são os do canal escolhido. |
| 2. Canais seguidos, VODs e página do streamer | **Kick/Twitch:** lista Seguindo na barra lateral (ao vivo primeiro), página **Seguindo**, página do canal (Ao Vivo / VODs / Sobre), Seguir/Seguindo. **YouTube:** Inscrições na barra lateral e na página, canal (Vídeos / Ao Vivo / Sobre), página do vídeo. |
| 3. Assistir a todas as lives/vídeos | Player central único com até **4 telas** misturando Kick, Twitch e YouTube; som só da tela selecionada; qualidades acima de 1080p listadas nas 3 plataformas; velocidade; áudio; tela cheia. **Twitch:** bloqueio interno de anúncios por proxy HLS local (lógica do TwitchAdSolutions/vaft): detecta o marcador `stitched`, troca para uma sessão reserva sem anúncio (`autoplay`/`embed`/`popout`) e corta segmentos de anúncio, mantendo a qualidade e sem recarregar o mpv; se o proxy falhar, toca direto. **YouTube:** o yt-dlp recebe todos os cookies (inclusive `__Secure-*`) e tenta clients alternativos (`tv`, `web_safari`, `mweb`) e releitura do perfil do navegador se o YouTube pedir verificação anti-bot. |
| Chat de todas as lives, selecionável; se a live fechar o chat fecha | Abas de chat por tela; clique na aba ou na tela troca o chat; fim da live (EOF do HLS, evento da Kick, verificação periódica de `is_live`, fim do chat do YouTube) → tela liberada e chat fechado. |
| YouTube Music (na aba YouTube) | Usa a mesma conta do YouTube. **Início**, **Explorar** (lançamentos, paradas por país, momentos e gêneros), **Biblioteca** e **Histórico**; busca com sugestões e filtros; artistas, álbuns, playlists e podcasts. Player só de áudio que continua tocando em qualquer aba: fila, aleatório, repetir, rádio, letra sincronizada, relacionados, velocidade, qualidade, temporizador e **Ver o vídeo**. Gostei, biblioteca, inscrição e playlists (criar, editar, apagar, mover). Um som de cada vez: a live fica muda e o vídeo gravado pausa. Para ouvir a música junto com a live ou o vídeo, cada um no seu volume, ligue **Tocar junto com lives e vídeos** em "Mais opções" no player da música. Detalhes em `docs/research/youtube-music.md`. |
| 4. Escrever sem limite de texto e ver todo o texto | Compositor ilimitado; divisão automática em partes conforme o limite da plataforma (Kick ≈500 caracteres/2048 bytes; Twitch 500; YouTube 200); exibição completa, sem truncamento; falha devolve o texto ao compositor. |
| 5. Ver e usar todos os emojis | **Kick e Twitch:** emotes nativos de cada plataforma + **externos 7TV, BetterTTV (BTTV) e FrankerFaceZ (FFZ)** globais e do canal, reconhecidos pelo código no texto, com **emotes animados (GIF/WebP)** no chat e seletor com abas e busca; **YouTube:** emojis customizados do chat + Unicode. O seletor também oferece os Unicode nas três plataformas. |
| YouTube: entrar no canal, ver vídeo, curtir/não curtir | Botão **Canal** e nome do canal (inclusive na barra superior do player) abrem a página do canal; página do vídeo com título, canal, inscritos, visualizações, data, descrição, **Gostar / Não gostei** (estado + contagem sincronizados) e relacionados. |
| YouTube: Início, Inscrições, Assistir mais tarde | **Início** (recomendações da conta), **Inscrições** (novidades dos canais inscritos), **Assistir mais tarde** (playlist `WL`: listar, salvar pelo botão **Mais tarde** nos cartões/linhas/página do vídeo, remover). |
| YouTube: qualidade, velocidade e tradução por IA | Qualidades até 4K+; velocidade 0,25×–2×; seletor de **faixa de áudio** com os idiomas do vídeo (original + dublagens automáticas por IA; ex.: `565uU9Y18` → English (original), Japanese, Polish, Portuguese, Russian, Turkish, Vietnamese). |

## Requisitos

**Linux:**
- Sessão gráfica X11 ou Wayland com XWayland (`DISPLAY` definido); o app usa Qt `xcb` para embutir o
  vídeo do mpv (`--wid`).
- **mpv** instalado (`sudo apt install mpv`; no Arch, `mpv`).
- **yt-dlp** 2026.12.12+ (usado no YouTube) com um runtime JavaScript disponível (`deno`, `node`
  ou `bun`) para resolver os desafios do YouTube.
- Python 3.11+ com `PySide6`, `requests`, `websockets`,
  `pillow`, `cryptography` (decifra cookies de perfis Chromium).
- Fontes de emoji coloridas para os emojis Unicode (ex.: `fonts-noto-color-emoji`).

**Windows 11 (x64) e macOS ARM64:**
- Use os pacotes prontos (`LiveView-Setup-…-x64.exe` / `.zip` portátil no Windows;
  `LiveView-…-macos-arm64.dmg` no macOS): eles já incluem Python, PySide6, **libmpv**, **Deno**,
  yt-dlp e todas as dependências.
- Para rodar do código-fonte: Python 3.12+, dependências do `requirements.txt` e a **libmpv**
  (`libmpv-2.dll` no Windows ou `libmpv.2.dylib` no macOS, via Homebrew `mpv`); o app procura a
  biblioteca ao lado do executável/pacote ou em `LIVEVIEW_LIBMPV`.
- No Windows/macOS o vídeo é renderizado pelo **libmpv em processo** (`MPV_RENDER_API_TYPE_SW`)
  no próprio widget Qt — não é mais necessária janela nativa X11 nem `--wid`.

O projeto usa um `.venv` (link para `../.venv`, com `--system-site-packages`, reaproveitando
PySide6 e yt-dlp do sistema). Para recriar em outra máquina:

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install PySide6 requests websockets pillow cryptography yt-dlp
```

## Como executar

```bash
./run.sh                     # abre na última plataforma usada (padrão: Kick → Em alta)
./run.sh xqc                 # Kick: abre o canal xqc
./run.sh twitch:gaules       # Twitch: abre o canal gaules
./run.sh youtube:dQw4w9WgXcQ # YouTube: abre o vídeo
./run.sh youtube:@mkbhd      # YouTube: abre o canal
./run.sh --version
```

Equivalente sem o script: `.venv/bin/python -m liveview [canal]`.

## Login e privacidade

- **Anúncio dentro do vídeo (YouTube):** ao abrir um vídeo, o app pergunta ao
  [SponsorBlock](https://sponsor.ajay.app/) onde ficam os trechos de patrocínio. O servidor recebe só os 5
  primeiros caracteres de um código (SHA-256) do vídeo, nunca o vídeo exato, nem dados da sua conta. Dá para
  desligar em Ajustes. Uses SponsorBlock data used under
  [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) from https://sponsor.ajay.app/.
- **Por que o navegador do sistema?** Kick e Google bloqueiam o login em navegadores internos de
  apps (Kick: “muitas tentativas, tente mais tarde”/HTTP 429; Google: “navegador não seguro”). O
  fluxo padrão abre o site no seu navegador e lê os cookies de sessão do perfil (cópia temporária
  do SQLite, sem alterar nem travar o navegador).
- **Kick:** cookie `session_token` (e `XSRF-TOKEN`); validado em `GET /api/v1/user`.
- **Twitch:** cookie `auth-token`; validado em GQL `CoreAuthCurrentUser` (`Authorization: OAuth`).
- **YouTube:** cookies de `.youtube.com`/`.google.com` (o yt-dlp recebe o jar completo, inclusive os
  cookies `__Secure-*`, necessários para lives autenticadas); a conta/canal escolhidos são guardados como
  `authuser` (índice da conta Google) + `page_id` (canal de marca, quando houver). Cada canal de
  marca usa `X-Goog-PageId` e `onBehalfOfUser` nas chamadas autenticadas. Se o Google rotacionar os
  cookies, o app aplica os novos valores recebidos do próprio YouTube, relê automaticamente o mesmo
  perfil do navegador ao abrir e tenta renovar a sessão em 401/403/logged_in=0 sem deslogar por erro
  de rede ou permissão de uma ação específica.
- Sessões em `~/.config/liveview/auth.json` no Linux (`0600`, diretório `0700`),
  `%APPDATA%\LiveView\auth.json` no Windows e `~/Library/Application Support/LiveView/auth.json`
  no macOS, uma entrada por plataforma (`kick`, `twitch`, `youtube`). Sessões antigas do KickView
  (`~/.config/kickview/auth.json`) são migradas automaticamente na primeira execução no Linux.
- **Cookies por sistema:** no Linux os cookies Chromium usam o chaveiro do sistema — **GNOME
  Keyring** (via Secret Service) ou **KWallet** (KDE), com o fallback `peanuts` para as lojas
  básicas/Flatpak — no formato OSCrypt v10/v11; no Windows usam DPAPI + AES-GCM com a chave do `Local
  State` do navegador; no macOS usam a senha do Keychain (`Chrome/Chromium/Brave/Microsoft Edge Safe
  Storage`) com PBKDF2 (1003 iterações). Cookies Firefox/Zen/LibreWolf funcionam sem criptografia em
  todos os sistemas. No Windows, cookies `v20` do Chrome recente (criptografia vinculada ao app)
  podem não ser decifráveis sem privilégio de sistema — nesse caso entre pelo
  Firefox/Zen/LibreWolf. No macOS não há leitura do Safari (use Chrome, Edge, Brave, Chromium ou
  Firefox/Zen/LibreWolf).
- A janela de login lista as contas encontradas e só conecta quando você clica em uma.
- URLs de reprodução assinadas (HLS/DASH) ficam só em memória e nunca são gravadas nem exibidas
  nos logs do app.

## Estrutura do projeto

```
liveview/
  app.py             entrada Qt (força xcb, cria QApplication/ícone, aceita canal/URL na linha de comando)
  mainwindow.py      janela principal: barra lateral + centro (navegação ou player) + chat; contas, login,
                     listas de seguidos/inscrições da barra lateral, "Tocando agora", tela cheia, teclado
  sidebar.py         barra lateral estilo TeleSpec (logo/avatar/menu, seletor de plataforma, busca, nav,
                     canais seguidos com "Canal ›" e "+", "Tocando agora")
  playerpage.py      PlayerController (dono do MultiView + ChatHub compartilhados; abre/fecha chats,
                     verifica lives) e PlayerPage (barra superior + multiview + chat)
  multiview.py       player central: VideoArea (layout 16:9 automático grade/destaque), StreamSlot (vídeo
                     nativo + placeholder; clique seleciona, clique duplo tela cheia) e MultiViewWidget
                     (barra de controles da tela selecionada: play, volume, seek, qualidade, velocidade,
                     áudio, fechar, chat, tela cheia); cliques atravessam a janela do mpv via XShape e as
                     janelas nativas são sincronizadas no redimensionamento
  player.py          MpvController (mpv via IPC JSON + --wid, sem UI própria; velocidade; áudio externo)
  workspace_base.py  base dos "browse controllers" de plataforma (páginas + delegação ao player)
  workspace_kick.py  páginas da Kick (Em alta, Seguindo, Buscar, Canal)
  workspace_twitch.py páginas da Twitch (Em alta, Seguindo, Buscar, Canal)
  buttons.py         botão padrão do app (ícone + nome) e ajuste a larguras estreitas
  workspace_youtube.py páginas do YouTube (Início, Inscrições, Assistir mais tarde, Buscar, Canal, Vídeo)
  adblock.py         proxy HLS local anti-anúncio da Twitch (porte do TwitchAdSolutions/vaft)
  chathub.py         abas de chat (um ChatPanel por tela) + seleção
  chat.py            ChatPanel genérico (histórico, renderização completa, emotes, envio em partes)
  chat_utils.py      HTML de mensagens/emotes/badges/links, divisão de mensagens longas (grafemas/bytes)
  auth.py            LoginDialog genérico (navegador do sistema, escolha de contas/canais)
  keep_awake.py      impede o protetor de tela durante a reprodução
  yt_live.py         lives do YouTube em 1440p/2160p (servidor local que emenda os segmentos)
  browsers.py        leitura de cookies dos navegadores reais (Firefox/Zen/LibreWolf…, Chrome/Chromium/Brave/Edge…)
  config.py          diretórios, auth.json por plataforma (0600) e preferências (migra dados do KickView)
  statspopup.py      pop-up flutuante de “estatísticas nerds” (API da plataforma + propriedades do mpv)
  cards.py           cartões e linhas reutilizáveis (lives, vídeos, canais, grade responsiva)
  emotes.py          seletor de emotes (abas + busca) e normalização de emotes da Kick
  images.py          carregador assíncrono de imagens com cache
  widgets.py / icons.py / theme.py / util.py / workers.py   apoio de UI
  platforms/
    base.py          modelos comuns (StreamRequest, PlaybackPlan, Variant, AudioTrack, ChatAdapter, PlatformAdapter, LoginSpec)
    kick.py          Kick: API, HLS, chat Centrifugo, login por cookie
    twitch.py        Twitch: GQL, tokens+usher (HLS), chat IRC WebSocket, login por cookie
    youtube.py       YouTube: InnerTube (feeds, busca, canal, curtir, Assistir mais tarde, contas/canais), yt-dlp, chat ao vivo
    ytmusic.py       YouTube Music: páginas, busca, fila, letra, biblioteca e playlists (mesma conta do YouTube)
  docs/research/     relatórios das APIs pesquisadas ao vivo (twitch.md, youtube.md) e scripts de sondagem
```

## Como funciona o chat em cada plataforma

- **Kick:** histórico `GET /api/v2/channels/{id}/messages` + tempo real Centrifugo (WebSocket);
  envio por `POST /api/v2/messages/send/{chatroomId}` com fallback para
  `POST web.kick.com/api/v1/channels/{channelId}/chat/messages`.
- **Twitch:** IRC via WebSocket (`wss://irc-ws.chat.twitch.tv:443`): leitura anônima
  (`justinfan…`) com tags (emotes, badges, cores, respostas, bits, USERNOTICE, CLEARCHAT…); envio
  autenticado com `PASS oauth:<auth-token>` + `PRIVMSG #canal :texto` (≈500 caracteres; o adaptador
  espaça os envios em ~1,6 s para respeitar o limite de 20 msgs/30 s).
- **YouTube:** `live_chat/get_live_chat` (InnerTube) com polling pela continuação/invalidação; texto,
  emojis customizados, Super Chat, membros, presentes, avisos, mensagens removidas e banner fixado;
  envio por `live_chat/send_message` com cookies do navegador (melhor esforço). Limite ~200
  caracteres por mensagem. O envio é **otimista**: a mensagem aparece na hora como "enviando…" e é
  confirmada pelo eco do chat (o poll acorda assim que você envia, sem esperar os ~10 s do
  YouTube); uma recusa real do servidor mostra o motivo na própria mensagem e devolve o texto ao
  compositor — o envio nunca é cancelado por demora.
- **Enquetes no chat do YouTube (lives):** enquetes criadas pelo canal aparecem num cartão acima do
  compositor (pergunta, opções com barra de resultado e percentual, total de votos). Votar é um
  clique: a escolha marca na hora ("Registrando seu voto…"), é confirmada pelo YouTube e o
  resultado atualiza sozinho; sem login, o cartão oferece "Entrar para votar"; erro mostra o motivo
  com "Tentar de novo"; enquete encerrada vira "Resultado". Dá para ocultar a enquete naquela live.
- **Histórico do YouTube:** os vídeos assistidos no LiveView agora entram no histórico da conta (o
  app envia os sinais de videostats — `playback`/`watchtime`/`atr` — como o player do site) e
  aparecem na aba **Histórico** imediatamente, mesmo antes de o servidor listá-los.
- O composer mostra o contador e divide textos longos automaticamente em partes conforme os limites
  de cada plataforma.

## O que foi verificado ao vivo (20/12/2026) e o que não foi

**Verificado ao vivo com dados/sessões reais deste computador:**

- **Kick:** login pela captura do cookie do Zen Browser (conta real validada), Em alta, Seguindo
  (barra lateral + página), canal + VODs, reprodução ao vivo e VOD no mpv, troca de qualidade
  (1080p60/720p60), seek, velocidade, chat (histórico + tempo real + envio em partes com API
  simulada e reconciliação).
- **Twitch:** login pela captura do `auth-token` real, Em alta (24 lives), busca, canal, VODs,
  reprodução ao vivo (1080p50) e VOD (até 1080p60) com tokens GQL + usher, troca de qualidade
  preservando posição, chat IRC com emotes e badges, lista de seguidos na barra lateral (100 itens,
  ao vivo primeiro), roteamento de áudio entre telas.
- **YouTube (correção 0.5.0 — live fechando sozinha):** o check periódico de “live acabou” usava
  `player` anônimo, que respondia `LOGIN_REQUIRED` (isLive ausente) e derrubava a tela e o chat com
  “A live terminou” a cada ~45 s. Agora o estado é consultado com a sessão autenticada
  (`player` + `liveBroadcastDetails.isLiveNow`), retorna `None` quando incerto (não fecha nada) e o
  chat do YouTube só encerra a tela depois de confirmar o fim. Testado: live da Lofi Girl seguiu
  tocando e com chat conectado após o check de 45 s e até 65 s; vídeo continuou após 32 s.
- **Estatísticas nerds + botões do rodapé (0.5.0):** testados com live da Kick, Twitch (proxy
  anti-anúncio ativo, 53 mil espectadores, 7 qualidades, mpv 1080p60 vaapi, H.264, AAC 160 kbps,
  buffer ~10 s, 4,9 MB/s) e YouTube (6.859 assistindo agora, 15,8 mi inscritos, HLS 1080p30, 752 kbps);
  botão da barra lateral oculta/mostra a sidebar e troca o ícone/tooltip; atalho N abre o pop-up.
- **Miniaturas pretas no layout destaque (correção 0.6.1):** ao alternar a tela grande/miniaturas
  com 3+ telas (ex.: 2 lives + 1 vídeo), o Qt não movia a janela nativa X11 da VideoFrame quando só
  a posição mudava (o tamanho continuava igual), deixando uma miniatura preta/sobreposta. Agora a
  geometria X11 da VideoFrame é sincronizada explicitamente com o layout Qt (além da janela do
  mpv), testado alternando seleção entre lives e vídeo e substituindo transmissões em todas as
  posições do layout destaque sem nenhuma miniatura preta.
- **Comentários de vídeo do YouTube (0.6.0):** abertos automaticamente no painel direito ao tocar
  um vídeo (20 comentários da primeira página em `dQw4w9WgXcQ`, com autor, tempo relativo, curtidas
  e respostas; vídeos com comentários desativados mostram aviso no mesmo painel). O envio foi
  validado na interface com resposta simulada do `post_comment` (compositor → pendente → comentário
  “VOCÊ” sem duplicar); a chamada real `comment/create_comment` foi implementada a partir do
  `createCommentParams` obtido ao vivo, sem postar comentário real na conta durante o teste.
  Ciclo de vida testado: live → vídeo na mesma tela descartou o chat da live e abriu os comentários;
  fechar a tela fechou os comentários; “fechar tudo” (`close_all`) fechou todos os chats.
- **Início do YouTube com assuntos e Shorts (0.6.0):** 20 chips carregados do perfil (Tudo
  selecionado em branco, Ao vivo, Jogos, Música, etc.), filtro “Música” retornou 48–58 vídeos,
  “Ao vivo” 24 lives, “Tudo” restaurou 20–21 vídeos + 18 Shorts; clique em um Short tocou o vídeo
  no player; setas de rolagem dos chips e da prateleira de Shorts funcionando.
- **Avatares:** verificado na interface: YouTube 21/21 cartões do Início, 104/104 cartões de
  Inscrições, 45/45 canais na sidebar (Inscrições), 14/14 no Assistir mais tarde, 23/23 na busca;
  Twitch 100/100 na sidebar; Kick 7/7 na sidebar.
- **YouTube (correção 0.4.0):** o yt-dlp passou a receber também os cookies `__Secure-*` e a ter
  fallback de clients; **live** (Lofi Girl, chat ao vivo conectando) e **vídeo** tocaram normalmente
  no player central (VOD com 6 qualidades e faixa de áudio; live HLS).
- **Twitch anti-anúncio:** live tocada pelo proxy local (`http://127.0.0.1:<porta>/live/…`), playlist
  servida sem anúncios (12 segmentos `,live`, 0 segmentos `Amazon|…`/`stitched`), avançando a sequência
  e fechando a sessão ao fechar a tela; reprodução no mpv em ~4 s.
- **Player/UI (0.4.0):** seleção de tela com **um único clique real** (XTest), roteamento de som/chat
  junto, contorno da tela ativa em laranja, clique duplo em tela cheia, redimensionamento mantendo o
  alinhamento das duas telas, fechar tela pelo botão ✕ fechando o chat correspondente; logo "Live"
  laranja com play alinhado e superfícies do chat/sidebar/barras unificadas.
- **YouTube:** login com **4 canais enumerados** em 3 contas Google — incluindo o **canal de marca**
  `Marcio2AA` (@Marcio2AA, 24 inscritos) ao lado do canal pessoal @marcioalves2773, além de
  @marcioalves109 e Yeda — e escolha do canal de marca na lista; com o canal de marca: **Início**
  (21 recomendações), **Inscrições** (104 itens), **Assistir mais tarde** (14 itens), busca (23
  vídeos), canal (Vídeos/Ao Vivo/Sobre), página do vídeo, **Gostar/Não gostei** (ida e volta
  LIKE → INDIFFERENT confirmada), reprodução de VOD até 2160p (teste 4K 60fps), troca de qualidade
  preservando posição, **faixas de áudio/dublagens** (7 idiomas; troca para Português confirmada),
  live HLS e **chat ao vivo** (~60 mensagens em 15 s).
- **Player central (novo)**: player único misturando **Kick + Twitch + YouTube** — testado com 1, 2,
  3 e **4 telas ao mesmo tempo** (grade 2x2 e modo destaque), som só da tela selecionada (clique no
  vídeo seleciona), abas de chat para cada tela, fechar tela pela barra (fecha o chat), “Tocando
  agora” ao voltar para a navegação, tela cheia (F/Esc), troca de plataforma na barra lateral
  mantendo as transmissões tocando.
- **Fechamento automático do chat**: evento `StopStreamBroadcast` da Kick, verificação periódica de
  `is_live` da Twitch e `chatEnded` genérico encerram a tela e o chat.

- **Shorts em nova tela (0.8.47):** os Shorts do Início do YouTube e do Histórico ganharam o botão **Nova tela**, que aparece ao passar o mouse, como nos outros vídeos. O clique no Short continua abrindo na tela ativa.
- **Início e Em alta sem limite (0.8.46):** o Em alta da Kick e da Twitch e o Início do YouTube, com os assuntos, carregam mais itens ao rolar, como nas Categorias. O total e o aviso de fim da lista ficam embaixo dos cartões.
- **Vídeo sem título por cima (0.8.45):** com várias telas abertas, o título não aparece mais sobre a imagem ao passar o mouse; ele continua na barra de controle, para a tela selecionada.
- **Ajustes no player e no tour (0.8.44):** o tour abre a cada início do app até a pessoa desligar a chave "Mostrar sempre que o LiveView abrir", inclusive para quem já usava o app. Ao abrir o primeiro vídeo do YouTube, ele continua no painel ao lado, mostrando as abas Vídeo e Ajustes; com um vídeo aberto, também fica em menu de contas → **Ver o tour do vídeo**. Gostei e Não gostei saíram de cima do vídeo e ficam só na aba Vídeo. As Estatísticas nerds não cortam mais as últimas linhas. O escudo do anti-anúncio da Twitch agora faz parte da tela de vídeo, sem abrir outra janela no sistema. O botão Entrar (ou o nome da conta) ganhou uma seta, que gira com o menu aberto. Conferido com vídeos de teste; o escudo, com um anúncio simulado.
- **Tour de boas-vindas (0.8.43):** na primeira abertura, 11 diálogos curtos mostram cada função, com a parte da tela em destaque. A chave "Mostrar sempre que o LiveView abrir" liga ou desliga o tour, que também abre em menu de contas → **Ver o tour**. Quem já usava o app não é interrompido. Conferido com canais simulados, em janela grande e pequena.
- **Remover músicas da playlist (0.8.42):** "Remover da playlist" agora aparece também em "Músicas que gostei", onde remover tira o Gostei, e a música some da lista na hora. O Gostei passa a valer no vídeo certo quando a música e o clipe são vídeos diferentes no YouTube; antes, tirar o Gostei podia não ter efeito. Conferido com testes automáticos, com respostas simuladas do YouTube.
- **Música junto com vídeos gravados (0.8.41):** a opção de tocar a música junto, que valia só para lives, agora vale também para vídeos gravados e se chama "Tocar junto com lives e vídeos", em "Mais opções" no player da música. Cada um fica no seu volume, e pausar ou trocar um não para o outro. Conferido com arquivos de teste, sem saída de som.
- **YouTube Music (0.8.40):** a aba YouTube ganhou a seção YouTube Music, ao lado de "Assistir mais tarde" e "Histórico", com a mesma conta do YouTube: Início, Explorar, Biblioteca e Histórico, busca com filtros, artistas, álbuns, playlists e podcasts. O player é só de áudio e continua tocando em qualquer aba, com fila, aleatório, repetir, rádio, letra e temporizador. Também dá para marcar Gostei e criar e editar playlists. Com uma live aberta, a música a deixa sem som ou, com a opção "Tocar junto com a live", as duas tocam, cada uma no seu volume. Conferido com conta conectada: Biblioteca, Histórico, Gostei, criar playlist e adicionar músicas; editar, reordenar e apagar playlist e se inscrever em artista só foram conferidos com conta simulada.
- **Mensagens com emoji no chat do YouTube (0.8.38):** uma mensagem que saiu não aparece mais como falha por ter emoji. O YouTube devolve 😂 como `:joy:` e transforma `<3` e `:P` em emoji, e o LiveView não reconhecia a própria mensagem no chat; agora reconhece em qualquer uma das formas. Os avisos do chat também mostram o emoji no lugar do código. Conferido com mensagens de lives reais, sem conta conectada; ainda não foi visto num envio de verdade.
- **Quem pode escrever no chat do YouTube (0.8.37):** quando o canal restringe o chat, o aviso fica fixo junto ao campo de mensagem, com o texto do próprio YouTube: só inscritos (e há quanto tempo), só membros, modo lento ou chat desativado. Ele muda sozinho se o canal ligar ou desligar um modo durante a live. O campo continua liberado para quem pode escrever, e a mensagem que não sai mostra o motivo em vez de um erro genérico. Os avisos foram conferidos em lives reais, sem conta conectada; a resposta do YouTube a uma conta barrada segue o formato do site, mas ainda não foi vista num envio de verdade.
- **Raid nas três plataformas (0.8.36):** o aviso de raid recebida sai em português e, na Twitch e na Kick, com o número de espectadores; na Kick o nome aparecia trocado. Quando o canal que você assiste manda uma raid, o chat mostra o destino com o botão "Assistir", que abre a live na mesma tela, e o convite continua num aviso se a live de origem terminar. No YouTube vale para o redirecionamento ao vivo, que antes era ignorado. Conferido com raids reais: as recebidas na Twitch e na Kick e o aviso das enviadas na Twitch. A enviada na Kick e o redirecionamento do YouTube seguem o formato conhecido, mas ainda não foram vistos numa raid de verdade.
- **Lives e estreias agendadas, e pular o anúncio do vídeo (0.8.35):** abrir uma live ou estreia do YouTube que ainda não começou não mostra mais erro: a tela lê o horário dela, faz a contagem regressiva e o vídeo entra sozinho na hora, mesmo que o canal atrase ou mude o horário. Nos vídeos gravados do YouTube, o anúncio feito dentro do próprio vídeo aparece pintado na linha do tempo, com uma bolinha no fim, e o botão "Pular anúncio" (tecla S) leva até ela. Os trechos vêm do SponsorBlock, marcados por voluntários, e dá para desligar em Ajustes.
- **Relatório de problema sem conta e correções gerais (0.8.34):** o botão Enviar de "Relatar problema" manda o texto direto para o servidor do LiveView, sem precisar de conta no GitHub; se a internet falhar, o texto fica guardado para tentar de novo. No chat do YouTube, a conferência que o site faz antes de publicar não aparece mais como erro. Um teste completo do app trouxe dezenas de correções: vídeo que falhou ou terminou abre de novo, a pausa continua ao trocar a qualidade, avisos aparecem em tela cheia, o chat não perde a rolagem, cada chat guarda o próprio rascunho, mensagens de pessoas banidas somem e o login não se perde por uma recusa passageira.
- **Canais seguidos e relatório de problema (0.8.33):** a lista de seguidos deixava de mostrar gente ao vivo: na Twitch, para quem segue mais de 100 canais; no YouTube, quando o canal não tinha vídeo recente no feed. Agora ela usa a mesma lista do menu lateral dos sites. Os erros mostrados na tela já entram no relatório de problema, que abre pronto para enviar e não se perde mais no login do GitHub.
- **Protetor de tela no Linux (0.8.32):** no Wayland (KDE e outros), o protetor de tela ligava mesmo com uma live ou vídeo tocando; agora o app pede ao ambiente gráfico para manter a tela ligada durante a reprodução.
- **Som nas lives acima de 1080p e protetor de tela (0.8.31):** lives do YouTube em 1440p e 2160p tocavam sem som; agora o som acompanha a imagem. No macOS e no Windows, o protetor de tela não liga mais enquanto uma live ou vídeo está tocando (com tudo pausado ou parado, volta ao normal).
- **Escolha do navegador e lives em 4K (0.8.30):** a janela de login da Kick, da Twitch e do YouTube tem agora uma lista dos navegadores encontrados no computador, para escolher de qual ler a sessão. Lives do YouTube transmitidas em 1440p ou 2160p mostram essas qualidades no menu (no automático continuam até 1080p). A busca de navegadores fora da lista conhecida também melhorou no Windows e no macOS.
- **Interface única (0.8.29):** a interface em página HTML virou a única do LiveView e a antiga (widgets Qt) foi removida. As contas, preferências e funções continuam as mesmas; a opção `--nova-interface` deixou de existir, porque o app já abre nela.
- **Interface nova completa, ainda opcional (0.8.28):** no menu da conta (ou com `liveview --nova-interface`) dá para abrir a interface nova, com as mesmas contas, preferências e funções da atual. A atual continua sendo a padrão, e abrir o app normalmente volta para ela. A lista de conferência está em `docs/interface-nova-conferencia.md`.
- **Chat preso em "conectando" (0.8.28):** em sistemas em que o app não encontra os certificados de segurança, como o macOS, o chat ao vivo da Kick e da Twitch não conectava. Agora ele usa os certificados que vêm no próprio app.
- **Picture-in-picture no macOS (0.8.28):** a janela flutuante deixou de ficar transparente e volta a poder ser arrastada.
- **Relatar problema (0.8.28):** o app anota as próprias falhas, sem senhas nem dados da conta, e avisa. Em "Relatar problema", no menu da conta, você confere o texto e decide se envia. Não precisa de conta: o relatório vai só para quem desenvolve o app.
- **Chat oculto continua oculto (0.8.27):** com várias telas abertas, clicar em outra trazia o chat de volta com o botão desmarcado; agora ele só volta quando você pedir.
- **Correções (0.8.27):** a velocidade de um vídeo não passa mais para a live aberta depois na mesma tela, voltar a qualidade para Automática funciona, e arrastar um vídeo até o fim o conclui em vez de congelar.
- **Som e imagem começam juntos (0.8.26):** ao abrir um vídeo ou live, o som tocava por alguns segundos com a tela ainda em "Carregando…", porque o painel de emojis do chat era montado várias vezes mesmo fechado. Agora ele só é montado ao abrir, e o som espera a imagem; os vídeos também aparecem mais rápido.
- **Emojis da aba Unicode (0.8.26):** clicar neles no painel do chat não inseria nada no campo de mensagem; agora insere.
- **Fechar um vídeo concluído com outra tela aberta (0.8.25):** clicar no aviso "Vídeo concluído" não selecionava a tela, e o botão de fechar agia sobre a outra. Agora o clique seleciona também as telas concluídas, com erro ou carregando.
- **Vídeo com escala de tela no Linux (0.8.24):** com o monitor em uma escala diferente de 100% (115%, 125%, 150%…), a janela do vídeo encolhia até sumir e ficava só a tela preta. Agora ela acompanha a escala do sistema, inclusive em tela cheia e no picture-in-picture.
- **Picture-in-picture (0.8.23):** um botão novo na barra do player (ou a tecla **P**) leva o vídeo ou a live para uma janela flutuante sempre no topo, que continua tocando com o app minimizado ou na navegação. Arraste para mover, use as bordas para redimensionar e dê um clique duplo para trazer de volta.
- **Login pelo Chrome/Chromium/Brave no KDE (0.8.22):** nesses navegadores a chave que cifra os cookies fica no **KWallet**; o LiveView agora a lê de lá, além do chaveiro do GNOME e das lojas básicas/Flatpak. Assim o login pelo navegador passa a funcionar no KDE. No Windows (inclusive os cookies App-Bound `v20`) e no macOS já funcionava.
- **Mais navegadores reconhecidos (0.8.22):** o LiveView descobre também navegadores Chromium/Firefox instalados por Flatpak/Snap que não estavam na lista fixa (ungoogled-chromium, Chrome Dev/Beta/for Testing, Vivaldi/Opera em Flatpak…).
- **Copiar o link para compartilhar (0.8.22):** um botão novo na barra do player copia o endereço do vídeo ou da live.
- **Janela de login não fecha mais sozinha (0.8.21):** na Kick, na Twitch e no YouTube ela entrava na primeira sessão válida do navegador e fechava sem aviso; agora lista as contas encontradas e só conecta quando você clica em uma.
- **Login só pelo navegador instalado (0.8.21):** saíram o navegador integrado e a opção de colar token/cookies; a conta é importada do navegador em que você já entrou.
- **Título cortado na barra lateral do YouTube (0.8.20):** “Inscrições do YouTube” não cabia ao lado do botão Atualizar; agora o título é só “Inscrições”.
- **Congelamento da interface corrigido (0.8.19):** o app podia parar de responder enquanto o vídeo seguia tocando. Era um travamento cruzado entre a thread da interface e as que decodificam as imagens do chat; agora há um teste automático para esse caso.
- **Botões e ícones uniformizados (0.8.19):** todas as telas usam o mesmo botão, com ícone e nome ao lado; a barra do player e as miniaturas mostram só o ícone, com o nome na dica. Em larguras estreitas, listas e cabeçalhos de canal escondem os nomes. O texto sobre o laranja ficou escuro, mais legível.
- **Página do canal do YouTube completa (0.8.19):** ganhou **Assistir** (a live no ar ou, sem live, o vídeo mais recente), **Multiview** e **Inscrever-se**, na mesma ordem da Twitch e da Kick.
- **Lista de seguidos sempre em dia na Kick e na Twitch (0.8.18):** a barra lateral se renova a cada minuto e ao voltar para o app, e a página Seguindo recarrega ao abrir, então o que você segue no site ou no celular aparece sozinho. Depois de **Seguir** pelo navegador, o app consulta o canal até a mudança aparecer. Uma falha de rede não apaga mais a lista.
- **Busca, filtros e rolagem infinita nas Categorias (0.8.17):** dentro de uma categoria dá para procurar por canal, título ou tag, filtrar por idioma e ordenar; a lista de categorias também tem busca. Ao chegar perto do fim, as próximas lives/categorias carregam sozinhas. Como as plataformas não oferecem busca de texto dentro da categoria, o app filtra as lives carregadas e vai puxando mais páginas. Kick via `web.kick.com/api/v1/livestreams` (cursor `after`); Twitch via GraphQL (`after` + `GameStreamOptions`).
- **Listas ficavam vazias ao rolar (0.8.17):** a grade de lives desenhava os cartões no topo em vez da posição rolada; corrigido em todas as páginas que usam a grade.
- **Seguir canais na Kick e na Twitch (0.8.17):** as duas plataformas barram essa ação fora do navegador (proteção antirrobô). Em vez de mostrar um erro, o app abre o canal no navegador para concluir por lá e atualiza o botão ao voltar.
- **Categorias na Kick e na Twitch (0.8.16):** nova aba **Categorias** nas duas plataformas, como nos
  sites. Mostra as categorias mais vistas agora (box art + espectadores) numa grade; ao clicar numa
  categoria, abre as lives ao vivo dela (com botão **Categorias** para voltar). Kick via
  `/api/v1/subcategories` e `/stream/livestreams/<slug>`; Twitch via GraphQL (`games` por `VIEWER_COUNT`
  e `game(slug).streams`).
- **Chrome/Chromium no macOS: prompt do Keychain com tempo e sem repetição (0.8.15):** ao ler a chave de cookies do Chrome/Chromium no Mac, o app abria o diálogo de senha do Keychain, mas com timeout de 8 s (curto para o usuário digitar a senha) e tentando vários comandos — cada um podia abrir um novo prompt, então o `security` era morto antes da resposta e a chave vinha vazia. Agora o LiveView tenta primeiro a busca padrão (que costuma achar com um único prompt), **para no primeiro sucesso** e espera até 30 s pela resposta. Dica: clique em **"Sempre Permitir"** no diálogo para não ver o pedido de novo.
- **Login do YouTube (e demais) no Chrome do macOS corrigido (0.8.14):** no macOS, a chave que decifra os cookies do Chrome/Edge/Brave fica no *login keychain* legado, mas o app consultava a busca padrão (que no macOS recente mira o *data-protection keychain*) e não a encontrava — então nenhum cookie decifrava e o login "pelo navegador" falhava (incl. YouTube). Agora o LiveView consulta explicitamente o `login.keychain-db` (com o nome de conta correto, ex.: "Chrome") antes da busca padrão. O Chrome no macOS continua em cookies `v10` (não é App-Bound).
- **Login pelo navegador no Chrome/Edge/Brave e no Safari (0.8.13):** o login "puxando do navegador" (Kick, Twitch e YouTube) falhava para quem usa Chrome/Edge/Brave recentes no Windows, porque esses navegadores passaram a cifrar os cookies com *App-Bound Encryption* (prefixo `v20`); agora o LiveView pede a chave ao serviço de elevação do próprio navegador (via COM) e decifra o cookie. No macOS o app passou a ler também os cookies do **Safari** (`Cookies.binarycookies`), cobrindo o navegador padrão do Mac. Quando a leitura esbarra em proteção do sistema (App-Bound sem chave, Keychain não liberado ou Safari sem Acesso Total ao Disco), a janela de login agora explica o motivo e orienta o caminho que funciona (Firefox/Zen ou colar o cookie).
- **Auto-ocultar a barra de controles (0.8.13):** a barra inferior do player ganhou um botão de **auto-hide** (ícone de olho): ligado, a barra some sozinha após alguns segundos sem movimento do mouse e reaparece ao mover o cursor (ou aproximá-lo do rodapé) — ideal para assistir sem distração. A barra também traz o ícone de **mostrar/ocultar a barra de canais** à esquerda (um clique esconde, outro traz de volta; também em `Ctrl+B`). A preferência de auto-hide é lembrada entre sessões.
- **Abertura e uso mais leves (0.8.12):** imagens (capas, avatares, emotes e badges) agora usam uma sessão HTTP com pool de conexões, pool dedicado de downloads, cache em disco com limite de 160 MB, deduplicação de pedidos e miniaturas já reduzidas para o tamanho de exibição; grades de cartões são montadas só para a área visível (reaproveitando cartões ao atualizar), capas evitam reescalar a cada repaint, o chat agrupa rajadas de mensagens e limita o histórico quando fica em segundo plano, e timers de overlays, tooltip de título, X11/mpv e validação de sessões só rodam quando necessários (com fallback lento apenas para o mpv externo no Linux).
- **Login do YouTube sem expirar (0.8.11):** os cookies de sessão do YouTube agora são atualizados durante o uso quando o Google os rotaciona (`Set-Cookie` de `__Secure-*PSIDTS`, `SIDCC` etc.) e salvos no `auth.json`; a abertura relê primeiro os cookies mais recentes do perfil do navegador (escolhendo por nome a cópia mais nova entre `.youtube.com` e `.google.com`) e só cai para o snapshot salvo se necessário. Em 401/403 ou `logged_in=0`, o app tenta renovar a sessão pelo navegador e repete a chamada uma vez; um 403 de permissão de uma ação não desloga mais a conta, e o logout só acontece se a renovação realmente falhar (erro de rede mantém a sessão).
- **Atualização automática corrigida no Windows (0.8.10):** o live update no Windows instalado falhava porque o script PowerShell era gravado em UTF-8 sem BOM (o PowerShell 5.1 corrompia caminhos com acentos), herdava o diretório do app, ignorava erros/código de saída do instalador e iniciava o PowerShell com flags/handles inadequados no executável GUI. Agora o script usa UTF-8 com BOM, muda para um diretório neutro, confere o código de saída do instalador (com `/DIR=` explícito), relança a versão anterior em caso de falha, registra o passo a passo em `%LOCALAPPDATA%\LiveView\cache\updates\update.log`, detecta o instalador por `unins*.exe` e troca a pasta portátil com backup/rollback e cópia entre discos. O macOS também ganhou backup/rollback e log. Testes de integração rodam de verdade no PowerShell no `windows-latest`, e o workflow manual **Teste de live update (Windows)** valida o fluxo completo com os pacotes compilados da última release.
- **Carregamento mais rápido no YouTube (0.8.9):** vídeos e lives agora usam uma única extração do yt-dlp (antes eram duas) e as URLs já vêm prontas para todas as qualidades e faixas de áudio; trocas de qualidade/áudio usam um cache curto e são quase instantâneas. A primeira reprodução caiu de ~10–14 s para ~5–8 s em vídeos e ~2–4 s em lives.
- **VODs de lives encerradas no YouTube corrigidos (0.8.8):** o selo “AO VIVO” do avatar de um canal que está transmitindo agora estava marcando como live os VODs de lives encerradas e vídeos normais do mesmo canal; o app abria o chat/replay e fechava o player quando o replay terminava (~20 s) ou no check de live (~45 s). Agora só o selo da própria miniatura (ou o avatar apontando para o mesmo vídeo) classifica um item como live, o pedido é reconciliado com o `is_live` real do yt-dlp e o fim do replay não fecha o player; VODs de lives encerradas abrem como vídeo, com barra de progresso, comentários e histórico.
- **Voto em enquetes do YouTube corrigido (0.8.7):** o voto passou a usar o `params` que o próprio YouTube manda em cada opção da enquete (com o token da enquete) — o formato montado localmente era recusado com HTTP 400; se a enquete tiver sido recebida antes do login, o app rebusca os dados antes de votar e avisa para tocar de novo.
- **Inscrições sempre atualizadas (0.8.7):** a aba Inscrições rebusca o feed ao abrir quando a lista tem mais de 1 minuto, a cada ~20 s enquanto está aberta e sempre que uma live começa ou termina no app — não fica mais presa numa live antiga depois que o canal entrou ao vivo de novo.
- **Envio no chat do YouTube corrigido (0.8.6):** o aviso “Não foi possível enviar: …” mostrava o código do envio em vez do motivo e podia aparecer mesmo com a mensagem aceita; agora o envio é confirmado pelo eco do chat na hora (o poll acorda assim que você envia, sem esperar os ~10 s do YouTube), uma recusa real do servidor aparece na própria mensagem e o texto volta ao compositor — o envio nunca é cancelado por demora.
- **Enquetes nas lives do YouTube (0.8.6):** as enquetes criadas pelo canal aparecem num cartão acima do compositor, com pergunta, opções, barra de resultado e percentual; votar é um clique, com estados claros (sem login, registrando, votado, erro com “Tentar de novo”, encerrada como resultado final) e botão para ocultar na live.
- **Histórico do YouTube (0.8.6):** os vídeos assistidos no LiveView agora entram no histórico da conta (o app envia os sinais de videostats como o player do site) e aparecem na aba Histórico na hora, sem esperar o site.
- **Multiview com títulos legíveis (0.8.5):** o título de cada tela aparece ao passar o mouse no canto superior esquerdo, dentro da área segura, com degradê escuro no topo para contraste sobre qualquer cena, fonte adaptativa (11–18 px), uma linha com reticências e sem cobrir o centro da ação.
- **Ações nas miniaturas (0.8.5):** botões de assistir, adicionar ao multiview, Assistir mais tarde e abrir canal no canto superior direito da miniatura, com fundo opaco, borda branca e ícones maiores de alto contraste; o selo de duração deixa de ser coberto.
- **Botão Inscrever-se redesenhado (0.8.4):** componente único no player e na página do vídeo,
  com ícone de “+”, estado **Inscrito** com sino laranja, dica **Cancelar inscrição** ao passar o
  mouse, largura estável entre rótulos, estados de carregando/enviando, foco de teclado e
  tooltips/nomes acessíveis; a inscrição continua otimista (aplica na hora e reverte em caso de erro).
- **Chat limpo e curtidas no player (0.8.3):** removidos os selos/etiquetas (SUB, MOD, MEMBRO,
  VOCÊ etc.) exibidos antes do nick do remetente nas três plataformas; no player do YouTube,
  um controle segmentado **Gostar | Não gostei** aparece dentro do vídeo/live ao passar o mouse
  (like com ícone + contagem ou “Gostar/Gostei”, não gostar só com ícone e tooltip, estado ativo
  em laranja, foco de teclado e estados de hover/ocupado), usando o mesmo componente da página do vídeo.
- **Emotes externos e animados (0.8.2):** provedores 7TV, BetterTTV e FrankerFaceZ (globais e
  por canal) para Twitch e Kick, reconhecimento por código no texto (inclusive códigos com
  pontuação como `:tf:`), seletor com abas 7TV/BTTV/FFZ + paginação e animação de GIF/WebP/APNG
  no chat (decodificação em segundo plano com cache de quadros).
- **Portabilidade multiplataforma (0.8.1):** o mesmo código roda em **Linux**, **Windows 11** e
  **macOS ARM64** com uma camada de plataforma (`liveview/platform_support.py`):
  - caminhos de configuração/cache por SO (XDG no Linux, `%APPDATA%`/`%LOCALAPPDATA%` no Windows,
    `Library/Application Support`/`Library/Caches` no macOS);
  - leitura de cookies de navegadores reais nos três sistemas (descoberta de perfis e decifração
    OSCrypt por SO, veja “Login e privacidade”);
  - backend de vídeo `libmpv` em processo via ctypes + render API por software
    (`liveview/libmpv_backend.py`), usado no Windows e no macOS, mantendo o backend X11
    (`mpv --wid`) intacto no Linux; a fábrica fica em `liveview/video.py`
    (`LIVEVIEW_VIDEO_BACKEND=libmpv|x11` permite forçar o backend para testes);
  - `--self-test MIDIA` roda um autoteste headless do libmpv (carrega um vídeo local, renderiza
    quadros e verifica imagem não preta + avanço do tempo), usado nos builds de CI/pacotes;
  - GitHub Actions (`.github/workflows/ci.yml` e `release.yml`) testa Linux/Windows/macOS e, em
    tags `v*`, gera e publica automaticamente pacote Arch, AppImage, instalador+zip Windows e DMG
    macOS ARM64. Runners padrão de repositório público são gratuitos.

**Não verificado ao vivo / limitações conhecidas:**

- **Seguir/deixar de seguir canais na Twitch** (mutações GQL `followUser`/`unfollowUser`): montado
  conforme o schema atual, mas não executado para não alterar a sua conta.
- **Enviar mensagens reais na Twitch e no YouTube**: implementado com tratamento de erro (o texto
  volta ao compositor se recusado), mas não enviamos mensagens na sua conta. Na Kick o envio foi
  validado com API simulada.
- **Seguindo da Twitch**: a Twitch bloqueia a paginação (`after`) com verificação de integridade;
  o LiveView mostra os **primeiros 100 canais seguidos** e avisa quando há mais.
- **Início do YouTube** depende de a conta/canal ter histórico de recomendações: sem histórico o
  YouTube devolve feed vazio (o app avisa para trocar de canal ou ver Inscrições).
- **YouTube chat**: envio pode ser recusado pelo anti-bot em algumas contas/lives; chat replay de
  VODs não é exibido.
- **Canais “marca”** são listados (um por canal de marca de cada conta Google); “Inscrever-se” no
  YouTube funciona no player e na página do vídeo (curtidas, Inscrições e Assistir mais tarde também).

## Pacotes instaláveis

Os pacotes abaixo são gerados localmente ou pelo workflow **Pacotes e Release** no GitHub a cada
tag `v*` (e podem ser gerados sob demanda com `workflow_dispatch`, escolhendo a plataforma).

### Arch Linux (`dist/liveview-0.8.12-1-any.pkg.tar.zst`)

Pacote nativo `pacman` gerado com `makepkg` a partir do `PKGBUILD` em `packaging/arch/`:

```bash
sudo pacman -U dist/liveview-0.8.12-1-any.pkg.tar.zst
```

- Dependências declaradas: `python`, `pyside6`, `python-requests`, `python-websockets`,
  `python-pillow`, `python-cryptography`, `yt-dlp`, `mpv`, `libx11`, `libxext`; opcionais:
  `noto-fonts-emoji`, `libva-mesa-driver`, `xdg-utils`.
- Instala `/usr/bin/liveview`, o pacote Python em `/usr/lib/python<versão>/site-packages/liveview`,
  `.desktop`, ícones hicolor (SVG + 128/256/512 PNG), metainfo AppStream e licença.
- Para reconstruir: `packaging/arch/build-package.sh`.
  `makepkg` usa `python -m build --wheel --no-isolation` e `python -m installer --destdir="$pkgdir"`
  (diretrizes de pacotes Python do Arch), com `check()` rodando `compileall`.

### AppImage universal (`dist/LiveView-0.8.12-x86_64.AppImage`)

```bash
chmod +x dist/LiveView-0.8.12-x86_64.AppImage
./dist/LiveView-0.8.12-x86_64.AppImage                 # ou: ./dist/... youtube:@mkbhd
```

- Autocontido (~222 MB, com o QtWebEngine da interface nova): **Python 3.12 portátil** (python-build-standalone, glibc 2.17),
  **PySide6-Essentials 6.9.3** (manylinux_2_28) + requests, websockets, Pillow, cryptography
  (manylinux_2_28), yt-dlp 2026.12.12 + yt-dlp-ejs, **mpv 0.42.0** com bibliotecas próprias
  (build anylinux do pkgforge-dev), **Deno 2.9.9** (runtime JS do yt-dlp) e bibliotecas auxiliares
  XCB (`libxcb-cursor`, `libxcb-icccm`, `libxcb-image`, `libxcb-keysyms`, `libxcb-render-util`,
  `libxcb-util` do Debian buster).
- Ficam de fora apenas as bibliotecas que precisam casar com o sistema: glibc, drivers de vídeo
  (GL/EGL/DRM/VA-API/Vulkan), X11/XWayland e servidor de áudio do host. Roda em distribuições com
  glibc ≥ 2.28 (Debian 10+, Ubuntu 20.04+, Fedora 30+). Se o FUSE2 não estiver instalado:
  `APPIMAGE_EXTRACT_AND_RUN=1 ./dist/LiveView-0.8.12-x86_64.AppImage --appimage-extract-and-run`.
- Reconstruir: `packaging/appimage/build.sh` (baixa/cacheia as fontes em `build/appimage/cache` e
  empacota com `appimagetool`; testa Python/PySide6/mpv/Deno embutidos).

### Windows 11 x64 (`dist/LiveView-Setup-0.8.12-x64.exe` e `dist/LiveView-0.8.12-windows-x64-portable.zip`)

- **Instalador Inno Setup** (instalação por usuário em `%LOCALAPPDATA%\Programs\LiveView`, sem
  exigir administrador; cria atalhos no Menu Iniciar e, opcionalmente, na Área de Trabalho) e
  **versão portátil `.zip`** (descompacte e rode `LiveView.exe`).
- PyInstaller `--onedir` com Python 3.12, PySide6-Essentials 6.9.3, requests/websockets/Pillow/
  cryptography, yt-dlp + yt-dlp-ejs, **libmpv-2.dll** (build shinchiro) e **deno.exe** 2.9.9.
- Sem assinatura Authenticode: o SmartScreen pode pedir “Mais informações → Executar assim mesmo”.
- Reconstruir: `packaging/windows/build.ps1` (PowerShell, requer 7z e Inno Setup; instala
  automaticamente as dependências Python via pip e roda o autoteste libmpv no executável gerado).

### macOS ARM64 (`dist/LiveView-0.8.12-macos-arm64.dmg`)

- `.app` gerado com PyInstaller + **libmpv** (Homebrew `mpv`, dependências embutidas via
  `dylibbundler` e caminhos reescritos para `@executable_path/../Frameworks/`) + **Deno** arm64.
- Assinatura **ad-hoc** (sem conta Apple Developer/notarização): no primeiro acesso use clique
  direito → **Abrir** ou `xattr -dr com.apple.quarantine /Applications/LiveView.app`.
- Reconstruir em um Mac Apple Silicon: `packaging/macos/build.sh` (Instala `mpv` e `dylibbundler`
  via Homebrew, gera o `.app`, re-assina e cria o `.dmg`; roda o autoteste libmpv antes do DMG).

### Atualizações automáticas (live update)

O LiveView consulta as releases do GitHub (`Marcio2AA/liveview`) em segundo plano e, quando há
uma versão mais nova, mostra um aviso no **canto superior esquerdo** com o botão **Atualizar**.
O menu de contas (avatar) também tem a opção **Buscar atualização**; quando já está atualizado,
o app informa que o LiveView está na última versão. Ao atualizar, o pacote é baixado conforme a
forma de instalação, instalado/substituído e a **nova versão é aberta automaticamente**:

- **Windows instalado:** baixa o `LiveView-Setup-…-x64.exe`, executa em modo silencioso após
  fechar o app, confere o código de saída do instalador e reabre a nova versão (em falha, relança a
  anterior); **Windows portátil:** baixa o `.zip`, troca a pasta portátil com backup/rollback
  (funciona inclusive com a pasta atual aberta e entre discos diferentes).
- **macOS ARM64:** baixa o `.dmg`, copia o novo `LiveView.app` (com backup/rollback e log) e reabre
  o app.
- **Diagnóstico:** no Windows e no macOS cada passo da atualização é registrado em `update.log`
  dentro da pasta de cache do LiveView (`%LOCALAPPDATA%\LiveView\cache\updates\update.log` no
  Windows; `~/Library/Caches/LiveView/updates/update.log` no macOS).
- **Linux AppImage:** baixa o novo AppImage, substitui o arquivo atual e relança.
- **Linux Arch (pacote do sistema):** baixa o `.pkg.tar.zst` e instala com `pkexec pacman -U`
  (ou `sudo -n`), depois relança.
- **Código-fonte / venv:** baixa o código da tag no GitHub, atualiza o pacote `liveview` e relança.

### GitHub Actions

- `CI`: em push para `main`, pull requests e manual — roda compilação, testes unitários e o
  autoteste libmpv no Linux.
- `Pacotes e Release`: em tags `v*` compila todas as plataformas em paralelo, roda os autotestes
  libmpv nos pacotes Windows/macOS, gera `SHA256SUMS.txt` e publica a release; em
  `workflow_dispatch` gera os artefatos sem publicar release (útil para testar uma plataforma).
- `Teste de live update (Windows)` (manual, `workflow_dispatch`): baixa os pacotes da última release,
  sobe um servidor local que anuncia uma versão `99.0.0` sintética e executa o live update de
  verdade no instalador e no portátil (incluindo o diretório atual dentro da pasta antiga),
  verificando troca de arquivos, relançamento e log.

## Limitações e notas

- No Linux o player embutido depende de X11/XWayland (`QT_QPA_PLATFORM=xcb`). No Windows/macOS o
  vídeo é renderizado em processo pelo libmpv com o render API por software (usa CPU; ótimo para
  janelas normais e multiview, sem depender de driver OpenGL), então telas 4K em tela cheia podem
  consumir mais CPU do que o backend GPU/X11.
- Até 4 players podem rodar ao mesmo tempo (um por tela): no Linux, até 4 processos mpv; no
  Windows/macOS, até 4 instâncias libmpv em processo.
- Os pacotes Windows/macOS foram validados no CI com carregamento do libmpv, renderização de
  vídeo local e APIs multiplataforma; o teste ao vivo com login e reprodução de Kick/Twitch/YouTube
  em cada sistema deve ser feito na sua máquina (o fluxo de login/APIs é o mesmo do Linux).
- No YouTube a primeira reprodução leva ~5–8 s em vídeos (uma única extração do yt-dlp; as URLs
  só valem após `available_at`) e ~2–4 s em lives. Trocas de qualidade/áudio usam um cache curto
  da extração e são quase instantâneas; depois de alguns minutos refazem a extração. URLs expiram
  (~6 h) e são ligadas ao IP; se falhar, recarregue.
- Emotes externos (7TV/BTTV/FFZ) são carregados das APIs públicas de cada plataforma (globais e
  do canal, em cache por 6 h). Emotes animados (GIF/WebP/APNG) tocam no chat; o seletor mostra o
  primeiro quadro de cada um e pagina abas com muitos emotes (use a busca para achar qualquer um).
- O histórico do chat da Kick carrega as 25 mensagens mais recentes por canal; o painel mantém até
  400 mensagens por chat em memória.
