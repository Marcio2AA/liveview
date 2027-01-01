<p align="center"><img src="packaging/icons/liveview-128.png" alt="" width="96"></p>
<h1 align="center">LiveView</h1>
<p align="center">Lives, vídeos e chats da Kick, Twitch e YouTube em um só aplicativo.<br>Linux, Windows 11 e macOS (Apple Silicon).</p>
<p align="center"><a href="https://github.com/Marcio2AA/liveview/releases/latest"><b>Baixar a última versão</b></a></p>

## O que ele faz

- **Até 4 telas ao mesmo tempo**, misturando as plataformas.
- **Chat ao lado do vídeo**, com emotes, 7TV, BTTV, FFZ e enquetes do YouTube.
- **Suas contas**: canais seguidos, inscrições, histórico e Assistir mais tarde.
- **Player completo**: qualidade até 4K, velocidade, faixas de áudio, tela cheia e PiP.
- **YouTube Music**: fila, letra, rádio e playlists, tocando enquanto você navega.
- **Menos anúncios**: bloqueio na Twitch e botão para pular patrocínios no YouTube.

Ao abrir, um tour rápido mostra cada função; dá para desligar no próprio tour.

## Instalar

Baixe o arquivo do seu sistema na [página de versões](https://github.com/Marcio2AA/liveview/releases/latest):

| Sistema | Arquivo | Como abrir |
| --- | --- | --- |
| Windows 11 | `LiveView-Setup-…-x64.exe` | Execute o instalador. Há também um `.zip` portátil. |
| macOS (Apple Silicon) | `LiveView-…-macos-arm64.dmg` | Arraste para Aplicativos. Na primeira vez, clique com o botão direito e em **Abrir**. |
| Linux | `LiveView-…-x86_64.AppImage` | Dê permissão de execução e abra. |
| Arch Linux | `liveview-…-any.pkg.tar.zst` | `sudo pacman -U` seguido do nome do arquivo. |

Os pacotes não têm assinatura paga, então o Windows pode pedir **Mais informações → Executar assim mesmo**.
Quando sai uma versão nova, o próprio aplicativo avisa e atualiza.

## Atalhos

| Tecla | Ação | Tecla | Ação |
| --- | --- | --- | --- |
| Espaço | Pausar | C | Mostrar ou ocultar o chat |
| M | Som | P | PiP (janela flutuante) |
| F | Tela cheia | N | Estatísticas |
| ← → | Voltar ou avançar 10 s | 1 a 4 | Trocar de tela |
| ↑ ↓ | Volume | Esc | Sair da tela cheia ou voltar |

## Login e privacidade

O login é feito no seu navegador, e o LiveView lê a sessão dele. As contas ficam salvas só no seu computador.
No macOS, o Safari não é compatível: use Chrome, Edge, Brave ou Firefox.

Para achar os patrocínios, o app consulta o SponsorBlock com um trecho do código do vídeo, nunca o vídeo
exato. Dá para desligar em Ajustes.

## Rodar pelo código

No Linux, com Python 3.11+, `mpv` e um runtime JavaScript (`deno`, `node` ou `bun`):

```bash
git clone https://github.com/Marcio2AA/liveview.git
cd liveview
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run.sh
```

Arquitetura, empacotamento e histórico de mudanças estão nos [detalhes técnicos](docs/detalhes-tecnicos.md).

## Licença e créditos

[MIT](LICENSE). Uses SponsorBlock data used under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)
from https://sponsor.ajay.app/. O bloqueio na Twitch segue a lógica do TwitchAdSolutions.
