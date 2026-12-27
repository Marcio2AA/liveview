# Interface nova: lista de conferência

Tudo o que o LiveView oferece hoje e a situação de cada função na interface nova (`liveview --nova-interface`).

**187 funções: 77 sim, 25 parcial, 85 não.**

| Área | sim | parcial | não | total |
|---|--:|--:|--:|--:|
| App e janela | 11 | 3 | 4 | 18 |
| Contas | 8 | 2 | 2 | 12 |
| Navegação Kick | 7 | 5 | 16 | 28 |
| Twitch | 7 | 1 | 8 | 16 |
| YouTube | 5 | 4 | 13 | 22 |
| Player | 16 | 1 | 7 | 24 |
| Várias telas | 8 | 1 | 2 | 11 |
| PiP | 0 | 0 | 6 | 6 |
| Chat | 11 | 6 | 10 | 27 |
| Emotes | 4 | 2 | 4 | 10 |
| Enquetes | 0 | 0 | 7 | 7 |
| Atualização | 0 | 0 | 6 | 6 |
| **Total** | **77** | **25** | **85** | **187** |

## Como usar

- `sim`: funciona igual ou equivalente. `parcial`: existe, e o texto diz o que falta. `não`: ainda não existe.
- Ao terminar uma função, troque a última coluna e refaça os totais. A interface nova só deve virar a padrão quando não restar `não` nem `parcial`, a não ser o que for dispensado de propósito.
- Os caminhos são relativos a `liveview/`. As linhas valem para o commit `f63542c`; se mudarem, procure pelo nome da função.
- A situação foi definida lendo o código das duas interfaces, não testando função por função na tela. `sim` ainda pede um teste de uso.

## App e janela

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Abrir canal ou vídeo pela linha de comando (`liveview xqc`, `twitch:nome`, `youtube:ID`, URL ou `--channel`) | `app.py:60`, `mainwindow.py:1162` | sim |
| `--version`, `--self-test` e `--self-test-update` | `app.py:69` | sim |
| Ctrl+C no terminal encerra o app de forma limpa | `app.py:166` | sim |
| Tamanho e posição da janela salvos (`geometry`) e corrigidos se a tela mudou | `mainwindow.py:264`, `mainwindow.py:280` | sim |
| Última plataforma usada salva (`last_platform`) | `mainwindow.py:322` | sim |
| Título da janela com o canal que está tocando | `mainwindow.py:517` | sim |
| Trocar de plataforma sem parar o vídeo | `mainwindow.py:335` | sim |
| Voltar à navegação com o vídeo tocando, e "Tocando agora" (nome, foto, nº de lives; clique volta ao player) | `mainwindow.py:791`, `sidebar.py:353` | parcial: o mini player no canto cobre isso, mas sem a foto do canal |
| Fechar todas as transmissões de uma vez | `sidebar.py:379` | não |
| Ocultar a barra lateral por botão, menu ou Ctrl+B, com a escolha salva (`sidebar_visible`) | `mainwindow.py:803`, `mainwindow.py:1212` | não: a interface nova não tem barra lateral; decidir se vale ocultar outra parte |
| Tela cheia (F, botão, clique duplo no vídeo), saída por Esc/F e volta ao tamanho anterior | `mainwindow.py:834`, `multiview.py:574` | sim |
| Avisos curtos na tela | `mainwindow.py:1227` | sim |
| Busca com botão de limpar o texto | `sidebar.py:301` | parcial: a busca existe; falta o botão de limpar |
| Atualizar a página atual | `workspace_kick.py:174` | sim |
| Atalhos não disparam enquanto a pessoa digita | `mainwindow.py:1217` | sim |
| Dica ao passar o mouse com título e detalhes do item | `cards.py:134` | parcial: mostra só o título |
| Páginas voltam com o conteúdo já carregado, sem buscar tudo de novo | `workspace_base.py:87` | não: cada volta recarrega a lista e perde a rolagem |
| Lista longa sem criar todos os cartões de uma vez (cartões só na área visível) | `cards.py:758` | não: a página desenha todos os cartões recebidos |

## Contas

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Conta separada para Kick, Twitch e YouTube, com a sessão salva | `config.py:135` | sim |
| Entrar pelo navegador da pessoa, com detecção automática da sessão | `auth.py:73` | sim |
| Orientação para cookies protegidos (Chrome, Safari, Keychain) | `auth.py:262` | sim |
| Escolher a conta ou o canal quando há mais de um | `auth.py:36` | sim |
| Trocar de conta ou canal sem sair antes | `mainwindow.py:1001` | não |
| Sair da conta | `mainwindow.py:1079` | sim |
| Ver e gerenciar as três contas no mesmo menu | `mainwindow.py:986` | não: só aparece a conta da plataforma aberta |
| Foto e nome da conta sempre visíveis | `sidebar.py:66`, `sidebar.py:431` | parcial: o nome só aparece na dica do botão Sair; falta a foto |
| Aviso "Sem conta conectada" com botão Conectar | `sidebar.py:446` | parcial: há o botão Entrar no topo; a faixa explicativa só existe no YouTube |
| Conferir as sessões salvas ao abrir o app | `mainwindow.py:1150` | sim |
| Renovar a sessão recusada antes de pedir novo login | `mainwindow.py:1088` | sim |
| Chats abertos se religam ao entrar ou sair da conta | `playerpage.py:180` | sim |

## Navegação Kick

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Explorar: lives em destaque | `workspace_kick.py:163` | sim |
| Escolher o idioma dos destaques (Português, English, Español) | `workspace_kick.py:168` | não: fixo em português |
| Status da lista com quantidade e hora da atualização | `workspace_kick.py:210` | não |
| Categorias: grade com capa, nome e espectadores | `workspace_kick.py:229`, `cards.py:1081` | não |
| Categorias: procurar pelo nome | `category_page.py:150` | não |
| Categorias: carregar mais ao rolar | `category_page.py:168` | não |
| Lives da categoria: carregar mais ao rolar | `category_page.py:363` | não |
| Lives da categoria: procurar por canal, título ou tag, com "Procurar em mais lives" | `category_page.py:191`, `category_page.py:366` | não |
| Lives da categoria: filtro de idioma | `category_page.py:194` | não |
| Lives da categoria: ordem (Mais espectadores, Recomendadas) | `workspace_kick.py:232` | não |
| Página Seguindo com todos os canais, ao vivo primeiro | `workspace_kick.py:248` | parcial: há uma fila horizontal na página inicial, sem título, categoria nem Nova tela |
| Lista de seguidos renovada sozinha (60 s e ao voltar para o app) | `mainwindow.py:104`, `mainwindow.py:587` | parcial: renova a cada 90 s; falta renovar ao voltar o foco |
| Canal seguido: tocar, abrir a página do canal ou abrir em nova tela pela lista | `sidebar.py:142`, `sidebar.py:149` | parcial: ao vivo só toca, offline só abre o canal; falta Nova tela |
| Canal que está tocando marcado na lista de seguidos | `sidebar.py:557` | não |
| Lista de seguidos: textos de "sem conta" e "não segue ninguém" | `mainwindow.py:579` | não: a área fica vazia, sem explicação |
| Lista de seguidos: erro com nova tentativa | `mainwindow.py:769` | sim |
| Buscar canais pelo nome, com seguidores e situação ao vivo | `workspace_kick.py:350` | sim |
| Limite de resultados da busca (60) | `workspace_kick.py:424` | parcial: mostra até 40 |
| Página do canal: foto, nome, seguidores, descrição | `workspace_kick.py:448` | sim |
| Selo de canal verificado | `workspace_kick.py:478`, `cards.py:494` | não |
| Live do canal: Assistir e abrir em outra tela | `workspace_kick.py:499`, `workspace_kick.py:504` | sim |
| Detalhes da live: início, idioma e tags | `workspace_kick.py:709` | não |
| Aba Sobre: regras do chat e redes sociais | `workspace_kick.py:735`, `workspace_kick.py:748` | não |
| Gravações (VODs) do canal | `workspace_kick.py:763` | sim |
| Aviso quando os VODs falham ao carregar | `workspace_kick.py:779` | parcial: o erro aparece como "Nenhum vídeo publicado" |
| Seguir e deixar de seguir na página do canal | `workspace_kick.py:813` | sim |
| Sem conta, o botão Seguir leva ao login | `workspace_kick.py:818` | não: o botão não aparece sem conta |
| Quando a Kick bloqueia, seguir pelo navegador e confirmar sozinho no app | `workspace_kick.py:841`, `workspace_base.py:127` | não: mostra só o erro |

## Twitch

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Explorar: lives em destaque | `workspace_twitch.py:118` | sim |
| Status da lista com quantidade e hora da atualização | `workspace_twitch.py:158` | não |
| Categorias: grade, busca pelo nome e carregar mais ao rolar | `workspace_twitch.py:177`, `category_page.py:145` | não |
| Lives da categoria: busca, idioma e carregar mais | `category_page.py:172` | não |
| Lives da categoria: ordem (Mais, Menos espectadores, Mais recentes) | `workspace_twitch.py:181` | não |
| Página Seguindo com todos os canais, ao vivo primeiro | `workspace_twitch.py:199` | parcial: fila horizontal na página inicial, sem título, categoria nem Nova tela |
| Buscar canais pelo nome | `workspace_twitch.py:296` | sim |
| Página do canal: foto, nome, seguidores, descrição | `workspace_twitch.py:385` | sim |
| Selo de parceiro/verificado | `workspace_twitch.py:416` | não |
| Live do canal: Assistir e abrir em outra tela | `workspace_twitch.py:435`, `workspace_twitch.py:440` | sim |
| Aba Sobre: data de criação e parceria | `workspace_twitch.py:643` | não |
| Gravações (VODs) do canal | `workspace_twitch.py:653` | sim |
| Seguir e deixar de seguir na página do canal | `workspace_twitch.py:695` | sim |
| Quando a Twitch bloqueia, seguir pelo navegador e confirmar sozinho no app | `workspace_twitch.py:724`, `workspace_base.py:142` | não: mostra só o erro |
| Desvio de anúncios da live | `adblock.py:1` | sim |
| Escudo no vídeo enquanto um anúncio é desviado | `overlays.py:53`, `overlays.py:218` | não |

## YouTube

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Início com recomendações da conta | `workspace_youtube.py:176`, `workspace_youtube.py:347` | sim |
| Assuntos do Início (Tudo, Ao vivo, Música…) | `workspace_youtube.py:239`, `workspace_youtube.py:312` | não |
| Prateleira de Shorts no Início | `workspace_youtube.py:215`, `cards.py:919` | não |
| Inscrições: vídeos e lives recentes dos canais | `workspace_youtube.py:404` | parcial: a fila mostra um item por canal; faltam os vídeos recentes |
| Inscrições renovadas sozinhas e quando uma live começa ou termina | `workspace_youtube.py:420`, `workspace_youtube.py:433` | parcial: só a renovação a cada 90 s |
| Histórico da conta, com Shorts | `workspace_youtube.py:497` | não |
| Registrar no histórico do YouTube o que foi assistido | `workspace_youtube.py:1596`, `workspace_youtube.py:1655` | não: assistir pela interface nova não entra no histórico |
| Página Assistir mais tarde | `workspace_youtube.py:591` | não |
| Salvar e remover de Assistir mais tarde (cartão e página do vídeo) | `workspace_youtube.py:693`, `cards.py:239` | não |
| Buscar canais e vídeos | `workspace_youtube.py:751` | sim |
| Filtro Só ao vivo na busca | `workspace_youtube.py:766` | não |
| Página do canal: foto, inscritos, descrição | `workspace_youtube.py:865` | sim |
| Abas do canal (Vídeos, Ao Vivo, Sobre) com contagem | `workspace_youtube.py:914`, `workspace_youtube.py:957` | parcial: só a lista de vídeos; a aba Ao Vivo do canal nem é buscada |
| Botão Assistir do canal: live no ar ou vídeo mais recente | `workspace_youtube.py:1060` | parcial: a live só aparece se vier na lista de vídeos; falta buscar a aba Ao Vivo e o botão para o vídeo mais recente |
| Inscrever-se e cancelar na página do canal | `workspace_youtube.py:902`, `workspace_youtube.py:1072` | não: o código existe, mas o botão não aparece: `get_channel` não informa a inscrição; é preciso consultar os detalhes de um vídeo do canal |
| Página do vídeo com descrição e dados | `workspace_youtube.py:1120` | não |
| Próximos vídeos | `workspace_youtube.py:1191`, `workspace_youtube.py:1268` | não |
| Gostei e Não gostei na página do vídeo, com contagem | `workspace_youtube.py:1168`, `workspace_youtube.py:1445` | não |
| Colar link de vídeo e abrir direto | `workspace_youtube.py:1715` | sim |
| Comentários do vídeo no lugar do chat, com envio | `platforms/youtube.py:3146` | sim |
| Data e curtidas de cada comentário | `chat_utils.py:389`, `platforms/youtube.py:3236` | não |
| Texto "comentários desativados", "nenhum comentário" ou motivo da falha | `chat.py:745`, `platforms/youtube.py:3258` | não: o painel fica vazio |

## Player

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Pausar e reproduzir (botão, espaço) | `multiview.py:597`, `multiview.py:1460` | sim |
| Rever do início pelo botão | `multiview.py:601` | sim |
| Rever do início pela tecla R | `multiview.py:1463` | não |
| Barra de tempo e pular 10 s com ←/→ | `multiview.py:1395`, `multiview.py:1481` | sim |
| Mudo (botão, M) e volume (barra, ↑/↓) | `multiview.py:606`, `multiview.py:1487` | sim |
| Qualidade, até 2160p e só áudio | `multiview.py:651` | sim |
| Velocidade | `multiview.py:657` | sim |
| Faixa de áudio e dublagem | `multiview.py:666` | sim |
| Dados da mídia ao vivo no topo: foto, nome, título, categoria | `playerpage.py:497` | parcial: falta a foto do canal |
| Espectadores da live no player | `playerpage.py:516` | não |
| Abrir a página do canal | `playerpage.py:428` | sim |
| Copiar o link da live ou do vídeo | `playerpage.py:604` | sim |
| Aviso quando o item não tem link para copiar | `playerpage.py:610` | não: diz "Link copiado" mesmo sem link |
| Inscrever-se direto no player (YouTube) | `playerpage.py:620` | não |
| Gostei e Não gostei sobre o vídeo do YouTube | `overlays.py:302` | não |
| Estatísticas da tela (botão, N) | `statspopup.py:142`, `mainwindow.py:815` | não |
| Auto-ocultar a barra em janela, com a escolha salva (`controls_autohide`) | `multiview.py:1522` | não: a barra só some em tela cheia |
| Barra some sozinha em tela cheia | `multiview.py:1561` | sim |
| Mostrar e ocultar o chat (botão, C) | `multiview.py:673` | sim |
| Mensagens de carregando, erro, fim da live e vídeo concluído na tela | `multiview.py:344`, `multiview.py:365` | sim |
| Recarregar a tela que falhou | `multiview.py:1003` | sim |
| Live que saiu do ar é detectada e fechada sozinha | `playerpage.py:311` | sim |
| Player de tela fechada é encerrado para liberar memória | `multiview.py:285` | sim |
| Fechar a tela | `multiview.py:700` | sim |

## Várias telas

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Até 4 telas, de plataformas diferentes | `multiview.py:915` | sim |
| Aviso ao tentar abrir a quinta tela | `multiview.py:923` | sim |
| Mesma transmissão não abre duas vezes: seleciona a que já existe | `multiview.py:884` | sim |
| Selecionar por clique ou teclas 1–4 | `multiview.py:779`, `multiview.py:1451` | sim |
| Borda na tela selecionada | `multiview.py:192` | sim |
| Som só da tela selecionada | `multiview.py:797` | sim |
| Grade e destaque | `multiview.py:1086` | sim |
| Abrir em outra tela pelos cartões, busca e canal | `cards.py:233` | sim |
| Título de cada tela ao passar o mouse | `overlays.py:669` | não |
| Um chat por tela, com abas para trocar | `chathub.py:102` | parcial: o chat muda junto com a tela; faltam as abas |
| Fechar só o chat e deixar a tela tocando | `chathub.py:71` | não |

## PiP

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Abrir o vídeo em janela flutuante (botão, P) | `multiview.py:812`, `pip.py:72` | não |
| Controles da janela: pausar, mudo, voltar, fechar | `pip.py:116` | não |
| Arrastar e redimensionar em 16:9 | `pip.py:249` | não |
| Posição salva (`pip_geometry`) e corrigida se o monitor mudou | `pip.py:57`, `pip.py:173` | não |
| Atalhos na janela: espaço, M, P, Esc | `pip.py:285` | não |
| Voltar do PiP traz o app para a frente | `mainwindow.py:409` | não |

## Chat

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Histórico e mensagens em tempo real | `chat.py:725`, `chat.py:754` | sim |
| Hora de cada mensagem | `chat_utils.py:349` | não: o Python já envia a hora; a página não mostra |
| Respostas com a mensagem original | `chat_utils.py:351` | sim |
| Destaques (mensagens pagas, avisos) com selo | `chat_utils.py:376` | sim |
| Mensagem fixada | `chat.py:832` | parcial: falta o botão para esconder |
| Mensagens apagadas e chat limpo pelo moderador | `chat.py:814`, `chat.py:824` | parcial: limpa a lista; falta o aviso "O chat foi limpo" |
| Avisos do chat com cor conforme o tipo | `chat.py:839` | parcial: o texto aparece, sem diferença de cor |
| Links clicáveis | `chat.py:128` | sim |
| Rolagem para ao ler mensagens antigas | `chat.py:1306` | sim |
| Botão com o número de mensagens novas | `chat.py:1254` | parcial: há "Ver as mais novas", sem o número |
| Quantidade guardada (400 mensagens; 80 em segundo plano) | `chat.py:57`, `chat.py:58` | parcial: 250 em todos os chats |
| Situação da conexão | `chat.py:705` | sim |
| Regras do chat no cabeçalho (seguidores, inscritos, lento) | `chat.py:617` | não |
| Texto quando não há mensagens ainda | `chat.py:743` | não |
| Enviar com Enter | `chat.py:294` | sim |
| Shift+Enter quebra linha | `chat.py:295` | não: o campo tem uma linha só |
| Mensagem longa dividida em partes | `chat.py:1399`, `chat_utils.py:472` | sim |
| Intervalo entre as partes e uma parte por vez | `chat.py:59`, `chat.py:1418` | não: envia todas juntas; a plataforma pode recusar ou trocar a ordem |
| Contador de caracteres e aviso de quantas partes serão enviadas | `chat.py:1366` | não |
| Botão Enviar com progresso | `chat.py:524`, `chat.py:1391` | não: só pelo Enter |
| Mensagem aparece como pendente até a confirmação | `chat.py:1637` | sim |
| Aviso de envio lento (3 s) e cancelamento sem resposta (60 s) | `chat.py:1438`, `chat.py:1451` | não: sem resposta, fica pendente para sempre |
| Texto que falhou volta para o campo | `chat.py:1557` | parcial: a falha aparece na mensagem; o texto não volta |
| Entrar na conta pelo chat | `chat.py:517` | sim |
| Largura do chat ajustável arrastando (300–460 px) | `playerpage.py:380`, `playerpage.py:482` | não: largura fixa |
| Chat novo reaparece se estava oculto | `playerpage.py:306` | não |
| Fim da live encerra o chat e a tela | `chat.py:892`, `playerpage.py:247` | sim |

## Emotes

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Emotes da plataforma nas mensagens | `chat_utils.py:149` | sim |
| Emotes 7TV, BTTV e FFZ nas mensagens | `emote_providers.py:309` | sim |
| Emotes animados | `chat.py:1080` | sim |
| Animação para quando o app perde o foco | `chat.py:1097` | não: a página anima sempre |
| Seletor de emotes | `emotes.py:267` | sim |
| Abas por origem, com contagem | `emotes.py:361` | parcial: as seções aparecem em sequência, sem abas |
| Buscar emote pelo nome | `emotes.py:389` | não |
| Emojis Unicode no seletor | `emotes.py:68` | não |
| Mostrar mais quando a lista é longa | `emotes.py:485` | não: corta em 240 por seção |
| Inserir o emote na posição do cursor | `chat.py:1349` | parcial: sempre entra no fim do texto |

## Enquetes

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Mostrar a enquete da live do YouTube, com autor, votos e opções | `poll_widget.py:214`, `chat.py:906` | não |
| Aviso de nova enquete no chat | `chat.py:936` | não |
| Votar, com marcação imediata e desfeita se falhar | `chat.py:944`, `chat.py:974` | não |
| Porcentagens e resultado final | `poll_widget.py:361` | não |
| "Entrar para votar" sem conta | `poll_widget.py:292` | não |
| "Tentar de novo" quando o voto falha | `poll_widget.py:286` | não |
| Ocultar a enquete | `poll_widget.py:250` | não |

## Atualização

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Procurar versão nova ao abrir | `mainwindow.py:113`, `updater.py:164` | não |
| Aviso de versão nova, que pode ser dispensado | `updatebanner.py:11`, `mainwindow.py:877` | não |
| "Buscar atualização" no menu | `mainwindow.py:1020` | não |
| Baixar com progresso e conferência do arquivo | `mainwindow.py:915`, `updater.py:294` | não |
| "Tentar novamente" quando falha | `updatebanner.py:102` | não |
| Instalar e reabrir na versão nova | `mainwindow.py:957`, `mainwindow.py:970` | não |

## O que a interface nova já tem a mais

- Volume salvo entre uma sessão e outra (`volume`). Hoje o app sempre abre em 100.
- Janela maximizada também é lembrada (`maximized`).
- Colar link de canal da Kick e da Twitch na busca.
- Mini player com o vídeo tocando durante a navegação.

## Ordem sugerida

Os blocos vão do que causa perda de dados ou de função ao que é acabamento. Cada bloco pode ser entregue sozinho.

### 1. Correções no que já existe

Histórico do YouTube, envio do chat (uma parte por vez, prazo de resposta, texto devolvido, Shift+Enter), hora das mensagens, texto de comentários vazios ou desativados, botão Inscrever-se do canal do YouTube, aviso quando não há link para copiar, erro ao carregar VODs e tecla R.

- **Reaproveita:** os sinais `playbackProgress`, `slotClosedByUser` e `slotVideoFinished` do `MultiViewWidget`; `record_playback_start` do cliente do YouTube; `split_message` e `plan_chunks`; a hora, que `nova/conversa.py` já envia.
- **Preso a Widgets:** a fila de envio (`ChatPanel`) e o registro do histórico (`YouTubeWorkspace`). A lógica precisa ir para uma classe sem tela.

### 2. Atualização e contas

Aviso de versão nova, buscar, baixar, reiniciar; menu com as três contas, foto e troca de conta.

- **Reaproveita:** `updater.py` inteiro (não depende de tela) e `LoginDialog`, que já abre na interface nova.
- **Preso a Widgets:** `UpdateBanner` e o fluxo de atualização em `mainwindow.py:883-985`.
- Deve ficar pronto antes de a interface nova virar a padrão: sem isso, quem usar só ela não recebe versões novas.

### 3. Navegação da Kick e da Twitch

Categorias com filtros e rolagem infinita, idioma dos destaques, página Seguindo, seguir pelo navegador, detalhes da live, aba Sobre e selo de verificado.

- **Reaproveita:** `get_categories` e `get_category_streams` da Kick, `category_streams` da Twitch, os conversores `live_item_from_*` e a comparação de texto de `category_page.py:59-75`.
- **Preso a Widgets:** paginação, retirada de repetidos e espera do clique no navegador (`workspace_base.py:127-195`).
- Antes, vale guardar o conteúdo e a rolagem das páginas ao voltar.

### 4. YouTube completo

Inscrições em lista, Histórico, Assistir mais tarde, assuntos do Início, Shorts, Só ao vivo, abas do canal e página do vídeo com Gostei, inscrição e próximos vídeos.

- **Reaproveita:** `home_bundle` (já traz mais do que a página mostra), `home_chip`, `subscriptions_feed`, `history_feed`, `watch_later`, `search_live`, `video_details`, `set_rating` e `set_subscription`.
- **Preso a Widgets:** o estado imediato dos botões e a sincronia entre player, vídeo e canal.

### 5. Chat, emotes e enquetes

Enquetes, abas de chat, contador, regras do canal, número de mensagens novas, largura ajustável, busca e abas de emotes, Unicode e pausa das animações.

- **Reaproveita:** `polls.py`, os sinais `pollUpdated` e `voteFinished`, o método `vote`, `unicode_emotes` e as seções já normalizadas de `emotes.py`.
- **Preso a Widgets:** `PollCard`, `ChatHub` e `EmotesPanel`. A regra de voto (marcar, confirmar, desfazer) está dentro de `ChatPanel` e precisa sair de lá.

### 6. Player e PiP

PiP, estatísticas, inscrição e Gostei no player, espectadores, escudo de anúncio, título de cada tela, auto-ocultar a barra e fechar todas.

- **Reaproveita:** `PipWindow` e `toggle_pip`, que já fazem parte do `MultiViewWidget`: falta ligar o botão, a tecla P e a volta para o app. `close_all` também já existe.
- **Preso a Widgets:** o escudo, o título e o Gostei são janelas sobre o vídeo (`overlays.py`) e esperam um `PlayerController`. A página HTML não consegue desenhar por cima do vídeo nativo; ou essas janelas continuam em Widgets, ou a informação vai para a barra e para o painel.
- As estatísticas misturam coleta e tela em `statspopup.py`: separar a coleta e mostrar no painel.

### 7. Acabamento

Dicas ao passar o mouse, status com contagem e hora, canal ativo marcado, limpar a busca, textos de lista vazia e desenho só dos cartões visíveis.

## Decidir antes

- Ctrl+B: a interface nova não tem barra lateral. Dispensar, ou usar o atalho para outra coisa?
- Seguindo e Inscrições: página própria, fila horizontal ou as duas?
- Gostei, título e escudo: continuar em janelas sobre o vídeo ou ir para a barra?
