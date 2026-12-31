# Interface nova: lista de conferência

Tudo o que o LiveView oferece hoje e a situação de cada função na interface nova (a única desde a 0.8.29).

**208 funções: 208 sim, 0 parcial, 0 não.**

| Área | sim | parcial | não | total |
|---|--:|--:|--:|--:|
| App e janela | 19 | 0 | 0 | 19 |
| Contas | 12 | 0 | 0 | 12 |
| Navegação Kick | 28 | 0 | 0 | 28 |
| Twitch | 16 | 0 | 0 | 16 |
| YouTube | 22 | 0 | 0 | 22 |
| YouTube Music | 20 | 0 | 0 | 20 |
| Player | 24 | 0 | 0 | 24 |
| Várias telas | 11 | 0 | 0 | 11 |
| PiP | 6 | 0 | 0 | 6 |
| Chat | 27 | 0 | 0 | 27 |
| Emotes | 10 | 0 | 0 | 10 |
| Enquetes | 7 | 0 | 0 | 7 |
| Atualização | 6 | 0 | 0 | 6 |
| **Total** | **208** | **0** | **0** | **208** |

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
| Voltar à navegação com o vídeo tocando, e "Tocando agora" (nome, foto, nº de lives; clique volta ao player) | `mainwindow.py:791`, `sidebar.py:353` | sim |
| Fechar todas as transmissões de uma vez | `sidebar.py:379` | sim |
| Ocultar a barra lateral por botão, menu ou Ctrl+B, com a escolha salva (`sidebar_visible`) | `mainwindow.py:803`, `mainwindow.py:1212` | sim: Ctrl+B ou Ajustes ocultam a barra do topo no player, com a escolha salva (`nova_sem_topo`) |
| Tela cheia (F, botão, clique duplo no vídeo), saída por Esc/F e volta ao tamanho anterior | `mainwindow.py:834`, `multiview.py:574` | sim |
| Avisos curtos na tela | `mainwindow.py:1227` | sim |
| "Relatar problema" no menu e aviso quando o app encontra uma falha; a pessoa confere o texto e envia ao servidor do projeto, sem conta | `relatorio.py` | sim |
| Busca com botão de limpar o texto | `sidebar.py:301` | sim |
| Atualizar a página atual | `workspace_kick.py:174` | sim |
| Atalhos não disparam enquanto a pessoa digita | `mainwindow.py:1217` | sim |
| Dica ao passar o mouse com título e detalhes do item | `cards.py:134` | sim |
| Páginas voltam com o conteúdo já carregado, sem buscar tudo de novo | `workspace_base.py:87` | sim |
| Lista longa sem criar todos os cartões de uma vez (cartões só na área visível) | `cards.py:758` | sim: o motor web só monta os cartões perto da área visível |

## Contas

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Conta separada para Kick, Twitch e YouTube, com a sessão salva | `config.py:135` | sim |
| Entrar pelo navegador da pessoa, com detecção automática da sessão | `auth.py:73` | sim |
| Orientação para cookies protegidos (Chrome, Safari, Keychain) | `auth.py:262` | sim |
| Escolher a conta ou o canal quando há mais de um | `auth.py:36` | sim |
| Trocar de conta ou canal sem sair antes | `mainwindow.py:1001` | sim |
| Sair da conta | `mainwindow.py:1079` | sim |
| Ver e gerenciar as três contas no mesmo menu | `mainwindow.py:986` | sim |
| Foto e nome da conta sempre visíveis | `sidebar.py:66`, `sidebar.py:431` | sim |
| Aviso "Sem conta conectada" com botão Conectar | `sidebar.py:446` | sim |
| Conferir as sessões salvas ao abrir o app | `mainwindow.py:1150` | sim |
| Renovar a sessão recusada antes de pedir novo login | `mainwindow.py:1088` | sim |
| Chats abertos se religam ao entrar ou sair da conta | `playerpage.py:180` | sim |

## Navegação Kick

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Explorar: lives em destaque | `workspace_kick.py:163` | sim |
| Escolher o idioma dos destaques (Português, English, Español) | `workspace_kick.py:168` | sim |
| Status da lista com quantidade e hora da atualização | `workspace_kick.py:210` | sim |
| Categorias: grade com capa, nome e espectadores | `workspace_kick.py:229`, `cards.py:1081` | sim |
| Categorias: procurar pelo nome | `category_page.py:150` | sim |
| Categorias: carregar mais ao rolar | `category_page.py:168` | sim |
| Lives da categoria: carregar mais ao rolar | `category_page.py:363` | sim |
| Lives da categoria: procurar por canal, título ou tag, com "Procurar em mais lives" | `category_page.py:191`, `category_page.py:366` | sim |
| Lives da categoria: filtro de idioma | `category_page.py:194` | sim |
| Lives da categoria: ordem (Mais espectadores, Recomendadas) | `workspace_kick.py:232` | sim |
| Página Seguindo com todos os canais, ao vivo primeiro | `workspace_kick.py:248` | sim |
| Lista de seguidos renovada sozinha (60 s e ao voltar para o app) | `mainwindow.py:104`, `mainwindow.py:587` | sim |
| Canal seguido: tocar, abrir a página do canal ou abrir em nova tela pela lista | `sidebar.py:142`, `sidebar.py:149` | sim |
| Canal que está tocando marcado na lista de seguidos | `sidebar.py:557` | sim |
| Lista de seguidos: textos de "sem conta" e "não segue ninguém" | `mainwindow.py:579` | sim |
| Lista de seguidos: erro com nova tentativa | `mainwindow.py:769` | sim |
| Buscar canais pelo nome, com seguidores e situação ao vivo | `workspace_kick.py:350` | sim |
| Limite de resultados da busca (60) | `workspace_kick.py:424` | sim |
| Página do canal: foto, nome, seguidores, descrição | `workspace_kick.py:448` | sim |
| Selo de canal verificado | `workspace_kick.py:478`, `cards.py:494` | sim |
| Live do canal: Assistir e abrir em outra tela | `workspace_kick.py:499`, `workspace_kick.py:504` | sim |
| Detalhes da live: início, idioma e tags | `workspace_kick.py:709` | sim |
| Aba Sobre: regras do chat e redes sociais | `workspace_kick.py:735`, `workspace_kick.py:748` | sim |
| Gravações (VODs) do canal | `workspace_kick.py:763` | sim |
| Aviso quando os VODs falham ao carregar | `workspace_kick.py:779` | sim |
| Seguir e deixar de seguir na página do canal | `workspace_kick.py:813` | sim |
| Sem conta, o botão Seguir leva ao login | `workspace_kick.py:818` | sim |
| Quando a Kick bloqueia, seguir pelo navegador e confirmar sozinho no app | `workspace_kick.py:841`, `workspace_base.py:127` | sim |

## Twitch

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Explorar: lives em destaque | `workspace_twitch.py:118` | sim |
| Status da lista com quantidade e hora da atualização | `workspace_twitch.py:158` | sim |
| Categorias: grade, busca pelo nome e carregar mais ao rolar | `workspace_twitch.py:177`, `category_page.py:145` | sim |
| Lives da categoria: busca, idioma e carregar mais | `category_page.py:172` | sim |
| Lives da categoria: ordem (Mais, Menos espectadores, Mais recentes) | `workspace_twitch.py:181` | sim |
| Página Seguindo com todos os canais, ao vivo primeiro | `workspace_twitch.py:199` | sim |
| Buscar canais pelo nome | `workspace_twitch.py:296` | sim |
| Página do canal: foto, nome, seguidores, descrição | `workspace_twitch.py:385` | sim |
| Selo de parceiro/verificado | `workspace_twitch.py:416` | sim |
| Live do canal: Assistir e abrir em outra tela | `workspace_twitch.py:435`, `workspace_twitch.py:440` | sim |
| Aba Sobre: data de criação e parceria | `workspace_twitch.py:643` | sim |
| Gravações (VODs) do canal | `workspace_twitch.py:653` | sim |
| Seguir e deixar de seguir na página do canal | `workspace_twitch.py:695` | sim |
| Quando a Twitch bloqueia, seguir pelo navegador e confirmar sozinho no app | `workspace_twitch.py:724`, `workspace_base.py:142` | sim |
| Desvio de anúncios da live | `adblock.py:1` | sim |
| Escudo no vídeo enquanto um anúncio é desviado | `overlays.py:53`, `overlays.py:218` | sim |

## YouTube

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Início com recomendações da conta | `workspace_youtube.py:176`, `workspace_youtube.py:347` | sim |
| Assuntos do Início (Tudo, Ao vivo, Música…) | `workspace_youtube.py:239`, `workspace_youtube.py:312` | sim |
| Prateleira de Shorts no Início | `workspace_youtube.py:215`, `cards.py:919` | sim |
| Inscrições: vídeos e lives recentes dos canais | `workspace_youtube.py:404` | sim |
| Inscrições renovadas sozinhas e quando uma live começa ou termina | `workspace_youtube.py:420`, `workspace_youtube.py:433` | sim |
| Histórico da conta, com Shorts | `workspace_youtube.py:497` | sim |
| Registrar no histórico do YouTube o que foi assistido | `workspace_youtube.py:1596`, `workspace_youtube.py:1655` | sim |
| Página Assistir mais tarde | `workspace_youtube.py:591` | sim |
| Salvar e remover de Assistir mais tarde (cartão e página do vídeo) | `workspace_youtube.py:693`, `cards.py:239` | sim |
| Buscar canais e vídeos | `workspace_youtube.py:751` | sim |
| Filtro Só ao vivo na busca | `workspace_youtube.py:766` | sim |
| Página do canal: foto, inscritos, descrição | `workspace_youtube.py:865` | sim |
| Abas do canal (Vídeos, Ao Vivo, Sobre) com contagem | `workspace_youtube.py:914`, `workspace_youtube.py:957` | sim |
| Botão Assistir do canal: live no ar ou vídeo mais recente | `workspace_youtube.py:1060` | sim |
| Inscrever-se e cancelar na página do canal | `workspace_youtube.py:902`, `workspace_youtube.py:1072` | sim |
| Página do vídeo com descrição e dados | `workspace_youtube.py:1120` | sim |
| Próximos vídeos | `workspace_youtube.py:1191`, `workspace_youtube.py:1268` | sim |
| Gostei e Não gostei na página do vídeo, com contagem | `workspace_youtube.py:1168`, `workspace_youtube.py:1445` | sim |
| Colar link de vídeo e abrir direto | `workspace_youtube.py:1715` | sim |
| Comentários do vídeo no lugar do chat, com envio | `platforms/youtube.py:3146` | sim |
| Data e curtidas de cada comentário | `chat_utils.py:389`, `platforms/youtube.py:3236` | sim |
| Texto "comentários desativados", "nenhum comentário" ou motivo da falha | `chat.py:745`, `platforms/youtube.py:3258` | sim |

## YouTube Music

Com uma conta real foram conferidos Gostei, criar playlist e adicionar músicas, além da leitura da Biblioteca e do Histórico; as outras ações de conta só foram testadas com respostas simuladas.

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Seção "YouTube Music" na aba YouTube; a última usada volta ao abrir o app | `nova/ponte.py`, `nova/pagina/musica.js` | sim |
| Início com assuntos, carregando mais ao rolar | `platforms/ytmusic.py` | sim |
| Explorar: lançamentos, momentos e gêneros, podcasts | `platforms/ytmusic.py` | sim |
| Paradas com escolha do país | `platforms/ytmusic.py` | sim |
| Busca com sugestões, 9 filtros e links colados | `nova/pagina/musica.js` | sim |
| Páginas de artista, álbum, playlist e podcast | `nova/pagina/musica.js` | sim |
| Biblioteca: playlists, músicas, álbuns, artistas, inscrições e podcasts | `platforms/ytmusic.py` | sim |
| Histórico, com registro do que toca e remoção de itens | `nova/musica.py` | sim |
| Tocar, pausar, próxima, anterior, posição, volume e sem som | `nova/musica.py` | sim |
| Fila: tocar a seguir, adicionar, mover, tirar e salvar como playlist | `nova/musica.py` | sim |
| Aleatório e repetir (fila ou música) | `nova/musica.py` | sim |
| Rádio e músicas parecidas no fim da fila | `nova/musica.py` | sim |
| Letra acompanhando a música | `platforms/ytmusic.py` | sim |
| Relacionados | `nova/pagina/musica.js` | sim |
| Velocidade, qualidade do som e temporizador | `nova/musica.py` | sim |
| Ver o clipe no player de vídeo | `nova/musica.py` | sim |
| Gostei, Não gostei, salvar na biblioteca e inscrição no artista | `nova/musica.py` | sim |
| Criar, editar e apagar playlist; adicionar, tirar e mover músicas | `nova/musica.py` | sim |
| Um som de cada vez: a live fica muda e o vídeo gravado pausa | `nova/ponte.py` | sim |
| Opção de tocar a música junto com lives e vídeos | `nova/ponte.py`, `nova/musica.py` | sim |
| Teclado e teclas de mídia | `nova/janela.py`, `nova/pagina/musica.js` | sim |

## Player

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Pausar e reproduzir (botão, espaço) | `multiview.py:597`, `multiview.py:1460` | sim |
| Rever do início pelo botão | `multiview.py:601` | sim |
| Rever do início pela tecla R | `multiview.py:1463` | sim |
| Barra de tempo e pular 10 s com ←/→ | `multiview.py:1395`, `multiview.py:1481` | sim |
| Mudo (botão, M) e volume (barra, ↑/↓) | `multiview.py:606`, `multiview.py:1487` | sim |
| Qualidade, até 2160p e só áudio | `multiview.py:651` | sim |
| Velocidade | `multiview.py:657` | sim |
| Faixa de áudio e dublagem | `multiview.py:666` | sim |
| Dados da mídia ao vivo no topo: foto, nome, título, categoria | `playerpage.py:497` | sim |
| Espectadores da live no player | `playerpage.py:516` | sim |
| Abrir a página do canal | `playerpage.py:428` | sim |
| Copiar o link da live ou do vídeo | `playerpage.py:604` | sim |
| Aviso quando o item não tem link para copiar | `playerpage.py:610` | sim |
| Inscrever-se direto no player (YouTube) | `playerpage.py:620` | sim |
| Gostei e Não gostei sobre o vídeo do YouTube | `overlays.py:302` | sim |
| Estatísticas da tela (botão, N) | `statspopup.py:142`, `mainwindow.py:815` | sim |
| Auto-ocultar a barra em janela, com a escolha salva (`controls_autohide`) | `multiview.py:1522` | sim: em Ajustes, com a mesma escolha salva |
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
| Título de cada tela ao passar o mouse | `overlays.py:669` | sim |
| Um chat por tela, com abas para trocar | `chathub.py:102` | sim |
| Fechar só o chat e deixar a tela tocando | `chathub.py:71` | sim |

## PiP

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Abrir o vídeo em janela flutuante (botão, P) | `multiview.py:812`, `pip.py:72` | sim |
| Controles da janela: pausar, mudo, voltar, fechar | `pip.py:116` | sim |
| Arrastar e redimensionar em 16:9 | `pip.py:249` | sim |
| Posição salva (`pip_geometry`) e corrigida se o monitor mudou | `pip.py:57`, `pip.py:173` | sim |
| Atalhos na janela: espaço, M, P, Esc | `pip.py:285` | sim |
| Voltar do PiP traz o app para a frente | `mainwindow.py:409` | sim |

## Chat

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Histórico e mensagens em tempo real | `chat.py:725`, `chat.py:754` | sim |
| Hora de cada mensagem | `chat_utils.py:349` | sim |
| Respostas com a mensagem original | `chat_utils.py:351` | sim |
| Destaques (mensagens pagas, avisos) com selo | `chat_utils.py:376` | sim |
| Mensagem fixada | `chat.py:832` | sim |
| Mensagens apagadas e chat limpo pelo moderador | `chat.py:814`, `chat.py:824` | sim |
| Avisos do chat com cor conforme o tipo | `chat.py:839` | sim |
| Links clicáveis | `chat.py:128` | sim |
| Rolagem para ao ler mensagens antigas | `chat.py:1306` | sim |
| Botão com o número de mensagens novas | `chat.py:1254` | sim |
| Quantidade guardada (400 mensagens; 80 em segundo plano) | `chat.py:57`, `chat.py:58` | sim |
| Situação da conexão | `chat.py:705` | sim |
| Regras do chat no cabeçalho (seguidores, inscritos, lento) | `chat.py:617` | sim |
| Texto quando não há mensagens ainda | `chat.py:743` | sim |
| Enviar com Enter | `chat.py:294` | sim |
| Shift+Enter quebra linha | `chat.py:295` | sim |
| Mensagem longa dividida em partes | `chat.py:1399`, `chat_utils.py:472` | sim |
| Intervalo entre as partes e uma parte por vez | `chat.py:59`, `chat.py:1418` | sim |
| Contador de caracteres e aviso de quantas partes serão enviadas | `chat.py:1366` | sim |
| Botão Enviar com progresso | `chat.py:524`, `chat.py:1391` | sim |
| Mensagem aparece como pendente até a confirmação | `chat.py:1637` | sim |
| Aviso de envio lento (3 s) e cancelamento sem resposta (60 s) | `chat.py:1438`, `chat.py:1451` | sim |
| Texto que falhou volta para o campo | `chat.py:1557` | sim |
| Entrar na conta pelo chat | `chat.py:517` | sim |
| Largura do chat ajustável arrastando (300–460 px) | `playerpage.py:380`, `playerpage.py:482` | sim |
| Chat novo reaparece se estava oculto | `playerpage.py:306` | sim |
| Fim da live encerra o chat e a tela | `chat.py:892`, `playerpage.py:247` | sim |

## Emotes

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Emotes da plataforma nas mensagens | `chat_utils.py:149` | sim |
| Emotes 7TV, BTTV e FFZ nas mensagens | `emote_providers.py:309` | sim |
| Emotes animados | `chat.py:1080` | sim |
| Animação para quando o app perde o foco | `chat.py:1097` | sim |
| Seletor de emotes | `emotes.py:267` | sim |
| Abas por origem, com contagem | `emotes.py:361` | sim |
| Buscar emote pelo nome | `emotes.py:389` | sim |
| Emojis Unicode no seletor | `emotes.py:68` | sim |
| Mostrar mais quando a lista é longa | `emotes.py:485` | sim |
| Inserir o emote na posição do cursor | `chat.py:1349` | sim |

## Enquetes

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Mostrar a enquete da live do YouTube, com autor, votos e opções | `poll_widget.py:214`, `chat.py:906` | sim |
| Aviso de nova enquete no chat | `chat.py:936` | sim |
| Votar, com marcação imediata e desfeita se falhar | `chat.py:944`, `chat.py:974` | sim |
| Porcentagens e resultado final | `poll_widget.py:361` | sim |
| "Entrar para votar" sem conta | `poll_widget.py:292` | sim |
| "Tentar de novo" quando o voto falha | `poll_widget.py:286` | sim |
| Ocultar a enquete | `poll_widget.py:250` | sim |

## Atualização

| Função | Onde está hoje | Na interface nova |
|---|---|---|
| Procurar versão nova ao abrir | `mainwindow.py:113`, `updater.py:164` | sim |
| Aviso de versão nova, que pode ser dispensado | `updatebanner.py:11`, `mainwindow.py:877` | sim |
| "Buscar atualização" no menu | `mainwindow.py:1020` | sim |
| Baixar com progresso e conferência do arquivo | `mainwindow.py:915`, `updater.py:294` | sim |
| "Tentar novamente" quando falha | `updatebanner.py:102` | sim |
| Instalar e reabrir na versão nova | `mainwindow.py:957`, `mainwindow.py:970` | sim |

## O que a interface nova já tem a mais

- Volume salvo entre uma sessão e outra (`volume`). Hoje o app sempre abre em 100.
- Janela maximizada também é lembrada (`maximized`).
- Colar link de canal da Kick e da Twitch na busca.
- Mini player com o vídeo tocando durante a navegação.

## Ordem sugerida

Os blocos vão do que causa perda de dados ou de função ao que é acabamento. Cada bloco pode ser entregue sozinho.

### 1. Correções no que já existe

Feito (falta só o Shift+Enter no chat): histórico do YouTube, envio do chat, hora das mensagens, texto de comentários vazios ou desativados, botão Inscrever-se, aviso sem link, erro ao carregar VODs e tecla R.

- **Reaproveita:** os sinais `playbackProgress`, `slotClosedByUser` e `slotVideoFinished` do `MultiViewWidget`; `record_playback_start` do cliente do YouTube; `split_message` e `plan_chunks`; a hora, que `nova/conversa.py` já envia.
- **Preso a Widgets:** a fila de envio (`ChatPanel`) e o registro do histórico (`YouTubeWorkspace`). A lógica precisa ir para uma classe sem tela.

### 2. Atualização e contas (pronta)

O botão de versão nova fica na barra do topo, porque o vídeo nativo cobriria um aviso flutuante. No Windows e no macOS, o app atualizado reabre na interface que estava em uso.

- **Falta conferir:** uma atualização de verdade pela interface nova, a partir da versão que a trouxer.

### 3. Navegação da Kick e da Twitch (pronta)

As páginas ficam em `paginada()` (`app.js`), que carrega mais ao rolar e filtra por texto; seguir pelo navegador está em `nova/seguir.py`. Ao voltar, a página reaparece como estava.

- **Falta conferir com conta de verdade:** seguir pelo navegador e a página Seguindo com muitos canais.

### 4. YouTube completo (pronta)

As listas e os detalhes do vídeo ficam em `nova/youtube.py`. A página do vídeo virou a aba **Vídeo**, ao lado do chat.

- **Falta conferir com conta de verdade:** histórico, Assistir mais tarde, Gostei e inscrição.

### 5. Chat, emotes e enquetes (pronta)

A regra de voto e de envio fica em `nova/conversa.py`; a página só desenha. Falta conferir o voto com uma conta real do YouTube.

### 6. Player e PiP (pronta)

O escudo, o Gostei e o título continuam em janelas sobre o vídeo (`nova/sobre_video.py`), porque a página não desenha por cima do vídeo nativo. Lá o ponteiro é acompanhado por um relógio: o filtro de eventos do app inteiro, usado na interface atual, derruba o QtWebEngine.

### 7. Acabamento (pronta)

## Antes de virar a padrão

- Teste de uso no Windows e no macOS, com contas reais das três plataformas (login, envio, voto, Gostei e inscrição).
- Decidir o que fazer com a interface atual: manter como opção por algumas versões ou remover.
