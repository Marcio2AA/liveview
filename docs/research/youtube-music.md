# YouTube Music: como a aba funciona

Verificado em 31/12/2026, sem conta, contra o serviço real. As ações de conta seguem o que o site envia e só foram testadas com respostas simuladas.

## Protocolo

É o mesmo InnerTube do YouTube, com outro endereço e outro cliente:

- `https://music.youtube.com/youtubei/v1/...`, cliente `WEB_REMIX` (id 67). Cookies e `SAPISIDHASH` são os do YouTube, com a origem `https://music.youtube.com`.
- `MusicClient` herda de `YouTubeClient` e lê os cookies do cliente do YouTube: entrar, sair e renovar a sessão valem para os dois.

| Função | Chamada |
|---|---|
| Início, Explorar, Paradas, Biblioteca, Histórico | `browse` com `FEmusic_home`, `FEmusic_explore`, `FEmusic_charts`, `FEmusic_liked_playlists`…, `FEmusic_history` |
| Paradas de outro país | `browse` com `formData.selectedValues` |
| Artista, álbum, playlist, podcast | `browse` com `UC…`, `MPREb_…`, `VL…`, `MPSP…` |
| Busca e sugestões | `search` (o filtro vai em `params`), `music/get_search_suggestions` |
| Fila e rádio | `next`; o rádio de uma música é a lista `RDAMVM<id>` |
| Letra com o tempo de cada linha | `browse` com `MPLYt_…` pelo cliente `ANDROID_MUSIC`; sem ela, a letra simples do `WEB_REMIX` |
| Gostei e salvar na biblioteca | `like/like`, `like/dislike`, `like/removelike`; `feedback` para música avulsa e histórico |
| Playlists | `playlist/create`, `playlist/delete`, `browse/edit_playlist`, `playlist/get_add_to_playlist` |

A continuação do Início só responde na mesma sessão (visitante) que abriu a página.

## Áudio

- O link sai do yt-dlp, como nos vídeos. Um link novo só funciona alguns segundos depois de gerado (`available_at`), e o app espera. Por isso a primeira música demora uns 8 a 10 s, e a seguinte é preparada depois de 10 s de música: avançar leva cerca de 0,2 s.
- O tocador usa um mpv próprio, sem imagem (`so_audio=True`), nos dois motores: mpv externo no Linux e libmpv no Windows e no macOS.
- Se o link falhar, o app busca outro uma vez e continua do mesmo ponto; depois pula. Três falhas seguidas param a fila.

## Fora da aba, de propósito

Downloads para ouvir sem internet (só do Premium), transmitir para outros aparelhos, enviar músicas próprias e controles de mídia do sistema (MPRIS e equivalentes).
