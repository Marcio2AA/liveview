// Recebe os relatórios de bugs do LiveView e mostra a lista só para quem tem a senha.
// Cloudflare Pages (enviado como _worker.js). Precisa de: ligação D1 chamada DB e segredo chamado SENHA (veja LEIAME.md).

const MAX_BYTES = 200_000, MAX_TEXTO = 60_000;
const POR_PESSOA = 10, POR_DIA = 500;       // relatórios aceitos por dia
const GUARDA_DIAS = 180;
const DIA = 86_400_000;

const TABELA = `CREATE TABLE IF NOT EXISTS relatorios (id INTEGER PRIMARY KEY AUTOINCREMENT, quando INTEGER NOT NULL,
  titulo TEXT NOT NULL, texto TEXT NOT NULL, contato TEXT NOT NULL, versao TEXT NOT NULL, sistema TEXT NOT NULL,
  origem TEXT NOT NULL, resolvido INTEGER NOT NULL DEFAULT 0)`;

const CABECALHOS = {
  "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
  "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
};
const json = (dados, status = 200) => new Response(JSON.stringify(dados), { status, headers: { ...CABECALHOS, "Content-Type": "application/json; charset=utf-8" } });
const texto = (t, status, mais = {}) => new Response(t, { status, headers: { ...CABECALHOS, "Content-Type": "text/plain; charset=utf-8", ...mais } });
const html = t => String(t).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const campo = (v, max) => (typeof v === "string" ? v : "").trim().slice(0, max);

async function resumo(t) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t)));
}

async function senhaCerta(req, env) {
  const m = /^Basic (.+)$/.exec(req.headers.get("Authorization") || "");
  if (!m) return false;
  let dada;
  try { dada = new TextDecoder().decode(Uint8Array.from(atob(m[1]), c => c.charCodeAt(0))); } catch { return false; }
  const [a, b] = await Promise.all([resumo(dada.slice(dada.indexOf(":") + 1)), resumo(env.SENHA)]);
  let diferenca = 0;
  for (let i = 0; i < a.length; i++) diferenca |= a[i] ^ b[i];
  return diferenca === 0;
}

async function recebe(req, env) {
  if (Number(req.headers.get("Content-Length")) > MAX_BYTES) return json({ erro: "Relatório grande demais." }, 413);
  const corpo = await req.text();
  if (corpo.length > MAX_BYTES) return json({ erro: "Relatório grande demais." }, 413);
  let d;
  try { d = JSON.parse(corpo); } catch { d = null; }
  const conteudo = campo(d && d.texto, MAX_TEXTO);
  if (conteudo.length < 10) return json({ erro: "Relatório vazio ou inválido." }, 400);

  const agora = Date.now(), dia = Math.floor(agora / DIA);
  // o endereço de quem envia não é guardado: só um código que muda todo dia, para limitar abuso
  const codigo = await resumo(`${dia}|${env.SENHA}|${req.headers.get("CF-Connecting-IP") || ""}`);
  const origem = [...codigo.slice(0, 12)].map(b => b.toString(16).padStart(2, "0")).join("");
  const n = await env.DB.prepare("SELECT COUNT(*) AS total, COALESCE(SUM(origem = ?), 0) AS dela FROM relatorios WHERE quando >= ?")
    .bind(origem, dia * DIA).first();
  if (n.dela >= POR_PESSOA || n.total >= POR_DIA) return json({ erro: "Muitos relatórios hoje. Tente de novo amanhã." }, 429);

  await env.DB.batch([
    env.DB.prepare("INSERT INTO relatorios (quando, titulo, texto, contato, versao, sistema, origem) VALUES (?, ?, ?, ?, ?, ?, ?)")
      .bind(agora, campo(d.titulo, 200) || "Sem título", conteudo, campo(d.contato, 200), campo(d.versao, 40), campo(d.sistema, 40), origem),
    env.DB.prepare("DELETE FROM relatorios WHERE quando < ?").bind(agora - GUARDA_DIAS * DIA),
  ]);
  return json({ ok: true }, 201);
}

async function lista(url, env) {
  const resolvidos = url.searchParams.get("ver") === "resolvidos" ? 1 : 0;
  const { results } = await env.DB.prepare(`SELECT id, quando, titulo, texto, contato, versao, sistema,
    COUNT(*) OVER (PARTITION BY titulo) AS vezes FROM relatorios WHERE resolvido = ? ORDER BY quando DESC LIMIT 200`).bind(resolvidos).all();
  const botao = (id, acao, nome) => `<form method="post" action="/${acao}/${id}"><button>${nome}</button></form>`;
  const itens = results.map(r => `<details><summary><b>${html(r.titulo)}</b>${r.vezes > 1 ? ` <i>${r.vezes} iguais</i>` : ""}
    <small>${html(new Date(r.quando).toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo" }))} · ${html(r.versao)} · ${html(r.sistema)}</small></summary>
    ${r.contato ? `<p>Contato: <b>${html(r.contato)}</b></p>` : ""}<pre>${html(r.texto)}</pre>
    <div>${resolvidos ? botao(r.id, "reabrir", "Reabrir") : botao(r.id, "resolver", "Marcar como resolvido")}${botao(r.id, "apagar", "Apagar")}</div></details>`).join("");
  return new Response(`<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Relatórios do LiveView</title><style>
body{background:#0d0b0b;color:#f4f1ee;font:15px system-ui;max-width:960px;margin:0 auto;padding:24px}a{color:#ff963f;margin-right:16px}
details{background:#1a1716;border-radius:12px;padding:12px 16px;margin:10px 0}summary{cursor:pointer;overflow-wrap:anywhere}small{display:block;color:#a89f98;margin-top:4px}i{color:#ff963f}
pre{background:#0d0b0b;padding:12px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}form{display:inline}
button{background:#3a322d;color:inherit;border:0;border-radius:8px;padding:9px 14px;margin-right:8px;cursor:pointer}</style>
<h1>Relatórios do LiveView</h1><p><a href="/">Abertos</a><a href="/?ver=resolvidos">Resolvidos</a></p>${itens || "<p>Nenhum relatório aqui.</p>"}</html>`,
    { headers: { ...CABECALHOS, "Content-Type": "text/html; charset=utf-8" } });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (!env.DB || !env.SENHA || env.SENHA.length < 12)
      return json({ erro: "Servidor incompleto: falta a ligação DB ou o segredo SENHA (12 caracteres ou mais)." }, 503);
    try {
      await env.DB.prepare(TABELA).run();
      if (url.pathname === "/relatorio") return req.method === "POST" ? await recebe(req, env) : json({ erro: "Use POST." }, 405);

      if (!await senhaCerta(req, env))
        return texto("Precisa da senha.", 401, { "WWW-Authenticate": 'Basic realm="Relatorios do LiveView", charset="UTF-8"' });
      if (req.method === "GET" && url.pathname === "/") return await lista(url, env);
      const m = /^\/(resolver|reabrir|apagar)\/(\d+)$/.exec(url.pathname);
      if (req.method === "POST" && m) {
        if (req.headers.get("Origin") !== url.origin) return texto("Pedido de outro site recusado.", 403);
        const sql = { resolver: "UPDATE relatorios SET resolvido = 1 WHERE id = ?", reabrir: "UPDATE relatorios SET resolvido = 0 WHERE id = ?", apagar: "DELETE FROM relatorios WHERE id = ?" }[m[1]];
        await env.DB.prepare(sql).bind(Number(m[2])).run();
        return new Response(null, { status: 303, headers: { ...CABECALHOS, Location: m[1] === "reabrir" ? "/?ver=resolvidos" : "/" } });
      }
      return texto("Não encontrado.", 404);
    } catch (e) {
      console.error(e);
      return json({ erro: "O servidor não conseguiu guardar ou ler os relatórios agora." }, 500);
    }
  },
};
