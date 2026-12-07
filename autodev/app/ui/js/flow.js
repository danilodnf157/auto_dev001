// O MAPA DO FLUXO DE TOKENS: em cada projeto, quanto cada etapa gastou, quanto virou entrega, quanto foi desperdício e por quê (dados de /api/flow).
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
/* ---------- fluxo de tokens ---------- */
let FL = null, flowDays = Number(localStorage.getItem("flowDays") || 7), flowBusy = false;
const FLOW_DEST = [{key: "entregue", label: "Entregue", cls: "ok", what: "tarefas que chegaram ao merge"}, {key: "desperdicio", label: "Desperdício", cls: "err", what: "tarefas que falharam e nunca entregaram"},
  {key: "em_aberto", label: "Em aberto", cls: "info", what: "tarefas ainda sem desfecho"}, {key: "coordenacao", label: "Coordenação", cls: "gray", what: "planejar, avaliar, triagem: sem tarefa própria"}];
const flowRate = p => p >= 75 ? "ok" : p >= 50 ? "warn" : "err";

async function pollFlow(force){
  if (flowBusy) return; flowBusy = true;
  try {
    const r = await api("/api/flow?dias=" + flowDays); if (!r || !r.projetos) return;
    const sig = JSON.stringify(r); if (!force && sig === pollFlow.sig) return; pollFlow.sig = sig; FL = r; renderFlow();
  } finally { flowBusy = false; }
}
function renderFlow(){
  const o = FL; if (!o) return; const t = o.total;
  $("flowseg").querySelectorAll("button").forEach(b => b.classList.toggle("on", Number(b.dataset.days) === flowDays));
  const k = $("fkpis"); k.textContent = "";
  const kp = (v, l, cls) => { const d = el("div", "kpi " + (cls || "")); d.append(el("b", "", String(v)), el("span", "", l)); return d; };
  k.append(kp(fmtTok(t.tokens), "tokens no período"), kp(t.entregas, "tarefas entregues", t.entregas ? "ok" : ""),
    kp(t.tokens_por_entrega ? fmtTok(t.tokens_por_entrega) : "nenhuma", "tokens por entrega"), kp(t.desperdicio_pct + "%", "foi para tarefas que não entregaram", t.desperdicio_pct >= 30 ? "err" : t.desperdicio_pct >= 15 ? "warn" : "ok"));
  const g = $("fgrid"); g.textContent = "";
  const ps = o.projetos.filter(p => p.tokens);
  if (!ps.length) { g.appendChild(emptyBox("route", "Nenhum turno de agente neste período. Escolha um período maior ou inicie um projeto.")); return; }
  ps.forEach(p => g.appendChild(flowCard(p)));
}
function flowCard(p){
  const d = el("section", "fcard"); d.setAttribute("aria-label", "Fluxo de tokens de " + p.nome);
  const hd = el("div", "fhd"); hd.appendChild(el("h2", "", p.nome)); const st = el("div", "stats");
  st.append(chipm("zap", fmtTok(p.tokens) + " tokens"), chipm("check", p.entregas + " entregas"), chipm("target", (p.tokens_por_entrega ? fmtTok(p.tokens_por_entrega) : "sem entrega") + " por entrega"));
  if (p.usd) st.append(chipm("database", fmtUsd(p.usd))); hd.appendChild(st); d.appendChild(hd);
  if (p.alertas.length) { const a = el("ul", "falerts"); p.alertas.forEach(x => { const li = el("li"); li.append(ic("warn", "sm"), el("span", "", x)); a.appendChild(li); }); d.appendChild(a); }
  d.appendChild(el("h3", "", "Etapas do fluxo"));
  const map = el("div", "fmap"), top = Math.max(...p.etapas.map(s => s.tokens), 1);
  p.etapas.forEach(s => {
    const n = el("div", "fnode " + flowRate(s.ok_pct)); n.title = s.turns + " turnos · média de " + fmtTok(s.media) + " tokens por turno · " + s.horas + " h de agente";
    n.append(el("div", "fl", s.rotulo), el("b", "", fmtTok(s.tokens)), el("div", "fs", s.pct + "% do projeto"));
    const bar = el("div", "fbar"), good = document.createElement("i"), bad = document.createElement("i"); bad.className = "w";
    good.style.width = (100 * (s.tokens - s.desperdicio) / top) + "%"; bad.style.width = (100 * s.desperdicio / top) + "%"; bar.append(good, bad); n.appendChild(bar);
    const rate = el("div", "fr"); rate.append(el("span", "dot"), document.createTextNode("acerta " + s.ok_pct + "% · " + s.turns + " turnos")); n.appendChild(rate);
    map.appendChild(n);
  });
  d.appendChild(map);
  d.appendChild(el("h3", "", "Para onde foram os tokens"));
  const stack = el("div", "fstack"), leg = el("div", "flegend");
  FLOW_DEST.forEach(({key, label, cls, what}) => {
    const v = p.destino[key] || 0; if (!v) return; const pc = Math.round(100 * v / p.tokens);
    const seg = document.createElement("i"); seg.className = cls; seg.style.width = (100 * v / p.tokens) + "%"; seg.title = label + ": " + fmtTok(v) + " (" + pc + "%), " + what; stack.appendChild(seg);
    const li = el("span", "fleg"); li.append(el("span", "sw " + cls), el("b", "", label + " " + pc + "%"), el("small", "", fmtTok(v) + " · " + what)); leg.appendChild(li);
  });
  d.append(stack, leg);
  if (p.causas.length) {
    d.appendChild(el("h3", "", "Por que desperdiçou"));
    const box = el("div", "fcauses"), worst = Math.max(...p.causas.map(c => c.tokens), 1);
    p.causas.forEach(c => {
      const r = el("div", "fcause"); r.append(el("span", "fcn", c.rotulo));
      const b = el("span", "fcb"), i = document.createElement("i"); i.style.width = (100 * c.tokens / worst) + "%"; b.appendChild(i); r.appendChild(b);
      r.append(el("span", "fcv", fmtTok(c.tokens) + " · " + c.turns + " turnos"), el("small", "", "em " + Object.keys(c.etapas).slice(0, 3).join(", ")));
      box.appendChild(r);
    });
    d.appendChild(box);
  }
  if (p.dias.length > 1) {
    d.appendChild(el("h3", "", "Custo por entrega, dia a dia"));
    const ch = el("div", "fdays"), hi = Math.max(...p.dias.map(x => x.tokens_por_entrega || x.tokens), 1);
    p.dias.forEach(x => {
      const c = el("div", "fday" + (x.entregas ? "" : " none")), col = document.createElement("i"), v = x.tokens_por_entrega || x.tokens;
      col.style.height = Math.max(4, 100 * v / hi) + "%";
      c.title = x.dia.split("-").reverse().join("/") + ": " + fmtTok(x.tokens) + " tokens, " + x.entregas + " entregas" + (x.entregas ? ", " + fmtTok(x.tokens_por_entrega) + " por entrega" : " (nenhuma entrega)") + ", " + x.desperdicio_pct + "% desperdício";
      c.append(el("small", "", x.entregas ? fmtTok(v) : "0 entr."), col, el("span", "", x.dia.slice(8) + "/" + x.dia.slice(5, 7)));
      ch.appendChild(c);
    });
    d.appendChild(ch);
  }
  const md = el("details", "fmodels"); md.appendChild(el("summary", "", "Modelos que responderam (" + p.modelos.length + ")"));
  p.modelos.forEach(m => { const r = el("div", "fmodel"); r.append(el("span", "", m.modelo), el("b", "", fmtTok(m.tokens) + " · " + m.pct + "%"), el("span", "fr " + flowRate(m.ok_pct), "acerta " + m.ok_pct + "% em " + m.turns)); md.appendChild(r); });
  d.appendChild(md);
  return d;
}
$("flowseg").querySelectorAll("button").forEach(b => b.onclick = () => { flowDays = Number(b.dataset.days); localStorage.setItem("flowDays", String(flowDays)); pollFlow.sig = ""; renderFlow(); pollFlow(true); });
