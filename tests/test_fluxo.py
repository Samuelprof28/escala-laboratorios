"""Testes de ponta a ponta. Sobem a aplicação com um banco temporário e usam a API via HTTP.

A classe TestFluxo roda contra o servidor próprio (http.server) e a TestFluxoWSGI repete
os mesmos testes contra a aplicação WSGI usada na hospedagem online.
"""
import http.cookiejar
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["ESCALA_ADMIN_EMAIL"] = "mod@teste.local"
os.environ["ESCALA_ADMIN_SENHA"] = "senha-moderador-1"
os.environ["ESCALA_LOG"] = "0"

import server  # noqa: E402


class Cliente:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, metodo, caminho, corpo=None, tipo="application/json"):
        dados = json.dumps(corpo).encode() if corpo is not None else None
        r = urllib.request.Request(self.base + caminho, data=dados, method=metodo)
        if dados is not None:
            r.add_header("Content-Type", tipo)
        try:
            with self.op.open(r) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def get(self, caminho):
        return self.req("GET", caminho)

    def post(self, caminho, corpo=None):
        return self.req("POST", caminho, corpo if corpo is not None else {})


class _Silencioso(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class TestFluxo(unittest.TestCase):
    usar_wsgi = False

    @classmethod
    def setUpClass(cls):
        cls._db_original = server.DB_PATH
        server.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
        server.iniciar_banco()
        if cls.usar_wsgi:
            cls.srv = make_server("127.0.0.1", 0, server.aplicacao_wsgi, handler_class=_Silencioso)
        else:
            cls.srv = server.criar_servidor("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        server.DB_PATH = cls._db_original

    # ---- auxiliares
    def dia_util(self, dias):
        """Primeira data útil (sem fim de semana, feriado ou dia sem aula) a partir de hoje + dias."""
        con = server.conectar()
        try:
            d = server.hoje() + timedelta(days=dias)
            while d.weekday() > 4 or d.isoformat() in server.feriados_periodo(con, d, d):
                d += timedelta(days=1)
            return d.isoformat()
        finally:
            con.close()

    def novo_professor(self, nome, email):
        c = Cliente(self.base)
        st, r = c.post("/api/cadastro", {"nome": nome, "email": email, "senha": "senha-forte-1"})
        self.assertEqual(st, 201, r)
        return c

    def moderador(self):
        c = Cliente(self.base)
        st, r = c.post("/api/login", {"email": "mod@teste.local", "senha": "senha-moderador-1"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["usuario"]["papel"], "moderador")
        return c

    def corpo(self, lab, tipo, aulas, dia, **extra):
        base = {"laboratorio_id": lab, "tipo_id": tipo, "data": dia, "aulas": aulas,
                "professor": "Prof. Teste", "componente": "Programação Web", "turma": "3º A"}
        base.update(extra)
        return base

    def corpo_sem_data(self, *args, **kw):
        c = self.corpo(*args, **kw)
        del c["data"]
        return c

    def lab_e_tipo(self, indice_lab=0, indice_tipo=0):
        cfg = Cliente(self.base).get("/api/config")[1]
        return cfg["laboratorios"][indice_lab]["id"], cfg["tipos"][indice_tipo]["id"]

    # ---- testes
    def test_01_config_tem_grade_e_laboratorios(self):
        st, cfg = Cliente(self.base).get("/api/config")
        self.assertEqual(st, 200)
        aulas = [g for g in cfg["grade"] if g["tipo"] == "aula"]
        self.assertEqual([a["inicio"] for a in aulas], ["07:15", "08:05", "08:55", "10:05", "10:55", "11:45"])
        self.assertEqual(aulas[-1]["fim"], "12:30")
        intervalo = [g for g in cfg["grade"] if g["tipo"] == "intervalo"][0]
        self.assertEqual((intervalo["inicio"], intervalo["fim"]), ("09:45", "10:05"))
        self.assertEqual(len(cfg["tipos"]), 7)
        self.assertGreaterEqual(len(cfg["laboratorios"]), 2)
        self.assertEqual(cfg["hoje"], server.hoje().isoformat())

    def test_02_fluxo_completo(self):
        lab, tipo = self.lab_e_tipo()
        lab2, _ = self.lab_e_tipo(1)
        prof = self.novo_professor("Ana Souza", "ana@teste.local")
        mod = self.moderador()
        dia = self.dia_util(5)

        st, r = prof.post("/api/solicitacoes", self.corpo(
            lab, tipo, [1, 2], dia, professor="Ana Souza", componente="Banco de Dados"))
        self.assertEqual(st, 201, r)
        self.assertEqual(r["total_datas"], 1)
        sid = r["id"]

        publico = Cliente(self.base)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertEqual(st, 200)
        self.assertEqual([x for x in esc["reservas"] if x["data"] == dia], [])
        st, esc_prof = prof.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertTrue(any(x["estado"] == "pendente_minha" for x in esc_prof["reservas"]))

        self.assertEqual(prof.get("/api/moderacao")[0], 403)
        self.assertEqual(publico.get("/api/moderacao")[0], 401)

        st, lista = mod.get("/api/moderacao?status=pendente")
        self.assertTrue(any(s["id"] == sid for s in lista["solicitacoes"]))
        st, r = mod.post(f"/api/moderacao/{sid}", {"acao": "aprovar"})
        self.assertEqual((st, r["status"]), (200, "aprovada"), r)

        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        reservas = [x for x in esc["reservas"] if x["data"] == dia]
        self.assertEqual(sorted(x["aula"] for x in reservas), [1, 2])
        self.assertEqual(reservas[0]["professor"], "Ana Souza")
        self.assertEqual(reservas[0]["componente"], "Banco de Dados")
        self.assertEqual(reservas[0]["estado"], "aprovada")
        self.assertFalse(reservas[0]["semanal"])

        outro = self.novo_professor("Bruno Lima", "bruno@teste.local")
        st, r = outro.post("/api/solicitacoes", self.corpo(lab, tipo, [2, 3], dia))
        self.assertEqual(st, 409, r)
        self.assertEqual(r["conflitos"][0]["aula"], 2)
        self.assertEqual(r["conflitos"][0]["data"], dia)

        self.assertEqual(outro.post("/api/solicitacoes", self.corpo(lab, tipo, [4, 5], dia))[0], 201)
        self.assertEqual(outro.post("/api/solicitacoes", self.corpo(lab2, tipo, [1, 2], dia))[0], 201)

        self.assertEqual(prof.post(f"/api/solicitacoes/{sid}/cancelar")[0], 200)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertEqual([x for x in esc["reservas"] if x["data"] == dia and x["aula"] in (1, 2)], [])
        st, minhas = prof.get("/api/solicitacoes/minhas")
        self.assertEqual(minhas["solicitacoes"][0]["status"], "cancelada")

    def test_03_conflito_na_aprovacao(self):
        lab, tipo = self.lab_e_tipo(0, 1)
        dia = self.dia_util(9)
        a = self.novo_professor("Carla Dias", "carla@teste.local")
        b = self.novo_professor("Diego Reis", "diego@teste.local")
        mod = self.moderador()
        st, ra = a.post("/api/solicitacoes", self.corpo(lab, tipo, [6], dia))
        st, rb = b.post("/api/solicitacoes", self.corpo(lab, tipo, [6], dia))
        self.assertEqual(st, 201)
        self.assertEqual(mod.post(f"/api/moderacao/{ra['id']}", {"acao": "aprovar"})[0], 200)
        st, r = mod.post(f"/api/moderacao/{rb['id']}", {"acao": "aprovar"})
        self.assertEqual(st, 409, r)
        st, lista = mod.get("/api/moderacao?status=pendente")
        item = [s for s in lista["solicitacoes"] if s["id"] == rb["id"]][0]
        self.assertTrue(item["conflitos"])
        self.assertEqual(mod.post(f"/api/moderacao/{rb['id']}", {"acao": "recusar"})[0], 400)
        st, _ = mod.post(f"/api/moderacao/{rb['id']}", {"acao": "recusar", "motivo": "Horário já ocupado."})
        self.assertEqual(st, 200)
        st, minhas = b.get("/api/solicitacoes/minhas")
        self.assertEqual(minhas["solicitacoes"][0]["motivo"], "Horário já ocupado.")
        self.assertEqual(mod.post(f"/api/moderacao/{rb['id']}", {"acao": "aprovar"})[0], 409)

    def test_04_validacoes(self):
        lab, tipo = self.lab_e_tipo()
        p = self.novo_professor("Elisa Prado", "elisa@teste.local")
        dia = self.dia_util(20)
        hoje = server.hoje()
        sabado = hoje + timedelta(days=(5 - hoje.weekday()) % 7 or 7)
        casos = [
            self.corpo(lab, tipo, [1], sabado.isoformat()),
            self.corpo(lab, tipo, [1], (hoje - timedelta(days=1)).isoformat()),
            self.corpo(lab, tipo, [1], (hoje + timedelta(days=400)).isoformat()),
            self.corpo(lab, tipo, [7], dia),
            self.corpo(lab, tipo, [], dia),
            self.corpo(lab, tipo, [True], dia),
            self.corpo(lab, tipo, [1], dia, professor="A"),
            self.corpo(lab, tipo, [1], dia, componente=""),
            self.corpo(lab, 9999, [1], dia),
            self.corpo(9999, tipo, [1], dia),
            self.corpo(lab, tipo, [1], "10/11/2026"),
        ]
        for i, corpo in enumerate(casos):
            st, r = p.post("/api/solicitacoes", corpo)
            self.assertEqual(st, 400, (i, r))

    def test_05_autenticacao(self):
        c = Cliente(self.base)
        self.assertEqual(c.post("/api/cadastro", {"nome": "Fulano", "email": "ruim", "senha": "12345678"})[0], 400)
        self.assertEqual(c.post("/api/cadastro", {"nome": "Fulano", "email": "f@t.local", "senha": "curta"})[0], 400)
        self.assertEqual(c.post("/api/cadastro", {"nome": "Fulano Tal", "email": "f@t.local", "senha": "senha-forte-1"})[0], 201)
        self.assertEqual(Cliente(self.base).post("/api/cadastro", {"nome": "Fulano Tal", "email": "F@T.local", "senha": "senha-forte-1"})[0], 409)
        self.assertEqual(c.get("/api/me")[1]["usuario"]["email"], "f@t.local")
        self.assertEqual(c.post("/api/logout")[0], 200)
        self.assertIsNone(c.get("/api/me")[1]["usuario"])
        self.assertEqual(Cliente(self.base).post("/api/login", {"email": "f@t.local", "senha": "errada-errada"})[0], 401)
        self.assertEqual(Cliente(self.base).post("/api/solicitacoes", {})[0], 401)

    def test_06_json_obrigatorio_e_senha_nao_vaza(self):
        c = Cliente(self.base)
        st, _ = c.req("POST", "/api/login", {"email": "a@b.c", "senha": "x"}, tipo="text/plain")
        self.assertEqual(st, 415)
        for sufixo in ("", "-wal"):
            arq = Path(server.DB_PATH + sufixo)
            if arq.exists():
                self.assertNotIn(b"senha-forte-1", arq.read_bytes())

    def test_07_estaticos_e_travessia_de_caminho(self):
        for caminho, esperado in (("/", 200), ("/app.js", 200), ("/style.css", 200),
                                  ("/../server.py", 404), ("/%2e%2e/server.py", 404), ("/nao-existe", 404)):
            try:
                with urllib.request.urlopen(self.base + caminho) as resp:
                    st = resp.status
            except urllib.error.HTTPError as e:
                st = e.code
            self.assertEqual(st, esperado, caminho)

    def test_08_administracao(self):
        mod = self.moderador()
        prof = self.novo_professor("Gabi Nunes", "gabi@teste.local")
        self.assertEqual(prof.post("/api/laboratorios", {"nome": "Lab X", "capacidade": 20})[0], 403)
        st, r = mod.post("/api/laboratorios", {"nome": "Laboratório de Ciências", "capacidade": 24})
        self.assertEqual(st, 201, r)
        self.assertEqual(mod.post("/api/laboratorios", {"nome": "Laboratório de Ciências"})[0], 409)
        self.assertEqual(mod.post(f"/api/laboratorios/{r['id']}/ativo", {"ativo": False})[0], 200)
        ids = [l["id"] for l in Cliente(self.base).get("/api/config")[1]["laboratorios"]]
        self.assertNotIn(r["id"], ids)
        self.assertEqual(mod.post("/api/tipos", {"nome": "Atividade extra"})[0], 201)
        # editar nome e capacidade
        self.assertEqual(prof.post(f"/api/laboratorios/{r['id']}/editar", {"nome": "Lab Y", "capacidade": 10})[0], 403)
        self.assertEqual(mod.post(f"/api/laboratorios/{r['id']}/editar", {"nome": "Laboratório de Ciências 2", "capacidade": 28})[0], 200)
        nomes = {l["nome"]: l["capacidade"] for l in mod.get("/api/laboratorios")[1]["laboratorios"]}
        self.assertEqual(nomes["Laboratório de Ciências 2"], 28)
        outro_nome = self.lab_e_tipo(0)[0]
        self.assertEqual(mod.post(f"/api/laboratorios/{r['id']}/editar", {"nome": next(n for n in nomes if n != "Laboratório de Ciências 2"), "capacidade": 5})[0], 409)
        self.assertEqual(mod.post("/api/laboratorios/99999/editar", {"nome": "Qualquer nome", "capacidade": 5})[0], 404)

    def test_09_calculo_de_feriados(self):
        self.assertEqual(server.pascoa(2026), date(2026, 4, 5))
        self.assertEqual(server.pascoa(2027), date(2027, 3, 28))
        f26 = server.feriados_calculados(2026)
        self.assertEqual(f26[date(2026, 4, 3)][1], "feriado")        # Paixão de Cristo
        self.assertEqual(f26[date(2026, 2, 16)][1], "facultativo")    # Carnaval
        self.assertEqual(f26[date(2026, 2, 17)][1], "facultativo")
        self.assertEqual(f26[date(2026, 2, 18)][1], "facultativo")    # Quarta de Cinzas
        self.assertEqual(f26[date(2026, 6, 4)][1], "facultativo")     # Corpus Christi
        self.assertEqual(f26[date(2026, 11, 20)][1], "feriado")       # Consciência Negra
        self.assertEqual(f26[date(2026, 12, 25)][1], "feriado")
        self.assertNotIn(date(2026, 12, 19), f26)                     # não é feriado no Paraná desde 2014
        self.assertNotIn(date(2023, 11, 20), server.feriados_calculados(2023))
        st, r = Cliente(self.base).get("/api/feriados?ano=2026")
        self.assertEqual(st, 200)
        por_data = {f["data"]: f for f in r["feriados"]}
        self.assertEqual(por_data["2026-04-20"]["tipo"], "sem_aula")  # Decreto estadual 12.134/2025
        self.assertEqual(por_data["2026-12-24"]["tipo"], "sem_aula")
        self.assertEqual(por_data["2026-12-25"]["tipo"], "feriado")
        self.assertEqual(len([f for f in r["feriados"] if f["data"] == "2026-12-25"]), 1)
        self.assertEqual(Cliente(self.base).get("/api/feriados?ano=1900")[0], 400)

    def test_10_feriados_bloqueiam_e_aparecem_na_escala(self):
        lab, tipo = self.lab_e_tipo(1)
        prof = self.novo_professor("Heitor Lima", "heitor@teste.local")
        con = server.conectar()
        try:
            hoje = server.hoje()
            mapa = server.feriados_periodo(con, hoje, hoje + timedelta(days=170))
        finally:
            con.close()
        uteis = [date.fromisoformat(i) for i in sorted(mapa) if date.fromisoformat(i).weekday() <= 4]
        self.assertTrue(uteis, "nenhum feriado em dia útil nos próximos 170 dias")
        feriado = uteis[0]
        st, r = prof.post("/api/solicitacoes", self.corpo(lab, tipo, [1], feriado.isoformat()))
        self.assertEqual(st, 400, r)
        self.assertIn("não funciona", r["erro"])
        st, esc = Cliente(self.base).get(f"/api/escala?lab={lab}&inicio={feriado.isoformat()}")
        self.assertIn(feriado.isoformat(), esc["feriados"])
        # série semanal que atravessa um feriado: a data é ignorada, as demais são reservadas
        for h in uteis:
            inicio = h - timedelta(days=7)
            if inicio > hoje and inicio.isoformat() not in mapa and inicio.weekday() <= 4:
                st, r = prof.post("/api/solicitacoes", self.corpo(
                    lab, tipo, [6], inicio.isoformat(), repetir=True,
                    repetir_ate=(h + timedelta(days=7)).isoformat()))
                self.assertEqual(st, 201, r)
                self.assertIn(h.isoformat(), [i["data"] for i in r["ignoradas"]])
                self.assertEqual(r["total_datas"] + len(r["ignoradas"]), 3)
                break
        else:
            self.skipTest("sem feriado com semana anterior disponível")

    def test_11_reserva_semanal(self):
        lab, tipo = self.lab_e_tipo()
        prof = self.novo_professor("Helena Prado", "helena@teste.local")
        outro = self.novo_professor("Igor Maia", "igor@teste.local")
        mod = self.moderador()
        publico = Cliente(self.base)
        dia = self.dia_util(12)
        ate = (date.fromisoformat(dia) + timedelta(days=28)).isoformat()  # 5 semanas

        st, r = prof.post("/api/solicitacoes", self.corpo(lab, tipo, [3], dia, repetir=True, repetir_ate=ate))
        self.assertEqual(st, 201, r)
        self.assertEqual(r["total_datas"] + len(r["ignoradas"]), 5)
        sid = r["id"]
        self.assertEqual(mod.post(f"/api/moderacao/{sid}", {"acao": "aprovar"})[0], 200)

        st, minhas = prof.get("/api/solicitacoes/minhas")
        s = [x for x in minhas["solicitacoes"] if x["id"] == sid][0]
        self.assertTrue(s["recorrente"])
        self.assertEqual(len(s["datas"]), r["total_datas"])
        self.assertEqual({date.fromisoformat(d).weekday() for d in s["datas"]}, {date.fromisoformat(dia).weekday()})

        for d in s["datas"]:  # a reserva aparece em todas as semanas da série
            st, esc = publico.get(f"/api/escala?lab={lab}&inicio={d}")
            achou = [x for x in esc["reservas"] if x["data"] == d and x["aula"] == 3]
            self.assertEqual(len(achou), 1, d)
            self.assertTrue(achou[0]["semanal"])
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={(date.fromisoformat(s['datas'][-1]) + timedelta(days=7)).isoformat()}")
        self.assertEqual([x for x in esc["reservas"] if x["aula"] == 3 and x["professor"] == "Prof. Teste"], [])

        alvo = s["datas"][min(2, len(s["datas"]) - 1)]
        st, rc = outro.post("/api/solicitacoes", self.corpo(lab, tipo, [3], alvo))
        self.assertEqual(st, 409, rc)
        self.assertEqual(rc["conflitos"][0]["data"], alvo)
        st, rc = outro.post("/api/solicitacoes", self.corpo(lab, tipo, [3], dia, repetir=True, repetir_ate=ate))
        self.assertEqual(st, 409, rc)

        # cancelar apenas uma data mantém as outras
        self.assertEqual(outro.post(f"/api/solicitacoes/{sid}/cancelar-data", {"data": alvo})[0], 404)
        self.assertEqual(prof.post(f"/api/solicitacoes/{sid}/cancelar-data", {"data": "2030-01-01"})[0], 404)
        st, rc = prof.post(f"/api/solicitacoes/{sid}/cancelar-data", {"data": alvo})
        self.assertEqual(st, 200, rc)
        self.assertEqual(rc["restantes"], len(s["datas"]) - 1)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={alvo}")
        self.assertEqual([x for x in esc["reservas"] if x["data"] == alvo and x["aula"] == 3], [])
        outras = [d for d in s["datas"] if d != alvo]
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={outras[0]}")
        self.assertTrue([x for x in esc["reservas"] if x["data"] == outras[0] and x["aula"] == 3])
        self.assertEqual(outro.post("/api/solicitacoes", self.corpo(lab, tipo, [3], alvo))[0], 201)
        self.assertEqual(prof.post(f"/api/solicitacoes/{sid}/cancelar-data", {"data": (server.hoje() - timedelta(days=1)).isoformat()})[0], 400)

        # cancelar a série libera todas as datas restantes
        self.assertEqual(prof.post(f"/api/solicitacoes/{sid}/cancelar")[0], 200)
        for d in outras:
            st, esc = publico.get(f"/api/escala?lab={lab}&inicio={d}")
            self.assertEqual([x for x in esc["reservas"] if x["data"] == d and x["aula"] == 3 and x["professor"] == "Prof. Teste" and x["turma"] == "3º A" and x["estado"] == "aprovada" and x["semanal"]], [], d)

    def test_12_validacao_da_repeticao(self):
        lab, tipo = self.lab_e_tipo()
        p = self.novo_professor("Joana Reis", "joana@teste.local")
        dia = self.dia_util(30)
        d = date.fromisoformat(dia)
        casos = [
            self.corpo(lab, tipo, [1], dia, repetir=True),
            self.corpo(lab, tipo, [1], dia, repetir=True, repetir_ate="amanhã"),
            self.corpo(lab, tipo, [1], dia, repetir=True, repetir_ate=dia),
            self.corpo(lab, tipo, [1], dia, repetir=True, repetir_ate=(d - timedelta(days=7)).isoformat()),
            self.corpo(lab, tipo, [1], dia, repetir=True, repetir_ate=(d + timedelta(days=400)).isoformat()),
        ]
        for i, corpo in enumerate(casos):
            st, r = p.post("/api/solicitacoes", corpo)
            self.assertEqual(st, 400, (i, r))

    def test_13_dias_sem_aula_editaveis(self):
        lab, tipo = self.lab_e_tipo(1)
        mod = self.moderador()
        prof = self.novo_professor("Lucas Alves", "lucas@teste.local")
        dia = self.dia_util(40)
        self.assertEqual(prof.post("/api/dias-sem-aula", {"data": dia, "descricao": "Teste"})[0], 403)
        st, r = mod.post("/api/dias-sem-aula", {"data": dia, "descricao": "Conselho de classe"})
        self.assertEqual(st, 201, r)
        self.assertEqual(mod.post("/api/dias-sem-aula", {"data": dia, "descricao": "Repetido"})[0], 409)
        st, resp = prof.post("/api/solicitacoes", self.corpo(lab, tipo, [1], dia))
        self.assertEqual(st, 400, resp)
        self.assertIn("Conselho de classe", resp["erro"])
        self.assertEqual(mod.post(f"/api/dias-sem-aula/{r['id']}/remover")[0], 200)
        self.assertEqual(prof.post("/api/solicitacoes", self.corpo(lab, tipo, [1], dia))[0], 201)

    def test_14_moderador_cria_edita_e_cancela(self):
        lab, tipo = self.lab_e_tipo()
        lab2, tipo2 = self.lab_e_tipo(1, 1)
        mod = self.moderador()
        prof = self.novo_professor("Marta Gomes", "marta@teste.local")
        publico = Cliente(self.base)
        dia = self.dia_util(50)
        ate = (date.fromisoformat(dia) + timedelta(days=14)).isoformat()

        # professor não edita; moderador cria já aprovada, em nome de outro professor
        self.assertEqual(prof.post("/api/solicitacoes/1/editar", {})[0], 403)
        st, r = mod.post("/api/solicitacoes", self.corpo(
            lab, tipo, [1, 2], dia, professor="Nilton Rocha", repetir=True, repetir_ate=ate))
        self.assertEqual(st, 201, r)
        self.assertEqual(r["status"], "aprovada")
        sid = r["id"]
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertEqual(sorted(x["aula"] for x in esc["reservas"] if x["data"] == dia), [1, 2])
        self.assertEqual(esc["reservas"][0]["professor"], "Nilton Rocha")

        # conflito também vale para a moderação
        st, r = mod.post("/api/solicitacoes", self.corpo(lab, tipo, [2], dia))
        self.assertEqual(st, 409, r)

        # editar campos e aulas, mantendo as datas
        st, r = mod.post(f"/api/solicitacoes/{sid}/editar", self.corpo_sem_data(
            lab, tipo2, [4, 5], dia, professor="Nilton R. Souza", componente="Robótica"))
        self.assertEqual(st, 200, r)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        aulas = sorted(x["aula"] for x in esc["reservas"] if x["data"] == dia)
        self.assertEqual(aulas, [4, 5])
        self.assertEqual([x for x in esc["reservas"] if x["data"] == dia][0]["componente"], "Robótica")
        st, esc2 = publico.get(f"/api/escala?lab={lab}&inicio={ate}")
        self.assertEqual(sorted(x["aula"] for x in esc2["reservas"] if x["data"] == ate), [4, 5])

        # editar não conflita consigo mesmo, mas conflita com outra reserva aprovada
        self.assertEqual(mod.post(f"/api/solicitacoes/{sid}/editar", self.corpo_sem_data(lab, tipo, [4], dia))[0], 200)
        st, outro = mod.post("/api/solicitacoes", self.corpo(lab, tipo, [6], dia, professor="Outro Prof"))
        self.assertEqual(st, 201)
        self.assertEqual(mod.post(f"/api/solicitacoes/{sid}/editar", self.corpo_sem_data(lab, tipo, [6], dia))[0], 409)

        # mover para outro laboratório e para outra data (refaz a série)
        nova = self.dia_util(70)
        st, r = mod.post(f"/api/solicitacoes/{sid}/editar", self.corpo(lab2, tipo, [4], nova))
        self.assertEqual(st, 200, r)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertEqual([x for x in esc["reservas"] if x["data"] == dia and x["aula"] == 4], [])
        st, esc = publico.get(f"/api/escala?lab={lab2}&inicio={nova}")
        self.assertTrue([x for x in esc["reservas"] if x["data"] == nova and x["aula"] == 4])

        # validação e rota inexistente
        self.assertEqual(mod.post(f"/api/solicitacoes/{sid}/editar", self.corpo_sem_data(lab, tipo, [], dia))[0], 400)
        self.assertEqual(mod.post("/api/solicitacoes/99999/editar", self.corpo_sem_data(lab, tipo, [1], dia))[0], 404)

        # moderador cancela reserva de qualquer professor (inclusive uma data só)
        st, rp = prof.post("/api/solicitacoes", self.corpo(
            lab, tipo, [3], dia, repetir=True, repetir_ate=ate))
        pid = rp["id"]
        self.assertEqual(mod.post(f"/api/moderacao/{pid}", {"acao": "aprovar"})[0], 200)
        segunda = (date.fromisoformat(dia) + timedelta(days=7)).isoformat()
        st, rc = mod.post(f"/api/solicitacoes/{pid}/cancelar-data", {"data": segunda})
        self.assertEqual(st, 200, rc)
        self.assertEqual(mod.post(f"/api/solicitacoes/{pid}/cancelar")[0], 200)
        st, esc = publico.get(f"/api/escala?lab={lab}&inicio={dia}")
        self.assertEqual([x for x in esc["reservas"] if x["data"] == dia and x["aula"] == 3], [])
        self.assertEqual(mod.post(f"/api/solicitacoes/{pid}/editar", self.corpo_sem_data(lab, tipo, [3], dia))[0], 409)


class TestFluxoWSGI(TestFluxo):
    """Repete todos os testes contra a aplicação WSGI usada na hospedagem online."""
    usar_wsgi = True


class TestMigracao(unittest.TestCase):
    ANTIGO = """
    CREATE TABLE usuarios (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
        senha_hash TEXT NOT NULL, papel TEXT NOT NULL DEFAULT 'professor', criado_em TEXT NOT NULL);
    CREATE TABLE sessoes (token_hash TEXT PRIMARY KEY, usuario_id INTEGER NOT NULL, expira_em REAL NOT NULL);
    CREATE TABLE laboratorios (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL UNIQUE,
        capacidade INTEGER NOT NULL DEFAULT 30, ativo INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE tipos_atividade (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL UNIQUE,
        ativo INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE solicitacoes (id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER NOT NULL,
        laboratorio_id INTEGER NOT NULL, tipo_id INTEGER NOT NULL, data TEXT NOT NULL, professor TEXT NOT NULL,
        componente TEXT NOT NULL, turma TEXT NOT NULL DEFAULT '', observacao TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pendente', motivo TEXT NOT NULL DEFAULT '', moderador_id INTEGER,
        criado_em TEXT NOT NULL, moderado_em TEXT);
    CREATE TABLE solicitacao_aulas (solicitacao_id INTEGER NOT NULL, aula INTEGER NOT NULL,
        PRIMARY KEY (solicitacao_id, aula));
    INSERT INTO usuarios (nome, email, senha_hash, criado_em) VALUES ('Ana', 'ana@x.local', 'x$y', '2026-11-01T10:00:00');
    INSERT INTO laboratorios (nome) VALUES ('Lab antigo');
    INSERT INTO tipos_atividade (nome) VALUES ('Aula prática');
    INSERT INTO solicitacoes (usuario_id, laboratorio_id, tipo_id, data, professor, componente, status, criado_em)
        VALUES (1, 1, 1, '2026-11-17', 'Ana', 'Banco de Dados', 'aprovada', '2026-11-01T10:00:00');
    INSERT INTO solicitacao_aulas VALUES (1, 1), (1, 2);
    """

    def test_banco_da_versao_anterior_e_migrado(self):
        original = server.DB_PATH
        server.DB_PATH = os.path.join(tempfile.mkdtemp(), "antigo.db")
        try:
            con = sqlite3.connect(server.DB_PATH)
            con.executescript(self.ANTIGO)
            con.commit()
            con.close()
            server.iniciar_banco()
            con = server.conectar()
            colunas = {r["name"] for r in con.execute("PRAGMA table_info(solicitacoes)")}
            self.assertIn("repetir_ate", colunas)
            datas = [tuple(r) for r in con.execute("SELECT solicitacao_id, data FROM solicitacao_datas")]
            self.assertEqual(datas, [(1, "2026-11-17")])
            self.assertGreater(con.execute("SELECT COUNT(*) FROM dias_sem_aula").fetchone()[0], 0)
            # reaplicar não duplica nem repõe o que a moderação removeu
            con.execute("DELETE FROM dias_sem_aula")
            con.close()
            server.iniciar_banco()
            con = server.conectar()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM dias_sem_aula").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM solicitacao_datas").fetchone()[0], 1)
            con.close()
        finally:
            server.DB_PATH = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
