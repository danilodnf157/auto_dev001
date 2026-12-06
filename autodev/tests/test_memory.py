"""Memória durável (anti-Alzheimer): decisões fixadas, lições pesquisáveis, memória GLOBAL com padrões, HANDOFF por código.
`agent.run` falso: nenhum token gasto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest
from pathlib import Path

from autodev import cli
from autodev.tests.test_requirements import Base, fenced, task
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.knowledge import context, memory
from autodev.workflow import handoff, planner, requirements, suggestions
from autodev.workflow.runner import PLACEHOLDER


class MemBase(Base):
    def setUp(self):
        super().setUp()
        self.ghome = Path(_tf.mkdtemp(prefix="autodev-ghome-"))
        self._home = memory._home
        memory._home = lambda: self.ghome                      # a memória global do teste não toca a do usuário
        self.sd = self.p.state_dir
        self.sd.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        memory._home = self._home
        super().tearDown()


class ProjectMemoryTest(MemBase):
    def test_dedupe_validacao_e_pin(self):
        a = memory.add(self.sd, "decisao", "Usamos Node http puro, sem framework", why="builder fraco quebra dependências")
        self.assertEqual(memory.add(self.sd, "decisao", "usamos  node HTTP puro sem framework!"), a)       # mesmo texto normalizado
        self.assertIsNone(memory.add(self.sd, "decisao", "curto"))
        self.assertIsNone(memory.add(self.sd, "invalido", "texto grande o bastante para valer"))
        memory.add(self.sd, "decisao", "Usamos Node http puro, sem framework", pin=True)
        self.assertTrue(memory.load(self.sd)[0]["pin"])
        self.assertEqual(len(memory.load(self.sd)), 1)

    def test_recall_acha_licao_antiga_no_meio_de_muitas_e_fixadas_sempre_entram(self):
        memory.add(self.sd, "decisao", "A home é o editor de jogos; nunca um painel do AutoDev", source="dono", pin=True)
        memory.add(self.sd, "licao", "Tela de inspector falhou porque o contrato esperava onChange e não oninput", tags=["inspector"])
        for i in range(40):                                         # 40 lições posteriores: as 'últimas 8 linhas' jamais mostrariam a antiga
            memory.add(self.sd, "licao", f"Lição irrelevante número {i} sobre cores do botão de exportação {i}")
        out = memory.recall(self.sd, "inspector onChange oninput editar propriedades")
        self.assertIn("onChange", out)
        self.assertIn("nunca um painel do AutoDev", out)            # fixada entra mesmo sem afinidade
        self.assertNotIn("número 7 ", out)
        self.assertLessEqual(len(memory.recall(self.sd, "botão", budget=300)), 300)

    def test_so_o_dono_revoga_decisao_do_dono_e_modelo_substitui_a_propria(self):
        d = memory.add(self.sd, "decisao", "Tudo deve exportar para HTML único", source="dono", pin=True)
        m = memory.add(self.sd, "decisao", "Salvar jogos em localStorage por padrão", source="plano")
        self.assertFalse(memory.supersede(self.sd, d, "modelo discorda"))
        self.assertTrue(memory.supersede(self.sd, m, "trocado por IndexedDB"))
        self.assertEqual([i["id"] for i in memory.load(self.sd)], [d])
        self.assertTrue(memory.unpin(self.sd, d))                     # o dono (CLI/painel) revoga
        self.assertEqual(memory.load(self.sd), [])
        self.assertEqual(len(memory.load(self.sd, active_only=False)), 2)   # histórico preservado

    def test_licao_de_falha_vai_para_memoria_exceto_problema_de_infra(self):
        from autodev.core.store import Store
        st = Store(self.sd, "proj")
        st.add_lesson("T-001 (Tela X) falhou: o teste exige elemento #x que a página não tem", ["public/x.html"])
        st.add_lesson("T-002 (Tela Y) falhou: status=ERROR invalid model selection model foo is not recognized as a known model")
        st.add_lesson("T-003 falhou: Individual quota reached. Resets in 4m10s")
        got = memory.load(self.sd)
        self.assertEqual(len(got), 1); self.assertIn("elemento #x", got[0]["text"]); self.assertIn("x", got[0]["tags"])
        self.assertEqual(len(st.lessons().splitlines()), 3)           # lessons.md continua com tudo

    def test_decisoes_propostas_pelo_modelo_sao_validadas(self):
        r = self.runner(PLANEJADOR=[""])
        old = memory.add(self.sd, "decisao", "Persistência em arquivo JSON simples", source="plano")
        ids = memory.record_from_model(self.p, r.store, {"decisions": [
            {"kind": "decisao", "text": "Persistência em IndexedDB no navegador", "why": "JSON local não existe no browser", "tags": ["save"], "supersede": [old]},
            {"kind": "coisa", "text": "x"}, "lixo", {"text": ""}]}, "plano")
        self.assertEqual(len(ids), 1)
        self.assertEqual([i["id"] for i in memory.load(self.sd)], ids)
        self.assertEqual(memory.record_from_model(self.p, r.store, {"decisions": "não é lista"}, "plano"), [])

    def test_backfill_e_fatos_sao_idempotentes(self):
        (self.sd / "lessons.md").write_text("- 2026-11-24: T-009 falhou: contrato do save diverge do teste\n")
        (self.sd / "goal.txt").write_text("Faça um editor de jogos com modo manual e por IA")
        self.assertGreaterEqual(memory.backfill(self.p), 2); memory.facts(self.p)
        n = len(memory.load(self.sd))
        memory.backfill(self.p); memory.facts(self.p)
        self.assertEqual(len(memory.load(self.sd)), n)
        kinds = {i["kind"]: i for i in memory.load(self.sd)}
        self.assertTrue(any(i["pin"] and i["source"] == "dono" for i in memory.load(self.sd)))
        self.assertIn("fato", kinds)
        self.assertNotIn("2026-11-24", " ".join(i["text"] for i in memory.load(self.sd) if i["kind"] == "licao"))   # data do arquivo não vira texto


class GlobalMemoryTest(MemBase):
    def test_semente_do_repositorio_ja_ensina_projeto_novo(self):
        out = memory.grecall("Quero um editor web com chave de API de IA e modo manual")
        self.assertIn("Testar conexão", out)
        self.assertIn("PADRÃO", memory.grecall("protótipo web em node com servidor e páginas", kinds=["padrao"]))
        self.assertEqual(memory.grecall("xyzzy quux"), "")                           # sem afinidade: nada

    def test_global_recusa_caminho_local_e_segredo_e_promove_so_o_geral(self):
        self.assertIsNone(memory.gadd("licao", "O arquivo /home/usuario/Área de Trabalho/x.js quebrou a suíte do projeto"))
        self.assertIsNone(memory.gadd("licao", "A chave sk-abcdefghijklmnopqrstu vazou no log do servidor"))
        self.assertTrue(memory.gadd("licao", "Valide a chave antes de salvar e mostre o erro do provedor", tags=["chave"]))
        self.assertEqual(len([i for i in memory.gload() if i["source"] != "semente"]), 1)

    def test_promocao_valida_grava_e_nao_repete_sem_novidade(self):
        for i in range(4):
            memory.add(self.sd, "licao", f"Aprendizado do projeto número {i} sobre contrato de teste e fixtures")
        r = self.runner(DESTILADOR=[""])
        bad = fenced({"licoes": [{"text": "Veja /home/usuario/proj/x.js que quebrou", "why": "w"}]})
        good = fenced({"licoes": [{"text": "Contratos de teste globais conflitam entre tarefas: prefira testes por tarefa", "why": "T-031", "tags": ["teste"]}],
                       "padrao": {"nome": "editor web zero-deps", "quando": "protótipos web com servidor node", "estrutura": "src/server.js + public/ + tests/*.test.js"}})
        agent.run = lambda prompt, cwd, model, timeout=0, on_event=None: AgentResult(True, [bad, good][min(len(calls), 1)], 0.1, 5) if calls.append(1) is None else None
        calls = []
        n, why = memory.promote(self.p, r.store, agent, planner._ask)
        self.assertEqual((n, why), (2, ""), why)                                    # a 1ª resposta foi recusada pelo validador, a 2ª entrou
        gl = [i for i in memory.gload() if i["source"] == "projeto:" + self.p.name]
        self.assertEqual({i["kind"] for i in gl}, {"licao", "padrao"})
        n2, why2 = memory.promote(self.p, r.store, agent, planner._ask)
        self.assertEqual(n2, 0); self.assertIn("não mudou", why2)                   # idempotente

    def test_poucas_memorias_nao_gastam_turno(self):
        r = self.runner(DESTILADOR=[""])
        memory.add(self.sd, "licao", "Uma única lição do projeto, ainda sem massa")
        self.assertEqual(memory.promote(self.p, r.store, agent, planner._ask)[0], 0)
        self.assertEqual(agent.run.prompts, [])


class InjectionTest(MemBase):
    def test_planejador_recebe_memoria_do_projeto_e_global_e_grava_decisao(self):
        self.seed_matrix(n=10, core=3, idea="Editor de jogos web com chave de API de IA")
        memory.add(self.sd, "decisao", "Salvar jogos no navegador com IndexedDB", source="dono", pin=True)
        r = self.runner(PLANEJADOR=[fenced({"tasks": [task("a", "R-01")], "decisions": [
            {"kind": "regra", "text": "Todo módulo do editor exporta funções puras testáveis sem DOM", "why": "testes node sem navegador", "tags": ["editor"]}]})])
        created, errs = planner.plan(self.p, r.store, agent, "Editor de jogos web com chave de API de IA", 5)
        self.assertEqual(errs, [])
        prompt = agent.run.prompts[0][1]
        self.assertIn("MEMÓRIA DESTE PROJETO", prompt); self.assertIn("IndexedDB", prompt)
        self.assertIn("MEMÓRIA GLOBAL", prompt); self.assertIn("Testar conexão", prompt)
        self.assertIn('"decisions"', prompt)
        self.assertTrue(any("funções puras" in i["text"] for i in memory.load(self.sd)))

    def test_executor_recebe_decisoes_fixadas_no_pacote_de_contexto(self):
        memory.add(self.sd, "decisao", "A home é o produto do usuário; nunca mostrar estado do AutoDev", source="dono", pin=True)
        memory.add(self.sd, "licao", "Salvar jogo falhou porque o contrato usava save() e o teste esperava saveGame()", tags=["save"])
        r = self.runner(PLANEJADOR=[""])
        t = {"id": "T-1", "title": "Botão salvar jogo", "goal": "salvar", "files": ["src/save.js"], "spec": ["saveGame grava"]}
        pack = context.build_pack(self.p, self.dir, r.store, t)
        self.assertIn("A home é o produto do usuário", pack); self.assertIn("saveGame()", pack)

    def test_sugestao_do_dono_vira_decisao_fixada(self):
        self.seed_matrix(n=10, core=3)
        suggestions.add(self.p, "Quero desfazer e refazer no editor")
        r = self.runner(PLANEJADOR=[fenced({"tasks": [task("a", "R-11")]})])
        suggestions.ingest(self.p, r.store, agent, lambda *_: None)
        m = [i for i in memory.load(self.sd) if i["source"] == "dono"]
        self.assertTrue(m and m[0]["pin"] and "desfazer" in m[0]["text"])


class HandoffTest(MemBase):
    def test_handoff_traz_mandato_requisitos_fila_falhas_e_decisoes(self):
        self.seed_matrix(n=10, core=3, idea="Faça o produto X completo")
        memory.add(self.sd, "decisao", "Servidor Node http sem dependências", source="dono", pin=True)
        r = self.runner(PLANEJADOR=[""])
        planner.enqueue(r.store, [{**task("a"), "kind": "build"}], origin="t")
        tid = r.store.tasks()[0]["id"]; r.store.update(tid, status="failed", error="o teste exige #botao inexistente")
        suggestions.add(self.p, "Quero modo escuro")
        text = handoff.handoff(self.p, r.store)
        for needle in ("Faça o produto X completo", "0/10 atendidos", "NÃO está pronto", "FALHOU " + tid, "#botao inexistente", "Servidor Node http", "Quero modo escuro", "autodev"):
            self.assertIn(needle, text)
        self.assertEqual((self.sd / "HANDOFF.md").read_text(), text)

    def test_goal_grava_handoff_memoria_do_mandato_e_fatos(self):
        r = self.runner(**{"EXTRATOR DE REQUISITOS": [fenced({"requirements": [
            {"id": f"R-{i:02d}", "titulo": f"Capacidade {i}", "cenario": f"abrir a tela {i} e ver o resultado {i}", "prioridade": "core" if i < 3 else "extra"} for i in range(1, 11)]})],
            "PLANEJADOR": [AgentResult(False, "", 0.1, error="boom")]})
        res = r.goal("Faça um editor de jogos", rounds=1)
        self.assertIn("NÃO PLANEJADO", res["summary"])                               # mesmo falhando, a memória e o handoff existem
        self.assertTrue((self.sd / "HANDOFF.md").exists())
        mem = memory.load(self.sd)
        self.assertTrue(any(i["pin"] and "editor de jogos" in i["text"] for i in mem))
        self.assertTrue(any(i["kind"] == "fato" for i in mem))


class LedgerAndSeedTest(MemBase):
    def test_livro_de_motores_lista_entregas_erros_meus_e_limites(self):
        self.seed_matrix(n=10, core=3)
        r = self.runner(PLANEJADOR=[""])
        planner.enqueue(r.store, [task("a"), task("b"), task("c")], origin="t")
        ids = [t["id"] for t in r.store.tasks()]
        r.store.update(ids[0], status="done", commit="abc1234")
        r.store.event("task_done", task=ids[0], commit="abc1234", model="gemini-3.8-flash-high", attempt=2, tests="OK — 12/12 testes")
        r.store.add_lesson(f"{ids[0]} só passou na tentativa 2 (gemini). Primeiro erro: o teste esperava saveGame() e o código exportava save()")
        r.store.update(ids[1], status="failed", error="o contrato conflita com outro teste global")
        text = handoff.ledger(self.p, r.store)
        for needle in ("Entregues (1)", "abc1234", "OK — 12/12 testes", "2/gemini-3.8-flash-high", "Erros meus", "saveGame()", "Limites (ditos de cara)", ids[1], "conflita com outro teste"):
            self.assertIn(needle, text)
        self.assertEqual((self.sd / "MOTORES.md").read_text(), text)
        self.assertIn("MOTORES.md", handoff.handoff(self.p, r.store))                     # o handoff aponta para o livro

    def test_semente_traz_a_arquitetura_do_archi2_e_nao_a_atribui_ao_autodev(self):
        seed = {i["id"]: i for i in memory._fold(memory.SEED)}
        archi = [i for i in seed.values() if "archi2" in i["tags"] and i["kind"] == "padrao"]
        self.assertGreaterEqual(len(archi), 3)
        blob = " ".join(i["text"] for i in archi)
        for needle in ("app.js", "sem build", "fallback", "validador", "estudo-motor", "vocabulário fechado"):
            self.assertIn(needle, blob.lower())
        self.assertNotIn("arquitetura do AutoDev 2", " ".join(i["text"] for i in seed.values()))
        out = memory.grecall("protótipo de editor web com IA e arquitetura do archi2 sem chave de API")
        self.assertIn("Archi2", out)
        self.assertEqual(len({i["id"] for i in seed.values()}), len(seed))               # ids únicos


class AppMemoryTest(MemBase):
    def test_painel_fixa_lista_e_revoga_decisao(self):
        from autodev.app import server as appserver
        h = appserver.Harness(Path(self.tmp.name))
        self.assertFalse(h.memory_add("proj", "curto")["ok"])
        r = h.memory_add("proj", "O produto precisa funcionar offline depois de carregado")
        self.assertTrue(r["ok"])
        st = h.state("proj")
        self.assertEqual([m["id"] for m in st["memory"]], [r["id"]]); self.assertTrue(st["memory"][0]["pin"])
        self.assertGreaterEqual(st["globalMemory"], 17)
        self.assertTrue(h.memory_revoke("proj", r["id"])["ok"])
        self.assertEqual(h.state("proj")["memory"], [])


class CliAndDetectorTest(MemBase):
    def test_cli_memory_add_show_search_revoke(self):
        import io, contextlib
        def run(*a):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(["-C", str(self.dir), "memory", *a])
            return code, buf.getvalue()
        code, out = run("add", "Sempre exportar o jogo como HTML único", "--why", "o dono quer compartilhar")
        self.assertEqual(code, 0); mid = out.strip()
        self.assertIn("HTML único", run("show")[1]); self.assertIn("HTML único", run("search", "exportar jogo html")[1])
        code, out = run("add", "regra global sem segredo mas com /home/usuario/x", "--global")
        self.assertEqual(code, 1)
        self.assertEqual(run("revoke", mid)[1].strip(), "ok"); self.assertNotIn("HTML único", run("show")[1])

    def test_detector_de_stub_nao_confunde_atributo_placeholder_de_ui(self):
        ok = ['<input id="k" type="password" placeholder="Chave da API">', 'el.placeholder = "x"', "input::placeholder{color:red}",
              '{ placeholder: "a" }', "i.setAttribute('placeholder','x')"]
        bad = ["// TODO fix", "return placeholder;", "# placeholder implementation", 'throw new Error("not implemented")', "  stub()"]
        self.assertEqual([bool(PLACEHOLDER.search(x)) for x in ok], [False] * 5)
        self.assertEqual([bool(PLACEHOLDER.search(x)) for x in bad], [True] * 5)


if __name__ == "__main__":
    unittest.main()
