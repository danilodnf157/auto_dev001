// Monta o site de download a partir de site/ (fonte) para dist/ (o que o Netlify publica).
// Os pacotes, a versão e os hashes NÃO ficam no git: vêm de `python3 scripts/build-packages.py`, que gera build/packages/ a partir do
// código do repositório naquele momento. Por isso o link de download se atualiza sozinho a cada push (organismo vivo).
// Só Node (sem npm install). Os links do projeto vêm de VARIÁVEIS DE AMBIENTE; veja .env.example.
//   python3 scripts/build-packages.py && REPO_URL=https://github.com/voce/autodev node scripts/build-site.mjs
// No Netlify: Site configuration > Environment variables. Sem REPO_URL o site funciona e mostra "o endereço do repositório será publicado aqui".
import { readFileSync, writeFileSync, mkdirSync, readdirSync, statSync, copyFileSync, rmSync, existsSync } from "node:fs";
import { join, dirname, extname } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const SRC = join(root, "site");
const OUT = join(root, process.env.SITE_OUT || "dist");
const env = process.env;

function fail(msg) { console.error("x " + msg); process.exit(1); }
function url(name) {
  const v = (env[name] || "").trim();
  if (!v) return "";
  if (!/^https:\/\/[^\s"'<>]+$/i.test(v)) fail(`${name} precisa ser um endereço https:// sem espaços nem aspas (veio: ${v.slice(0, 60)})`);
  return v.replace(/\/+$/, "");
}
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const PKG = join(root, "build", "packages");
if (!existsSync(join(PKG, "meta.json"))) fail("faltam os pacotes. Rode antes: python3 scripts/build-packages.py (o netlify.toml já faz isso)");
const meta = JSON.parse(readFileSync(join(PKG, "meta.json"), "utf8"));
const lin = meta.files["autodev-linux.tar.gz"], win = meta.files["autodev-windows.zip"];

const repo = url("REPO_URL");
const vals = {
  REPO_URL: repo,
  ISSUES_URL: url("ISSUES_URL") || (repo && repo + "/issues"),
  RELEASES_URL: url("RELEASES_URL") || (repo && repo + "/releases"),
  DISCUSSIONS_URL: url("DISCUSSIONS_URL"),      // só aparece se você ligar as Discussions e informar
  CHAT_URL: url("CHAT_URL"),                    // Discord, Matrix, Telegram...
  DONATE_URL: url("DONATE_URL"),                // GitHub Sponsors, Open Collective...
  SITE_URL: url("SITE_URL"),
  VERSION: esc(meta.version),
  LINUX_SHA: lin.sha256, LINUX_SIZE: lin.size, WINDOWS_SHA: win.sha256, WINDOWS_SIZE: win.size,
  SITE_TITLE: esc((env.SITE_TITLE || "AutoDev").trim().slice(0, 60) || "AutoDev"),
};
const flags = { REPO: !!vals.REPO_URL, DISCUSSIONS: !!vals.DISCUSSIONS_URL, CHAT: !!vals.CHAT_URL, DONATE: !!vals.DONATE_URL, SITE: !!vals.SITE_URL };

function render(html, file) {
  html = html.replace(/<!--INCLUDE:([a-z0-9-]+)-->/g, (_, n) => readFileSync(join(SRC, "partials", n + ".html"), "utf8"));
  const blocks = (h) => h
    .replace(/<!--IF:([A-Z]+)-->([\s\S]*?)<!--\/IF:\1-->/g, (_, k, body) => (flags[k] ? body : ""))
    .replace(/<!--IFNOT:([A-Z]+)-->([\s\S]*?)<!--\/IFNOT:\1-->/g, (_, k, body) => (flags[k] ? "" : body));
  html = blocks(blocks(html));
  return html.replace(/%%([A-Z_]+)%%/g, (_, k) => {
    if (!(k in vals)) fail(`${file}: variável desconhecida %%${k}%%`);
    return vals[k];
  });
}

function walk(dir, rel = "") {
  for (const name of readdirSync(dir)) {
    const from = join(dir, name), to = join(OUT, rel, name);
    if (statSync(from).isDirectory()) { if (name === "partials") continue; mkdirSync(to, { recursive: true }); walk(from, join(rel, name)); continue; }
    if (extname(name) === ".html") writeFileSync(to, render(readFileSync(from, "utf8"), join(rel, name)));
    else copyFileSync(from, to);
  }
}

rmSync(OUT, { recursive: true, force: true });
mkdirSync(OUT, { recursive: true });
walk(SRC);
mkdirSync(join(OUT, "downloads"), { recursive: true });
for (const f of ["autodev-linux.tar.gz", "autodev-windows.zip", "SHA256SUMS.txt"]) copyFileSync(join(PKG, f), join(OUT, "downloads", f));
// latest.json: endereço FIXO que diz qual é a versão atual (serve para scripts e, no futuro, para o app avisar "há versão nova")
writeFileSync(join(OUT, "downloads", "latest.json"), JSON.stringify({ version: meta.version, files: meta.files }, null, 1) + "\n");
if (vals.SITE_URL) writeFileSync(join(OUT, "robots.txt"), `User-agent: *\nAllow: /\nSitemap: ${vals.SITE_URL}/sitemap.xml\n`);
if (vals.SITE_URL) {
  const pages = readdirSync(OUT).filter((f) => f.endsWith(".html") && f !== "404.html");
  writeFileSync(join(OUT, "sitemap.xml"), `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${pages.map((p) => `  <url><loc>${vals.SITE_URL}/${p === "index.html" ? "" : p}</loc></url>`).join("\n")}\n</urlset>\n`);
}
console.log(`ok: site montado em ${OUT} (versão ${meta.version})`);
for (const k of ["REPO_URL", "DISCUSSIONS_URL", "CHAT_URL", "DONATE_URL", "SITE_URL"]) console.log(`  ${k.padEnd(16)} ${vals[k] || "(não definido)"}`);
if (!flags.REPO) console.log("  Dica: defina REPO_URL (https://github.com/voce/autodev) para os botões do repositório aparecerem.");
