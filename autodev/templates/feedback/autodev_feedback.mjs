/* autodev_feedback.mjs — servidor do feedback (padrão AutoDev). Sem dependências.
   USO no servidor HTTP do produto (uma vez, no topo do handler de requisições):
       import { createFeedback } from "./autodev_feedback.mjs";
       const feedback = createFeedback({ dir: new URL("../feedback", import.meta.url).pathname });
       ...   if (await feedback(req, res)) return;     // true = a rota era /api/feedback* e já foi respondida
   Rotas:
     POST /api/feedback         {id?, text, expected, page, screen, state, screenshot}  (sem id cria; com id + header X-Feedback-Key atualiza)
     GET  /api/feedback         PAINEL do dono: lista       GET /api/feedback?id=...   um inteiro
     POST /api/feedback/status  PAINEL {id, status: "novo"|"em-triagem"|"resolvido"}
     POST /api/feedback/delete  PAINEL {id}
   PAINEL: só de localhost, ou com header X-Feedback-Senha == env AUTODEV_FEEDBACK_SENHA; em produção (NODE_ENV=production) fica TRANCADO sem a senha.
   Env AUTODEV_FEEDBACK_DIR sobrescreve a pasta (usado pelo teste de contrato). */
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

const STATUS = ["novo", "em-triagem", "resolvido"];
const sha = (s) => crypto.createHash("sha256").update(String(s)).digest("hex");
const idValido = (id) => typeof id === "string" && /^fb-[0-9]{14}-[a-f0-9]{6}$/.test(id);

function limparLinha(v, max) { return String(v ?? "").replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, max); }
function limparTexto(v, max) {
  const t = String(v ?? "").replace(/\r\n?/g, "\n").replace(/[\u0000-\u0009\u000b-\u001f\u007f]+/g, " ").trim();
  return t.length > max ? null : t;
}

export function createFeedback({ dir, maxBody = 3 * 1024 * 1024, porHora = 60 } = {}) {
  const pasta = path.resolve(process.env.AUTODEV_FEEDBACK_DIR || dir || "feedback");
  const janelas = new Map();
  const arq = (id) => path.join(pasta, `${id}.json`);
  const ler = (id) => (idValido(id) && fs.existsSync(arq(id)) ? JSON.parse(fs.readFileSync(arq(id), "utf-8")) : null);
  function gravar(obj) {
    fs.mkdirSync(pasta, { recursive: true });
    const tmp = arq(obj.id) + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify(obj, null, 2));
    fs.renameSync(tmp, arq(obj.id));
  }
  const responder = (res, code, obj) => { res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" }); res.end(JSON.stringify(obj)); };

  function dono(req) {
    const senha = process.env.AUTODEV_FEEDBACK_SENHA;
    if (senha) {
      const dado = String(req.headers["x-feedback-senha"] || "");
      const a = Buffer.from(sha(dado)), b = Buffer.from(sha(senha));
      return crypto.timingSafeEqual(a, b);
    }
    if (process.env.NODE_ENV === "production") return false;
    const ip = req.socket?.remoteAddress || "";
    return ip === "127.0.0.1" || ip === "::1" || ip === "::ffff:127.0.0.1";
  }
  function cabe(ip) {
    const agora = Date.now(), h = sha(ip);
    const marcas = (janelas.get(h) || []).filter((t) => agora - t < 3600000);
    if (marcas.length >= porHora) { janelas.set(h, marcas); return false; }
    marcas.push(agora); janelas.set(h, marcas); return true;
  }
  function corpo(req) {
    return new Promise((ok, falha) => {
      let n = 0; const partes = [];
      req.on("data", (c) => { n += c.length; if (n > maxBody) { falha(Object.assign(new Error("corpo grande demais"), { status: 413 })); req.destroy(); } else partes.push(c); });
      req.on("end", () => { try { ok(JSON.parse(Buffer.concat(partes).toString("utf-8") || "{}")); } catch { falha(Object.assign(new Error("JSON inválido"), { status: 400 })); } });
      req.on("error", falha);
    });
  }
  const publico = (f) => { const { keyHash, ipHash, ...resto } = f; return resto; };

  return async function handle(req, res) {
    const url = new URL(req.url, "http://x");
    if (!url.pathname.startsWith("/api/feedback")) return false;
    try {
      const rota = `${req.method} ${url.pathname.replace(/\/$/, "")}`;
      if (rota === "POST /api/feedback") {
        const b = await corpo(req);
        if (!cabe(req.socket?.remoteAddress || "?")) return responder(res, 429, { erro: "muitos envios; tente mais tarde" }), true;
        const text = limparTexto(b.text, 8000), expected = limparTexto(b.expected ?? "", 2000);
        if (!text) return responder(res, 400, { erro: "texto vazio ou maior que 8000 caracteres" }), true;
        if (expected === null) return responder(res, 400, { erro: "esperado passa de 2000 caracteres" }), true;
        const estado = b.state === undefined ? undefined : JSON.stringify(b.state);
        if (estado && estado.length > 2 * 1024 * 1024) return responder(res, 413, { erro: "estado grande demais" }), true;
        const shot = typeof b.screenshot === "string" && /^data:image\/(jpeg|png|webp);base64,/.test(b.screenshot) && b.screenshot.length < 400000 ? b.screenshot : undefined;
        const base = { text, expected, page: limparLinha(b.page, 200), screen: typeof b.screen === "object" && b.screen ? b.screen : {}, state: b.state, screenshot: shot };
        if (b.id) {
          const atual = ler(b.id);
          if (!atual) return responder(res, 404, { erro: "feedback não existe" }), true;
          const chave = String(req.headers["x-feedback-key"] || "");
          if (!chave || !crypto.timingSafeEqual(Buffer.from(sha(chave)), Buffer.from(atual.keyHash))) return responder(res, 403, { erro: "chave inválida" }), true;
          gravar({ ...atual, ...base, updated: new Date().toISOString() });
          return responder(res, 200, { id: atual.id, atualizado: true }), true;
        }
        const id = `fb-${new Date().toISOString().replace(/\D/g, "").slice(0, 14)}-${crypto.randomBytes(3).toString("hex")}`;
        const key = crypto.randomBytes(16).toString("hex");
        gravar({ id, status: "novo", created: new Date().toISOString(), updated: new Date().toISOString(), keyHash: sha(key), ipHash: sha(req.socket?.remoteAddress || ""), tasks: [], ...base });
        return responder(res, 200, { id, key }), true;     // a chave só aparece AQUI, uma vez
      }
      // --- PAINEL (dono) ---
      if (!dono(req)) return responder(res, 403, { erro: "painel do dono: acesso negado" }), true;
      if (rota === "GET /api/feedback") {
        const id = url.searchParams.get("id");
        if (id) { const f = ler(id); return responder(res, f ? 200 : 404, f ? publico(f) : { erro: "não existe" }), true; }
        const itens = fs.existsSync(pasta) ? fs.readdirSync(pasta).filter((n) => n.endsWith(".json")).map((n) => JSON.parse(fs.readFileSync(path.join(pasta, n), "utf-8"))) : [];
        itens.sort((a, b) => (a.created < b.created ? 1 : -1));
        return responder(res, 200, { itens: itens.map((f) => ({ id: f.id, status: f.status, created: f.created, page: f.page, text: f.text.slice(0, 200), temEstado: f.state !== undefined, temImagem: !!f.screenshot })) }), true;
      }
      if (rota === "POST /api/feedback/status") {
        const b = await corpo(req); const f = ler(b.id);
        if (!f) return responder(res, 404, { erro: "não existe" }), true;
        if (!STATUS.includes(b.status)) return responder(res, 400, { erro: "status inválido" }), true;
        gravar({ ...f, status: b.status, updated: new Date().toISOString() });
        return responder(res, 200, { id: f.id, status: b.status }), true;
      }
      if (rota === "POST /api/feedback/delete") {
        const b = await corpo(req);
        if (!ler(b.id)) return responder(res, 404, { erro: "não existe" }), true;
        fs.unlinkSync(arq(b.id));
        return responder(res, 200, { apagado: b.id }), true;
      }
      return responder(res, 404, { erro: "rota de feedback desconhecida" }), true;
    } catch (e) {
      responder(res, e.status || 500, { erro: e.message || "erro" });
      return true;
    }
  };
}
