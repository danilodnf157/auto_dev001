"""QUALIDADE DE INTERFACE MEDIDA (navegador de verdade, sem LLM): abre cada página no celular (390 px), no tablet (768 px) e no
desktop (1280 px) e mede o que faz um produto parecer "cru": controle com o estilo padrão do navegador, página que transborda na
horizontal, alvos de toque pequenos, texto quebrado palavra por palavra, "Carregando..." que nunca sai, contraste baixo e
acessibilidade básica (rótulos, título, idioma, meta viewport).

Os achados entram na MESMA lista da sonda de uso real (`probe`): graves impedem "atendido" e viram tarefa; avisos vão para o avaliador.
`GUIDE` é o que o modelo construtor recebe (curto, para modelo fraco); `autodev-ui.css` (templates/design) é a base que já resolve o resto."""
from __future__ import annotations

from typing import Any, Dict, List

VIEWPORTS = {"celular": (390, 800), "tablet": (768, 900), "desktop": (1280, 800)}
OVERFLOW_TOL = 4                 # px de tolerância (barra de rolagem, arredondamento)
TAP_MIN = 32                     # px: abaixo disso o alvo é difícil de tocar/clicar
CSS_NAME = "autodev-ui.css"

GUIDE = """## Diretrizes de interface (o AutoDev MEDE isto num navegador real; defeito grave rebaixa o requisito da tela)
- Use a base `autodev-ui.css` (já instalada): `ui-container`, `ui-stack`, `ui-row`, `ui-grid`, `ui-card`, `ui-btn` (+ `primary`/`danger`), `ui-field`, `ui-empty`, `ui-loading`, `ui-alert`, `ui-tabs`. Não invente CSS do zero para o que ela já faz.
- Nenhum botão, select, input ou textarea com o visual cru do navegador: use `ui-btn`/`ui-field` ou estilize de verdade (borda, raio, espaçamento, cor).
- Funcione de 390 px (celular) a 1280 px (desktop) SEM rolagem horizontal: nada com largura fixa maior que a tela; use grid/flex com `min-width:0`.
- Alvos clicáveis com pelo menos 40 px de altura; texto de botão em UMA linha (nunca uma palavra por linha).
- Tenha um botão principal por tela (`ui-btn primary`); ações secundárias discretas. Títulos em ordem (um h1, depois h2).
- Todo dado carregado tem 3 estados visíveis: carregando (`ui-loading`, e o "Carregando..." SOME ao terminar), vazio (`ui-empty` dizendo o que fazer) e erro (`ui-alert err` com a mensagem real).
- Texto com contraste de 4,5:1 (3:1 se grande): nada de cinza claro sobre branco.
- Todo campo tem rótulo (`<label for>`); a página tem `<title>`, `lang` e `<meta name="viewport" content="width=device-width, initial-scale=1">`.
- Espaçamento consistente (múltiplos de 4/8 px), no máximo 2 famílias de fonte, ícones em SVG (sem emoji como ícone)."""

# Medição feita no navegador. Devolve só números/trechos; a decisão é do Python (analyze).
MEASURE_JS = r"""() => {
  const de = document.documentElement, body = document.body;
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const name = (e) => ((e.innerText || e.value || e.getAttribute('aria-label') || e.getAttribute('title') || e.id || e.tagName) + '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const out = {};
  out.overflow = de.scrollWidth - de.clientWidth;
  out.overflow_el = [...document.querySelectorAll('body *')].filter(e => vis(e) && e.getBoundingClientRect().right > de.clientWidth + 4)
    .slice(0, 3).map(e => e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/)[0] : ''));
  out.meta_viewport = !!document.querySelector('meta[name=viewport]');
  out.titulo = (document.title || '').trim().length > 0;
  out.lang = !!de.getAttribute('lang');
  out.fonte_base = parseFloat(getComputedStyle(body).fontSize) || 16;

  // referência: como o navegador desenha esses controles SEM nenhum CSS (iframe isolado)
  const fr = document.createElement('iframe'); fr.style.cssText = 'position:absolute;left:-9999px;width:300px;height:120px;visibility:hidden';
  body.appendChild(fr); const d = fr.contentDocument; d.open();
  d.write('<!doctype html><body><button>x</button><select><option>x</option></select><input type="text"><textarea></textarea></body>'); d.close();
  const sig = (e, w) => { const c = w.getComputedStyle(e); return [c.backgroundColor, c.borderTopWidth, c.borderTopStyle, c.borderTopLeftRadius, c.paddingTop, c.paddingLeft].join('|'); };   // sem fonte: a página quase sempre troca a fonte e deixa o controle cru
  const ref = { button: sig(d.querySelector('button'), fr.contentWindow), select: sig(d.querySelector('select'), fr.contentWindow),
                input: sig(d.querySelector('input'), fr.contentWindow), textarea: sig(d.querySelector('textarea'), fr.contentWindow) };
  fr.remove();
  const raw = [];
  document.querySelectorAll('button, [type=button], [type=submit], select, textarea, input:not([type]), input[type=text], input[type=email], input[type=password], input[type=number], input[type=search], input[type=tel], input[type=url]').forEach(e => {
    if (!vis(e) || e.closest('[hidden]')) return;
    const k = e.tagName === 'SELECT' ? 'select' : e.tagName === 'TEXTAREA' ? 'textarea' : e.tagName === 'INPUT' && !/button|submit/.test(e.type) ? 'input' : 'button';
    if (sig(e, window) === ref[k]) raw.push(k + ': ' + name(e));
  });
  out.cru = raw.slice(0, 40);

  // alvos de toque pequenos (links dentro de texto corrido não contam)
  out.pequenos = [...document.querySelectorAll('button, a[href], [role=button], [role=tab], select, summary, input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea')]
    .filter(e => { if (!vis(e)) return false; const r = e.getBoundingClientRect();
      if (e.tagName === 'A' && getComputedStyle(e).display === 'inline' && e.closest('p, li, td, span, small')) return false;
      return r.height < 32 || (r.width < 32 && !!(e.innerText || '').trim()); }).slice(0, 40).map(name);

  // texto curto (rótulo de botão/aba/título) quebrado em 3+ linhas de poucas letras cada ("Escolha / o / mundo")
  const quebrados = [];
  document.querySelectorAll('body *').forEach(e => {
    if (!vis(e)) return;
    for (const n of e.childNodes) {
      if (n.nodeType !== 3) continue; const t = n.textContent.replace(/\s+/g, ' ').trim();
      if (t.length < 6 || t.length > 48 || t.indexOf(' ') < 0) continue;
      const r = document.createRange(); r.selectNodeContents(n);
      const tops = new Set([...r.getClientRects()].filter(q => q.width > 1).map(q => Math.round(q.top / 4)));
      if (tops.size >= 3 && t.length / tops.size < 9) { quebrados.push(t.slice(0, 40)); break; }
    }
  });
  out.quebrados = quebrados.slice(0, 10);

  // "Carregando..." parado na tela
  out.carregando = [...document.querySelectorAll('body *')].filter(e => vis(e) && e.children.length === 0 && /^\s*(carregando|loading|aguarde|buscando)\b[^a-z0-9]{0,6}$/i.test(e.textContent || '')).slice(0, 5).map(e => e.textContent.trim());

  // contraste de texto (WCAG)
  const parse = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const bgOf = (e) => { let n = e; while (n && n.nodeType === 1) { const s = getComputedStyle(n);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null; const c = parse(s.backgroundColor);
      if (c && c.a > 0.95) return c; n = n.parentElement; } return { r: 255, g: 255, b: 255, a: 1 }; };
  const ruins = [];
  [...document.querySelectorAll('body *')].filter(e => vis(e) && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1)).slice(0, 400).forEach(e => {
    const s = getComputedStyle(e), fg = parse(s.color), bg = bgOf(e); if (!fg || !bg) return;
    const a = fg.a; const f2 = { r: fg.r * a + bg.r * (1 - a), g: fg.g * a + bg.g * (1 - a), b: fg.b * a + bg.b * (1 - a) };
    const L1 = lum(f2), L2 = lum(bg), ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const px = parseFloat(s.fontSize), grande = px >= 24 || (px >= 18.66 && parseInt(s.fontWeight) >= 700);
    if (ratio < (grande ? 3 : 4.5)) ruins.push(ratio.toFixed(1) + ':1 "' + (e.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 30) + '"');
  });
  out.contraste = ruins.slice(0, 40);

  out.sem_rotulo = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=checkbox]):not([type=radio]), select, textarea')].filter(e => {
    if (!vis(e)) return false; if (e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.getAttribute('title')) return false;
    if (e.closest('label')) return false; return !(e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]')); }).length;
  out.img_sem_alt = [...document.querySelectorAll('img')].filter(e => vis(e) && !e.hasAttribute('alt')).length;
  return out;
}"""


def analyze(measures: Dict[str, Dict[str, Any]], page: str) -> List[Dict[str, Any]]:
    """measures: {'celular': {...}, 'tablet': {...}, 'desktop': {...}} -> achados no formato da sonda (severity/kind/page/msg)."""
    f: List[Dict[str, Any]] = []
    add = lambda sev, kind, msg: f.append({"severity": sev, "kind": kind, "page": page, "msg": msg})
    dsk, cel = measures.get("desktop") or {}, measures.get("celular") or {}
    for vp, m in measures.items():
        if m.get("overflow", 0) > OVERFLOW_TOL:
            w = VIEWPORTS[vp][0]
            add("grave", "overflow_horizontal", f"a página transborda na horizontal em {w} px de largura ({vp}): {m['overflow']} px a mais que a tela"
                + (f"; elementos: {', '.join(m.get('overflow_el', []))}" if m.get("overflow_el") else "") + ". Use grid/flex com min-width:0 e largura em % (não px fixos).")
            break
    cru = dsk.get("cru") or cel.get("cru") or []
    if cru:
        add("grave", "controle_cru", f"{len(cru)} controle(s) com o visual CRU do navegador (sem nenhum estilo): " + "; ".join(cru[:6])
            + f". Use as classes de {CSS_NAME} (ui-btn, ui-field) ou estilize de verdade.")
    pq = cel.get("pequenos") or []
    if len(pq) >= 3:
        add("aviso", "alvo_pequeno", f"{len(pq)} alvo(s) de toque com menos de {TAP_MIN} px de altura no celular: " + ", ".join(pq[:6]) + ". Use min-height de 40 px.")
    qb = cel.get("quebrados") or dsk.get("quebrados") or []
    if qb:
        add("aviso", "texto_quebrado", f"{len(qb)} texto(s) quebrado(s) em 3 ou mais linhas numa coluna estreita: " + ", ".join(qb[:5]) + ". Dê largura ao botão/aba (white-space:nowrap ou flex-wrap).")
    if dsk.get("carregando"):
        add("aviso", "carregando_preso", "o texto " + ", ".join(f'"{x}"' for x in dsk["carregando"][:3]) + " continua na tela depois de carregar. Remova-o quando os dados chegarem (ui-loading só enquanto carrega).")
    ct = dsk.get("contraste") or []
    if ct:
        add("aviso", "contraste_baixo", f"{len(ct)} texto(s) com contraste abaixo do mínimo (4,5:1; 3:1 se grande): " + "; ".join(ct[:4]) + ".")
    if dsk and not dsk.get("meta_viewport", True):
        add("aviso", "sem_meta_viewport", 'falta <meta name="viewport" content="width=device-width, initial-scale=1> (no celular a página aparece minúscula).'.replace('initial-scale=1>', 'initial-scale=1">'))
    if dsk and not dsk.get("titulo", True):
        add("aviso", "sem_titulo", "a página não tem <title>.")
    if dsk and not dsk.get("lang", True):
        add("aviso", "sem_lang", 'a página não declara o idioma (<html lang="pt-BR">).')
    if dsk.get("sem_rotulo"):
        add("aviso", "campo_sem_rotulo", f"{dsk['sem_rotulo']} campo(s) sem rótulo (<label for> ou aria-label).")
    if dsk.get("img_sem_alt"):
        add("aviso", "imagem_sem_alt", f"{dsk['img_sem_alt']} imagem(ns) sem atributo alt.")
    return f


def audit_page(browser, base: str, path: str, settle_ms: int = 1500) -> List[Dict[str, Any]]:
    measures: Dict[str, Dict[str, Any]] = {}
    for vp, (w, h) in VIEWPORTS.items():
        ctx = browser.new_context(viewport={"width": w, "height": h})
        try:
            pg = ctx.new_page()
            try:
                pg.goto(base + path, wait_until="load", timeout=20000)
                try:
                    pg.wait_for_load_state("networkidle", timeout=4000)
                except Exception:
                    pass
                pg.wait_for_timeout(settle_ms)
                measures[vp] = pg.evaluate(MEASURE_JS)
            except Exception:
                continue                                      # falha de navegação já é achado da sonda; aqui só medimos o que abriu
        finally:
            ctx.close()
    return analyze(measures, path) if measures else []


def audit(browser, base: str, paths: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in paths:
        out += audit_page(browser, base, p)
    return out


def render(achados: List[Dict[str, Any]]) -> str:
    """Texto para o avaliador e para o construtor (vazio se está tudo certo)."""
    if not achados:
        return ""
    graves = [a for a in achados if a["severity"] == "grave"]
    avisos = [a for a in achados if a["severity"] != "grave"]
    lines = [f"QUALIDADE DE INTERFACE (medida num navegador de verdade em 390, 768 e 1280 px; base de estilo: {CSS_NAME}):"]
    if graves:
        lines.append("  defeitos GRAVES (a tela não está pronta enquanto existirem):")
        lines += [f"  ✗ [{a['kind']}] {a['page']}: {a['msg']}" for a in graves]
    if avisos:
        lines.append("  avisos:")
        lines += [f"  ! [{a['kind']}] {a['page']}: {a['msg']}" for a in avisos]
    return "\n".join(lines)


def audit_project(project, max_pages: int = 4):
    """Sobe o produto, mede a interface em 3 larguras e derruba. Devolve (achados, erro). Nunca levanta exceção."""
    from . import probe, visual
    why = probe.available()
    if why:
        return [], why
    proc = None
    try:
        proc, port, err = visual.start_product(project)
        if not proc:
            return [], f"o produto não subiu: {err}"
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.firefox.launch(headless=True)
            try:
                return audit(browser, f"http://127.0.0.1:{port}", list(visual.pages(project, limit=max_pages))), ""
            finally:
                browser.close()
    except Exception as e:
        return [], f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        if proc:
            visual.stop(proc)
