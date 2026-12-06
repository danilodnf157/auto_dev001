// CONTRATO IMUTÁVEL (gerado pelo AutoDev): toda página HTML do produto carrega o painel de ERROS VISÍVEIS.
// Não edite este arquivo nem o widget: o sistema os restaura. Integre apenas a tag <script> nas páginas.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

const WEB_DIR = __WEB_DIR__;
const EXCLUDE = new Set(__EXCLUDE__);
const WIDGET = __WIDGET__;
const SHA = __SHA__;

function pages(dir) {
  const out = [];
  for (const e of fs.existsSync(dir) ? fs.readdirSync(dir, { withFileTypes: true }) : []) {
    const f = path.join(dir, e.name);
    if (e.isDirectory()) { if (e.name !== "vendor" && e.name !== "node_modules") out.push(...pages(f)); }
    else if (e.name.endsWith(".html")) out.push(f);
  }
  return out;
}

test("o widget de erros existe e não foi alterado", () => {
  assert.ok(fs.existsSync(WIDGET), `${WIDGET} ausente`);
  assert.equal(crypto.createHash("sha256").update(fs.readFileSync(WIDGET)).digest("hex"), SHA);
});

test("toda página HTML carrega o painel de erros visíveis", () => {
  const faltam = pages(WEB_DIR).filter((f) => !EXCLUDE.has(f.split(path.sep).join("/")))
    .filter((f) => !/<script[^>]+autodev-errors\.js/.test(fs.readFileSync(f, "utf8")));
  assert.deepEqual(faltam, [], `páginas sem <script src="…/autodev-errors.js">: ${faltam.join(", ")}`);
});
