// CONTRATO DE FEEDBACK (imutável, gerado pelo AutoDev — não edite).
// Sobe o servidor REAL do produto (autodev.json -> product.serve_cmd) e prova a regra:
// todo produto web tem o botão de Feedback em TODAS as páginas e um servidor que guarda o que a pessoa escreve.
import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";

const cfg = JSON.parse(fs.readFileSync("autodev.json", "utf-8"));
const prod = cfg.product || {};
const webDir = prod.web_dir || "public";
const exclude = new Set((prod.feedback_exclude || []).map((p) => path.normalize(p)));
const fbDir = fs.mkdtempSync(path.join(os.tmpdir(), "autodev-fb-"));

function porta() {
  return new Promise((ok, falha) => { const s = net.createServer(); s.listen(0, () => { const p = s.address().port; s.close(() => ok(p)); }); s.on("error", falha); });
}
function htmls(dir) {
  const out = [];
  for (const n of fs.existsSync(dir) ? fs.readdirSync(dir) : []) {
    const p = path.join(dir, n);
    if (fs.statSync(p).isDirectory()) { if (n !== "vendor" && n !== "node_modules") out.push(...htmls(p)); }
    else if (n.endsWith(".html")) out.push(p);
  }
  return out;
}

let proc, base;
async function subir() {
  const p = await porta();
  proc = spawn(prod.serve_cmd, { shell: true, detached: true, env: { ...process.env, [prod.port_env || "PORT"]: String(p), AUTODEV_FEEDBACK_DIR: fbDir, NODE_ENV: "test" }, stdio: "ignore" });
  base = `http://127.0.0.1:${p}`;
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(base + "/"); if (r.status < 500) return; } catch { /* ainda subindo */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("o servidor do produto não respondeu em 15s (product.serve_cmd: " + prod.serve_cmd + ")");
}
test.after(() => { try { process.kill(-proc.pid, "SIGKILL"); } catch { /* já morreu */ } });

const post = (p, body, headers = {}) => fetch(base + p, { method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(body) });

test("feedback: o produto declara product.serve_cmd e o servidor sobe", async () => {
  assert.ok(prod.serve_cmd, "autodev.json precisa de product.serve_cmd");
  await subir();
});

test("feedback: POST cria o registro e devolve id e chave uma única vez", async () => {
  const r = await post("/api/feedback", { text: "o botão X não funciona", expected: "abrir a porta", page: "/play", screen: { largura: 800 }, state: { fase: 1 } });
  assert.equal(r.status, 200);
  const j = await r.json();
  assert.match(j.id, /^fb-\d{14}-[a-f0-9]{6}$/);
  assert.ok(j.key && j.key.length >= 16);
  const arquivo = path.join(fbDir, j.id + ".json");
  assert.ok(fs.existsSync(arquivo), "o feedback não foi gravado em AUTODEV_FEEDBACK_DIR");
  const salvo = JSON.parse(fs.readFileSync(arquivo, "utf-8"));
  assert.equal(salvo.text, "o botão X não funciona");
  assert.deepEqual(salvo.state, { fase: 1 });
  assert.equal(salvo.status, "novo");
  assert.ok(!JSON.stringify(salvo).includes(j.key), "a chave em claro não pode ser gravada (só o hash)");
  globalThis.__fb = j;
});

test("feedback: atualizar exige a chave certa (errada = 403) e mantém o mesmo registro", async () => {
  const { id, key } = globalThis.__fb;
  assert.equal((await post("/api/feedback", { id, text: "alterado" }, { "x-feedback-key": "errada" })).status, 403);
  assert.equal((await post("/api/feedback", { id, text: "alterado" })).status, 403);
  const ok = await post("/api/feedback", { id, text: "texto atualizado", state: { fase: 2 } }, { "x-feedback-key": key });
  assert.equal(ok.status, 200);
  assert.equal(JSON.parse(fs.readFileSync(path.join(fbDir, id + ".json"), "utf-8")).text, "texto atualizado");
  assert.equal(fs.readdirSync(fbDir).filter((n) => n.endsWith(".json")).length, 1);
});

test("feedback: recusa texto vazio e texto gigante", async () => {
  assert.equal((await post("/api/feedback", { text: "   " })).status, 400);
  assert.equal((await post("/api/feedback", { text: "x".repeat(9000) })).status, 400);
});

test("feedback: painel do dono lista, vê, marca resolvido e apaga (localhost)", async () => {
  const { id } = globalThis.__fb;
  const lista = await (await fetch(base + "/api/feedback")).json();
  assert.ok(lista.itens.some((i) => i.id === id && i.temEstado));
  const um = await (await fetch(base + "/api/feedback?id=" + id)).json();
  assert.equal(um.text, "texto atualizado");
  assert.ok(!("keyHash" in um), "o painel não pode expor o hash da chave");
  assert.equal((await post("/api/feedback/status", { id, status: "resolvido" })).status, 200);
  assert.equal((await post("/api/feedback/status", { id, status: "qualquer" })).status, 400);
  assert.equal((await post("/api/feedback/delete", { id })).status, 200);
  assert.equal((await fetch(base + "/api/feedback?id=" + id)).status, 404);
});

test("feedback: toda página HTML carrega o botão (script data-autodev-feedback com src absoluto que o servidor serve)", async () => {
  const paginas = htmls(webDir).filter((p) => !exclude.has(path.normalize(p)));
  assert.ok(paginas.length > 0, `nenhuma página .html encontrada em ${webDir}`);
  for (const p of paginas) {
    const html = fs.readFileSync(p, "utf-8");
    const m = html.match(/<script[^>]*data-autodev-feedback[^>]*>/i);
    assert.ok(m, `${p} não inclui <script data-autodev-feedback src="/...autodev-feedback.js">`);
    const src = (m[0].match(/src=["']([^"']+)["']/) || [])[1];
    assert.ok(src && src.startsWith("/"), `${p}: o src do botão precisa ser absoluto (começar com /)`);
    const r = await fetch(base + src);
    assert.equal(r.status, 200, `${p}: o servidor não serve ${src}`);
    assert.match(r.headers.get("content-type") || "", /javascript/, `${src} deve ser servido como JavaScript`);
    assert.match(await r.text(), /AutodevFeedback/, `${src} não é o widget de feedback`);
  }
});
