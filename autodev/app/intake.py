"""ENTRADAS DO DONO E DO PRODUTO: caixa de sugestões, memória/decisões, feedback do botão do produto e erros da própria tela."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Dict, List, Tuple

from autodev.core.store import Store
from autodev.knowledge import memory
from autodev.workflow import blackbox, suggestions


class Intake:
    def suggest(self, name: str, text: str) -> Dict[str, Any]:
        """Caixa de sugestões: guarda na hora, mesmo com o AutoDev trabalhando; ele planeja entre uma tarefa e outra."""
        p = self.project(name)
        try:
            item = suggestions.add(p, text)
        except ValueError as e:
            return {"ok": False, "erro": str(e)}
        Store(p.state_dir, p.name).event("sugestao_recebida", id=item["id"], texto=item["text"][:160])
        return {"ok": True, "item": item, "rodando": self.runner(p)["running"]}

    def memory_add(self, name: str, text: str, kind: str = "decisao") -> Dict[str, Any]:
        """O dono fixa uma decisão/regra: entra em TODA tarefa e plano daqui pra frente (e só o dono revoga)."""
        p = self.project(name)
        mid = memory.add(p.state_dir, kind if kind in ("decisao", "regra") else "decisao", text, source="dono", pin=True)
        if not mid:
            return {"ok": False, "erro": "texto curto demais (mínimo 12 caracteres)"}
        Store(p.state_dir, p.name).event("memoria_gravada", itens=mid, fonte="dono")
        return {"ok": True, "id": mid}

    def memory_revoke(self, name: str, mid: str) -> Dict[str, Any]:
        return {"ok": memory.unpin(self.project(name).state_dir, mid)}

    def suggest_retry(self, name: str, sid: str) -> Dict[str, Any]:
        return {"ok": suggestions.retry(self.project(name), sid)}

    # ---------- feedback do PRÓPRIO harness (mesmo contrato do produto) ----------
    def feedback_save(self, body: Dict[str, Any], key: str, ip: str) -> Tuple[int, Dict[str, Any]]:
        now = time.time()
        marks = [t for t in self.rate.get(ip, []) if now - t < 3600]
        if len(marks) >= 60:
            return 429, {"erro": "muitos envios"}
        self.rate[ip] = marks + [now]
        text = str(body.get("text", "")).strip()
        if not text or len(text) > 8000:
            return 400, {"erro": "texto vazio ou maior que 8000 caracteres"}
        if len(json.dumps(body.get("state", None))) > 2 * 1024 * 1024:
            return 413, {"erro": "estado grande demais"}
        shot = body.get("screenshot")
        shot = shot if isinstance(shot, str) and re.match(r"data:image/(jpeg|png|webp);base64,", shot) and len(shot) < 400000 else None
        base = {"text": text, "expected": str(body.get("expected", ""))[:2000], "page": str(body.get("page", ""))[:200],
                "screen": body.get("screen") if isinstance(body.get("screen"), dict) else {}, "state": body.get("state"), "screenshot": shot}
        self.fb_dir.mkdir(parents=True, exist_ok=True)
        sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
        fid = body.get("id")
        if fid:
            if not re.fullmatch(r"fb-\d{14}-[a-f0-9]{6}", str(fid)) or not (self.fb_dir / f"{fid}.json").exists():
                return 404, {"erro": "feedback não existe"}
            cur = json.loads((self.fb_dir / f"{fid}.json").read_text())
            if not key or not hmac.compare_digest(sha(key), cur["keyHash"]):
                return 403, {"erro": "chave inválida"}
            cur.update(base); cur["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            (self.fb_dir / f"{fid}.json").write_text(json.dumps(cur, indent=2, ensure_ascii=False))
            return 200, {"id": fid, "atualizado": True}
        fid = f"fb-{time.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3)}"
        k = secrets.token_hex(16)
        rec = {"id": fid, "status": "novo", "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "keyHash": sha(k), "tasks": [], **base}
        proj = (base["state"] or {}).get("project") if isinstance(base["state"], dict) else None
        if proj in self.projects() and now - self.last_box > 20:      # tudo já fica na caixa-preta
            self.last_box = now
            try:
                rec["blackbox"] = blackbox.bundle(self.project(proj), f"feedback-{fid[-6:]}").name
            except Exception as e:
                rec["blackbox"] = f"falhou: {e}"
        (self.fb_dir / f"{fid}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
        return 200, {"id": fid, "key": k}

    def feedback_list(self) -> List[Dict[str, Any]]:
        out = []
        for f in sorted(self.fb_dir.glob("fb-*.json"), reverse=True) if self.fb_dir.exists() else []:
            j = json.loads(f.read_text())
            out.append({"id": j["id"], "status": j["status"], "created": j["created"], "text": j["text"][:200], "blackbox": j.get("blackbox")})
        return out

    def ui_error(self, body: Dict[str, Any]) -> None:
        self.err_log.parent.mkdir(parents=True, exist_ok=True)
        with self.err_log.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {json.dumps(body, ensure_ascii=False)[:1500]}\n")
