# Servidor dos relatórios de bugs

O botão **Enviar** de "Relatar problema" manda o texto para este servidor. Quem usa o app não precisa de conta.
Você lê os relatórios numa página protegida por senha. Roda no plano grátis da Cloudflare.

## Publicar pelo site da Cloudflare (sem instalar nada)

Os nomes dos botões podem mudar um pouco com o tempo.

1. Crie a conta grátis em <https://dash.cloudflare.com/sign-up> e confirme o e-mail.
2. **Banco de dados:** abra **D1 SQL database**, clique em **Create Database**, use o nome `liveview-relatorios` e crie.
   Não precisa criar tabela: o servidor cria sozinho.
3. **Código:** copie `relatorios.js` com o nome `_worker.js` e coloque só ele dentro de um arquivo `.zip`.
4. **Servidor:** abra **Workers & Pages** e crie um projeto do **Pages** por envio de arquivos (**Direct Upload**).
   Use o nome `liveview-relatorios`, envie o `.zip` e clique em **Deploy site**. O endereço termina em `.pages.dev` e
   não mostra o nome da conta (o de um Worker comum, `.workers.dev`, mostra).
5. **Ligar o banco:** no projeto, aba **Settings**, **Bindings**, **Add**, **D1 database**. Em nome da variável escreva
   `DB` e escolha o banco `liveview-relatorios`.
6. **Senha:** ainda em **Settings**, **Variables and secrets**, **Add**, tipo **Secret**, nome `SENHA`.
   O valor é a senha para ler os relatórios: pelo menos 12 caracteres, que você não use em outro lugar.
7. **Publicar de novo:** clique em **Create deployment**, **Production**, e envie o mesmo `.zip`. O banco e a senha só
   passam a valer depois disso. Para atualizar o código no futuro, repita este passo.
8. Abra o endereço do projeto. O navegador pede usuário e senha: o usuário pode ser qualquer um, a senha é a do
   passo 6. Deve aparecer "Nenhum relatório aqui".

Depois, coloque o endereço em `SERVIDOR`, no arquivo `liveview/relatorio.py`. O endereço não é segredo; a senha é, e
nunca deve ir para o código. Para testar sem mudar o código, abra o app com `LIVEVIEW_RELATORIOS=https://…`.

## O que é guardado

Data, texto que a pessoa conferiu, contato (só se ela escrever), versão do app e sistema. O endereço IP não é gravado:
fica só um código que muda todo dia, usado para limitar abuso. Os relatórios são apagados depois de 180 dias.

Limites por dia: 10 relatórios por pessoa e 500 no total. Ficam no começo de `relatorios.js`.
