"""AGENTE SOBRE O DEEPSEEK: o mesmo laço de ferramentas do Groq/SenseNova (`groq_agent.run_loop`), com o que é próprio do DeepSeek:

  - DINHEIRO, não cota: cada resposta tem o custo calculado pela tabela oficial (cache acertado x perdido x saída; metade fora do pico) e vai para
    o gasto do dia e para o resultado da tentativa (`AgentResult.cost`); a tela mostra o dólar da tarefa. Saldo zerado (402) tira a chave da
    rotação até o saldo voltar (a conferência de saldo é uma chamada grátis, feita pelo ping);
  - CACHE de prefixo: prompt de sistema e ferramentas são fixos e o histórico só cresce no fim; o histórico NÃO é enxugado (limite de 900 mil
    caracteres contra 1 milhão de tokens de contexto), porque reescrever o meio do histórico derrubaria o cache e custaria ~50x mais por token;
  - RACIOCÍNIO: `reasoning_content` volta inteiro nas chamadas seguintes (exigência da API com ferramentas); o esforço (`reasoning_effort`)
    vem da fase e da tentativa (pesquisa: baixo; código com o modelo forte depois de 2 falhas: máximo);
  - 429 = concorrência da conta: espera curta e repete; só depois cede a vez ao próximo motor."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from autodev.engines import base
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groq_agent, groqkeys

LIMIT_CHARS = 360_000          # ~100 mil tokens: acima disso as saídas antigas são mascaradas EM LOTE (ver groq_agent._trim); abaixo, o cache de prefixo segue intacto


def _chat(messages: List[Dict[str, Any]], models: List[str], deadline: float, emit: Callable[[Dict], None]
          ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional["base.AgentResult"]]:
    tried: set = set()
    net_fail = conc = 0
    t0 = time.time()
    ctx = base.get_context()
    model = models[0]
    tier = "pro" if model == deepseekkeys.load()["models"]["pro"] else "flash"
    effort = deepseekkeys.effort_for(ctx.get("phase"), tier, int(ctx.get("attempt") or 1))
    while True:
        if base._STOP.is_set():
            return None, None, base.AgentResult(False, "", 0, error="interrompido pelo usuário")
        pick = deepseekkeys.pick(exclude=tried)
        k = pick["key"]
        if k is None:
            wait = pick["wait"]
            if 0 < wait <= 30 and time.time() + wait < deadline:
                groq_agent._sleep(wait + 0.5)
                continue
            keys = deepseekkeys.load()["keys"]
            why = "nenhuma chave DeepSeek cadastrada" if not keys else "sem saldo ou chave inválida em todas as chaves DeepSeek (o saldo é conferido de graça a cada minuto)"
            return None, None, groq_agent._quota(f"limite de uso (quota) esgotado: {why}", t0, wait or 900, 0)
        label = k.get("label") or k["id"]
        payload = {"model": model, "messages": messages, "tools": groq_agent.TOOLS, "tool_choice": "auto", "max_tokens": deepseekkeys.OUT_CAP,
                   "reasoning_effort": effort}
        st, h, body = deepseekkeys.http("POST", "/chat/completions", k["key"], payload, timeout=max(5.0, min(600.0, deadline - time.time())))
        if st == 200:
            try:
                data = json.loads(body)
                data["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                return None, None, base.AgentResult(False, "", 0, error="resposta inválida do DeepSeek: " + groqkeys.redact(body[:200]))
            u = data.get("usage") or {}
            data["_model"], data["_key"] = model, label
            data["_cost"] = deepseekkeys.note_ok(k["id"], model, u, phase=ctx.get("phase"))
            data["_hit"] = int(u.get("prompt_cache_hit_tokens") or 0)
            return data, None, None
        if st == 402:
            deepseekkeys.mark_broke(k["id"], "sem saldo (402 Insufficient Balance)")
            tried.add(k["id"])
            emit({"tipo": "cota", "resumo": f"DeepSeek: {label} está sem saldo (402) — {'trocando de chave' if len(deepseekkeys.load()['keys']) > 1 else 'recarregue em platform.deepseek.com; o saldo é conferido sozinho'}"})
            continue
        if st == 401:
            deepseekkeys.kill(k["id"], "o DeepSeek recusou a chave (401)")
            tried.add(k["id"])
            emit({"tipo": "erro", "resumo": f"DeepSeek: {label} foi recusada (401) — marcada como inválida"})
            continue
        if st == 429:                                           # concorrência da conta (não é saldo): espera curta, tenta de novo
            conc += 1
            if conc > len(deepseekkeys.CONCURRENCY_WAIT):
                return None, None, base.AgentResult(False, "", 0, error="deepseek: concorrência da conta no limite (429)", quota=True, infra="rede", retry_after=60)
            w = deepseekkeys.CONCURRENCY_WAIT[conc - 1]
            emit({"tipo": "cota", "resumo": f"DeepSeek: concorrência da conta no limite (429); repito em {w}s"})
            groq_agent._sleep(w)
            continue
        if st == 404 or (st == 400 and re.search(r"model.{0,60}(not found|does not exist|not supported)|model_not_found", body, re.I)):
            return None, None, base.AgentResult(False, "", 0, error=f"deepseek: o modelo {model} não existe nesta conta: {groqkeys.error_text(body, st)}",
                                                 quota=True, infra="modelo", retry_after=3600)
        if st == 400 and re.search(r"tool|function|argument|json", body, re.I):
            return None, groqkeys.error_text(body, st), None
        if st == 0 or st >= 500 or st == 403:
            net_fail += 1
            if net_fail >= 3:
                msg = f"deepseek: serviço/rede instável ({st or 'sem resposta'}): {groqkeys.error_text(body, st)}"
                return None, None, base.AgentResult(False, "", 0, error=msg, quota=True, infra="rede", retry_after=30)
            groq_agent._sleep(min(2 * net_fail, 5))
            continue
        return None, None, base.AgentResult(False, "", 0, error=f"deepseek: erro {st}: {groqkeys.error_text(body, st)}")


def call_deepseek(prompt: str, cwd: Path, model: str, timeout: int = 900, on_event: Optional[Callable[[Dict], None]] = None) -> "base.AgentResult":
    name = model.split(":", 1)[1] if model.startswith("deepseek:") else model
    return groq_agent.run_loop(prompt, cwd, name, timeout, on_event, prefix="deepseek:", label="deepseek", chat=_chat, pool=[name],
                               limit_chars=LIMIT_CHARS, keep_reasoning=True, budget=deepseekkeys.budget_for(base.get_context().get("phase")))
