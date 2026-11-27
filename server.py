#!/usr/bin/env python3
"""Escala de Laboratórios: sistema web de solicitação, moderação e consulta.

Colégio Estadual Professora Dirce Celestino do Amaral.
Servidor HTTP e API REST usando apenas a biblioteca padrão do Python (sqlite3 para os dados).

Execução local:
    python3 server.py                  # http://127.0.0.1:8000
    python3 server.py --host 0.0.0.0   # acessível na rede da escola

Hospedagem online (PythonAnywhere e similares): use o arquivo wsgi.py, que expõe
a mesma aplicação no padrão WSGI.
"""
import argparse
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
DB_PATH = os.environ.get("ESCALA_DB", str(BASE / "escala.db"))
SESSAO_HORAS = 12
MAX_CORPO = 64 * 1024
DIAS_ANTECEDENCIA_MAX = 180   # a data inicial pode estar até 180 dias à frente
MAX_REPETICAO_DIAS = 366      # uma reserva semanal pode durar até 1 ano a partir da data inicial
MAX_CONFLITOS_LISTADOS = 30

# Horário de Brasília (UTC-3, sem horário de verão desde 2019). Os servidores de
# hospedagem costumam rodar em UTC, por isso a data de hoje é calculada aqui.
FUSO = timezone(timedelta(hours=-3))


def agora():
    return datetime.now(FUSO)


def hoje():
    return agora().date()


# Grade horária do turno da manhã (aulas de 50 minutos, a 6ª aula termina às 12:30).
GRADE = [
    {"tipo": "aula", "aula": 1, "nome": "1ª aula", "inicio": "07:15", "fim": "08:05"},
    {"tipo": "aula", "aula": 2, "nome": "2ª aula", "inicio": "08:05", "fim": "08:55"},
    {"tipo": "aula", "aula": 3, "nome": "3ª aula", "inicio": "08:55", "fim": "09:45"},
    {"tipo": "intervalo", "aula": None, "nome": "Intervalo", "inicio": "09:45", "fim": "10:05"},
    {"tipo": "aula", "aula": 4, "nome": "4ª aula", "inicio": "10:05", "fim": "10:55"},
    {"tipo": "aula", "aula": 5, "nome": "5ª aula", "inicio": "10:55", "fim": "11:45"},
    {"tipo": "aula", "aula": 6, "nome": "6ª aula", "inicio": "11:45", "fim": "12:30"},
]
AULAS_VALIDAS = {g["aula"] for g in GRADE if g["tipo"] == "aula"}

TIPOS_INICIAIS = [
    "Aula prática",
    "Aula expositiva com computadores",
    "Avaliação ou prova online",
    "Pesquisa orientada",
    "Projeto ou trabalho em grupo",
    "Recuperação ou reforço",
    "Oficina, formação ou reunião",
]
LABS_INICIAIS = [("Laboratório de Informática 1", 30), ("Laboratório de Informática 2", 30)]

ROTULOS_STATUS = {
    "pendente": "Aguardando moderação",
    "aprovada": "Aprovada",
    "recusada": "Recusada",
    "cancelada": "Cancelada",
}

# ---------------------------------------------------------------- feriados

# O Paraná não tem feriado estadual próprio desde a Lei estadual 18.384/2014, que
# revogou o feriado de 19 de dezembro. Valem os feriados nacionais e os pontos
# facultativos e recessos que o Governo do Estado divulga a cada ano por decreto.
FERIADOS_NACIONAIS = {
    (1, 1): "Confraternização Universal",
    (4, 21): "Tiradentes",
    (5, 1): "Dia do Trabalho",
    (9, 7): "Independência do Brasil",
    (10, 12): "Nossa Senhora Aparecida",
    (11, 2): "Finados",
    (11, 15): "Proclamação da República",
    (11, 20): "Dia Nacional de Zumbi e da Consciência Negra",
    (12, 25): "Natal",
}

# Datas do Decreto estadual nº 12.134/2025 (calendário de 2026) que não seguem uma regra
# fixa. Elas são gravadas uma única vez na tabela dias_sem_aula, que a moderação edita
# pela própria tela, sem mexer no código.
_PF = "Ponto facultativo estadual (Decreto 12.134/2025)"
_REC = "Recesso estadual (Decreto 12.134/2025)"
DIAS_SEM_AULA_INICIAIS = (
    [("2026-01-02", _REC), ("2026-04-02", _PF), ("2026-04-20", _PF), ("2026-06-05", _PF)]
    + [(f"2026-12-{d:02d}", _REC) for d in range(21, 32) if d != 25]
)


def pascoa(ano):
    """Domingo de Páscoa (algoritmo de Meeus, Jones e Butcher)."""
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return date(ano, mes, dia + 1)


@lru_cache(maxsize=32)
def feriados_calculados(ano):
    """Feriados nacionais e pontos facultativos móveis do ano. Retorna {date: (nome, tipo)}."""
    mapa = {}
    for (mes, dia), nome in FERIADOS_NACIONAIS.items():
        if (mes, dia) == (11, 20) and ano < 2024:
            continue
        mapa[date(ano, mes, dia)] = (nome, "feriado")
    p = pascoa(ano)
    mapa[p - timedelta(days=2)] = ("Paixão de Cristo (Sexta-feira Santa)", "feriado")
    mapa[p - timedelta(days=48)] = ("Carnaval (segunda-feira)", "facultativo")
    mapa[p - timedelta(days=47)] = ("Carnaval (terça-feira)", "facultativo")
    mapa[p - timedelta(days=46)] = ("Quarta-feira de Cinzas (ponto facultativo)", "facultativo")
    mapa[p + timedelta(days=60)] = ("Corpus Christi (ponto facultativo)", "facultativo")
    return mapa


def feriados_periodo(con, ini, fim):
    """Dias sem funcionamento entre ini e fim. Retorna {'AAAA-MM-DD': {'nome', 'tipo'}}."""
    resultado = {}
    for ano in range(ini.year, fim.year + 1):
        for d, (nome, tipo) in feriados_calculados(ano).items():
            if ini <= d <= fim:
                resultado[d.isoformat()] = {"nome": nome, "tipo": tipo}
    for r in con.execute("SELECT data, descricao FROM dias_sem_aula WHERE data BETWEEN ? AND ?",
                         (ini.isoformat(), fim.isoformat())):
        resultado.setdefault(r["data"], {"nome": r["descricao"], "tipo": "sem_aula"})
    return resultado


RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_trava_escrita = threading.Lock()
_tentativas = {}
_trava_tentativas = threading.Lock()


class ApiErro(Exception):
    def __init__(self, status, mensagem, extra=None):
        super().__init__(mensagem)
        self.status = status
        self.mensagem = mensagem
        self.extra = extra or {}


# ---------------------------------------------------------------- banco de dados

def conectar():
    con = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


@contextmanager
def transacao(con):
    """Transação de escrita serializada (entre threads e entre processos)."""
    with _trava_escrita:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise


SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL DEFAULT 'professor' CHECK (papel IN ('professor', 'moderador')),
    criado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessoes (
    token_hash TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    expira_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS laboratorios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL UNIQUE,
    capacidade INTEGER NOT NULL DEFAULT 30,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS tipos_atividade (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL UNIQUE,
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS solicitacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    laboratorio_id INTEGER NOT NULL REFERENCES laboratorios(id),
    tipo_id INTEGER NOT NULL REFERENCES tipos_atividade(id),
    data TEXT NOT NULL,
    repetir_ate TEXT,
    professor TEXT NOT NULL,
    componente TEXT NOT NULL,
    turma TEXT NOT NULL DEFAULT '',
    observacao TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pendente'
        CHECK (status IN ('pendente', 'aprovada', 'recusada', 'cancelada')),
    motivo TEXT NOT NULL DEFAULT '',
    moderador_id INTEGER REFERENCES usuarios(id),
    criado_em TEXT NOT NULL,
    moderado_em TEXT
);
CREATE TABLE IF NOT EXISTS solicitacao_aulas (
    solicitacao_id INTEGER NOT NULL REFERENCES solicitacoes(id) ON DELETE CASCADE,
    aula INTEGER NOT NULL CHECK (aula BETWEEN 1 AND 6),
    PRIMARY KEY (solicitacao_id, aula)
);
CREATE TABLE IF NOT EXISTS solicitacao_datas (
    solicitacao_id INTEGER NOT NULL REFERENCES solicitacoes(id) ON DELETE CASCADE,
    data TEXT NOT NULL,
    PRIMARY KEY (solicitacao_id, data)
);
CREATE TABLE IF NOT EXISTS dias_sem_aula (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL UNIQUE,
    descricao TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sol_lab ON solicitacoes (laboratorio_id, status);
CREATE INDEX IF NOT EXISTS idx_sol_usuario ON solicitacoes (usuario_id);
CREATE INDEX IF NOT EXISTS idx_datas_data ON solicitacao_datas (data);
"""


def agora_iso():
    return agora().replace(tzinfo=None).isoformat(timespec="seconds")


def _derivar(senha, sal):
    try:
        return "scrypt", hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)
    except (AttributeError, ValueError):
        return "pbkdf2", hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), sal, 200_000, 32)


def hash_senha(senha):
    sal = secrets.token_bytes(16)
    metodo, derivado = _derivar(senha, sal)
    corpo = sal.hex() + "$" + derivado.hex()
    return corpo if metodo == "scrypt" else "pbkdf2$" + corpo


def confere_senha(senha, armazenado):
    try:
        partes = armazenado.split("$")
        if len(partes) == 3 and partes[0] == "pbkdf2":
            sal, esperado = bytes.fromhex(partes[1]), bytes.fromhex(partes[2])
            obtido = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), sal, 200_000, 32)
        elif len(partes) == 2:
            sal, esperado = bytes.fromhex(partes[0]), bytes.fromhex(partes[1])
            obtido = hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)
        else:
            return False
        return hmac.compare_digest(esperado, obtido)
    except (ValueError, TypeError, AttributeError):
        return False


def iniciar_banco():
    con = conectar()
    try:
        tinha_dias_sem_aula = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dias_sem_aula'").fetchone() is not None
        con.executescript(SCHEMA)
        # Migração de bancos criados pela versão anterior (reserva de uma única data).
        colunas = {r["name"] for r in con.execute("PRAGMA table_info(solicitacoes)")}
        if "repetir_ate" not in colunas:
            con.execute("ALTER TABLE solicitacoes ADD COLUMN repetir_ate TEXT")
        con.execute(
            """INSERT INTO solicitacao_datas (solicitacao_id, data)
               SELECT id, data FROM solicitacoes
               WHERE id NOT IN (SELECT solicitacao_id FROM solicitacao_datas)""")
        if not tinha_dias_sem_aula:
            con.executemany("INSERT OR IGNORE INTO dias_sem_aula (data, descricao) VALUES (?, ?)",
                            DIAS_SEM_AULA_INICIAIS)
        if con.execute("SELECT COUNT(*) FROM laboratorios").fetchone()[0] == 0:
            con.executemany("INSERT INTO laboratorios (nome, capacidade) VALUES (?, ?)", LABS_INICIAIS)
        if con.execute("SELECT COUNT(*) FROM tipos_atividade").fetchone()[0] == 0:
            con.executemany("INSERT INTO tipos_atividade (nome) VALUES (?)", [(t,) for t in TIPOS_INICIAIS])
        if con.execute("SELECT COUNT(*) FROM usuarios WHERE papel = 'moderador'").fetchone()[0] == 0:
            email = os.environ.get("ESCALA_ADMIN_EMAIL", "moderador@escola.local").strip().lower()
            senha = os.environ.get("ESCALA_ADMIN_SENHA")
            gerada = False
            if not senha:
                senha = secrets.token_urlsafe(9)
                gerada = True
            con.execute(
                "INSERT INTO usuarios (nome, email, senha_hash, papel, criado_em) VALUES (?, ?, ?, 'moderador', ?)",
                ("Moderação do Laboratório", email, hash_senha(senha), agora_iso()),
            )
            print("=" * 62)
            print("Conta de moderação criada.")
            print("  E-mail:", email)
            print("  Senha :", senha if gerada else "(definida em ESCALA_ADMIN_SENHA)")
            if gerada:
                print("Anote a senha agora, ela não será exibida novamente.")
                print("Para definir outra senha depois: python redefinir_senha.py")
            print("=" * 62)
    finally:
        con.close()


# ---------------------------------------------------------------- regras de negócio

def texto(corpo, campo, minimo, maximo, obrigatorio=True, rotulo=None):
    rotulo = rotulo or campo
    valor = corpo.get(campo, "")
    if valor is None:
        valor = ""
    if not isinstance(valor, str):
        raise ApiErro(400, f"O campo {rotulo} deve ser um texto.")
    valor = " ".join(valor.split()) if maximo <= 120 else valor.strip()
    if not valor and not obrigatorio:
        return ""
    if len(valor) < minimo:
        raise ApiErro(400, f"O campo {rotulo} deve ter pelo menos {minimo} caracteres.")
    if len(valor) > maximo:
        raise ApiErro(400, f"O campo {rotulo} deve ter no máximo {maximo} caracteres.")
    return valor


def parse_data(valor, rotulo="Data"):
    if not isinstance(valor, str) or not RE_DATA.match(valor):
        raise ApiErro(400, f"{rotulo} inválida. Use o formato AAAA-MM-DD.")
    try:
        return date.fromisoformat(valor)
    except ValueError:
        raise ApiErro(400, f"{rotulo} inválida.")


def dia_br(iso):
    ano, mes, dia = iso.split("-")
    return f"{dia}/{mes}/{ano}"


def segunda_da_semana(d):
    return d - timedelta(days=d.weekday())


def aulas_da_solicitacao(con, sid):
    return [r["aula"] for r in con.execute(
        "SELECT aula FROM solicitacao_aulas WHERE solicitacao_id = ? ORDER BY aula", (sid,))]


def datas_da_solicitacao(con, sid, a_partir_de=None):
    if a_partir_de:
        linhas = con.execute(
            "SELECT data FROM solicitacao_datas WHERE solicitacao_id = ? AND data >= ? ORDER BY data",
            (sid, a_partir_de))
    else:
        linhas = con.execute("SELECT data FROM solicitacao_datas WHERE solicitacao_id = ? ORDER BY data", (sid,))
    return [r["data"] for r in linhas]


def conflitos_aprovados(con, lab_id, datas, aulas, ignorar_id=0):
    """Pares (data, aula) já aprovados no laboratório para as datas e aulas informadas."""
    if not aulas or not datas:
        return []
    marcas_a = ",".join("?" for _ in aulas)
    marcas_d = ",".join("?" for _ in datas)
    linhas = con.execute(
        f"""SELECT d.data, a.aula, s.professor, s.componente
            FROM solicitacoes s
            JOIN solicitacao_datas d ON d.solicitacao_id = s.id
            JOIN solicitacao_aulas a ON a.solicitacao_id = s.id
            WHERE s.laboratorio_id = ? AND s.status = 'aprovada' AND s.id != ?
              AND d.data IN ({marcas_d}) AND a.aula IN ({marcas_a})
            ORDER BY d.data, a.aula""",
        [lab_id, ignorar_id, *datas, *aulas],
    ).fetchall()
    return [{"data": r["data"], "aula": r["aula"], "professor": r["professor"],
             "componente": r["componente"]} for r in linhas]


def montar_solicitacao(con, linha):
    datas = datas_da_solicitacao(con, linha["id"])
    return {
        "id": linha["id"],
        "laboratorio_id": linha["laboratorio_id"],
        "laboratorio": linha["lab_nome"],
        "data": datas[0] if datas else linha["data"],
        "datas": datas,
        "recorrente": linha["repetir_ate"] is not None,
        "repetir_ate": linha["repetir_ate"],
        "aulas": aulas_da_solicitacao(con, linha["id"]),
        "professor": linha["professor"],
        "componente": linha["componente"],
        "turma": linha["turma"],
        "tipo": linha["tipo_nome"],
        "observacao": linha["observacao"],
        "status": linha["status"],
        "status_rotulo": ROTULOS_STATUS[linha["status"]],
        "motivo": linha["motivo"],
        "criado_em": linha["criado_em"],
        "moderado_em": linha["moderado_em"],
        "solicitante": linha["usuario_nome"],
        "solicitante_email": linha["usuario_email"],
    }


CONSULTA_SOLICITACOES = """
SELECT s.*, u.nome AS usuario_nome, u.email AS usuario_email,
       l.nome AS lab_nome, t.nome AS tipo_nome
FROM solicitacoes s
JOIN usuarios u ON u.id = s.usuario_id
JOIN laboratorios l ON l.id = s.laboratorio_id
JOIN tipos_atividade t ON t.id = s.tipo_id
"""


# ---------------------------------------------------------------- servidor HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "EscalaLab/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, formato, *args):
        if os.environ.get("ESCALA_LOG", "1") == "1":
            sys.stderr.write("%s %s\n" % (self.address_string(), formato % args))

    # ---- utilidades de resposta
    def _cabecalhos_seguranca(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'",
        )

    def _json(self, status, dados, cabecalhos=None):
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self._cabecalhos_seguranca()
        for k, v in (cabecalhos or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def _ler_json(self):
        tipo = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if tipo != "application/json":
            raise ApiErro(415, "Envie os dados em JSON.")
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiErro(400, "Tamanho de requisição inválido.")
        if tamanho > MAX_CORPO:
            raise ApiErro(413, "Requisição grande demais.")
        bruto = self.rfile.read(tamanho) if tamanho else b"{}"
        try:
            dados = json.loads(bruto.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiErro(400, "JSON inválido.")
        if not isinstance(dados, dict):
            raise ApiErro(400, "O corpo deve ser um objeto JSON.")
        return dados

    def _token_cookie(self):
        for parte in (self.headers.get("Cookie") or "").split(";"):
            nome, _, valor = parte.strip().partition("=")
            if nome == "sessao":
                return valor
        return None

    def _usuario(self, con):
        token = self._token_cookie()
        if not token:
            return None
        th = hashlib.sha256(token.encode()).hexdigest()
        linha = con.execute(
            """SELECT u.id, u.nome, u.email, u.papel FROM sessoes s
               JOIN usuarios u ON u.id = s.usuario_id
               WHERE s.token_hash = ? AND s.expira_em > ?""",
            (th, time.time()),
        ).fetchone()
        return dict(linha) if linha else None

    def _exigir_login(self, con):
        u = self._usuario(con)
        if not u:
            raise ApiErro(401, "Entre com seu usuário para continuar.")
        return u

    def _exigir_moderador(self, con):
        u = self._exigir_login(con)
        if u["papel"] != "moderador":
            raise ApiErro(403, "Acesso restrito à moderação.")
        return u

    def _cookie_sessao(self, token, max_age):
        seguro = "; Secure" if os.environ.get("ESCALA_COOKIE_SECURE") == "1" else ""
        return {"Set-Cookie": f"sessao={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{seguro}"}

    # ---- despacho
    def do_GET(self):
        self._despachar("GET")

    def do_POST(self):
        self._despachar("POST")

    def _despachar(self, metodo):
        url = urlparse(self.path)
        try:
            if url.path.startswith("/api/"):
                con = conectar()
                try:
                    self._api(con, metodo, url.path, parse_qs(url.query))
                finally:
                    con.close()
            elif metodo == "GET":
                self._estatico(url.path)
            else:
                raise ApiErro(405, "Método não permitido.")
        except ApiErro as erro:
            self._json(erro.status, {"erro": erro.mensagem, **erro.extra})
        except Exception as erro:  # noqa: BLE001
            sys.stderr.write(f"Erro interno: {erro!r}\n")
            self._json(500, {"erro": "Erro interno do servidor."})

    def _estatico(self, caminho):
        if caminho in ("", "/"):
            caminho = "/index.html"
        alvo = (STATIC / caminho.lstrip("/")).resolve()
        if STATIC not in alvo.parents or not alvo.is_file():
            raise ApiErro(404, "Página não encontrada.")
        dados = alvo.read_bytes()
        tipo = mimetypes.guess_type(alvo.name)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo in ("application/javascript", "application/json"):
            tipo += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-cache")
        self._cabecalhos_seguranca()
        self.end_headers()
        self.wfile.write(dados)

    def _api(self, con, metodo, caminho, consulta):
        rotas_get = {
            "/api/config": self.r_config,
            "/api/me": self.r_me,
            "/api/escala": self.r_escala,
            "/api/feriados": self.r_feriados,
            "/api/solicitacoes/minhas": self.r_minhas,
            "/api/moderacao": self.r_moderacao_lista,
            "/api/laboratorios": self.r_labs_lista,
        }
        rotas_post = {
            "/api/cadastro": self.r_cadastro,
            "/api/login": self.r_login,
            "/api/logout": self.r_logout,
            "/api/solicitacoes": self.r_solicitar,
            "/api/laboratorios": self.r_lab_criar,
            "/api/tipos": self.r_tipo_criar,
            "/api/dias-sem-aula": self.r_dia_criar,
        }
        if metodo == "GET" and caminho in rotas_get:
            return rotas_get[caminho](con, consulta)
        if metodo == "POST" and caminho in rotas_post:
            return rotas_post[caminho](con, self._ler_json())
        if metodo == "POST":
            m = re.fullmatch(r"/api/solicitacoes/(\d+)/cancelar", caminho)
            if m:
                return self.r_cancelar(con, int(m.group(1)))
            m = re.fullmatch(r"/api/solicitacoes/(\d+)/cancelar-data", caminho)
            if m:
                return self.r_cancelar_data(con, int(m.group(1)), self._ler_json())
            m = re.fullmatch(r"/api/solicitacoes/(\d+)/editar", caminho)
            if m:
                return self.r_editar(con, int(m.group(1)), self._ler_json())
            m = re.fullmatch(r"/api/moderacao/(\d+)", caminho)
            if m:
                return self.r_moderar(con, int(m.group(1)), self._ler_json())
            m = re.fullmatch(r"/api/laboratorios/(\d+)/editar", caminho)
            if m:
                return self.r_lab_editar(con, int(m.group(1)), self._ler_json())
            m = re.fullmatch(r"/api/laboratorios/(\d+)/ativo", caminho)
            if m:
                return self.r_lab_ativo(con, int(m.group(1)), self._ler_json())
            m = re.fullmatch(r"/api/dias-sem-aula/(\d+)/remover", caminho)
            if m:
                return self.r_dia_remover(con, int(m.group(1)))
        raise ApiErro(404, "Rota não encontrada.")

    # ---- rotas públicas
    def r_config(self, con, consulta):
        labs = [dict(r) for r in con.execute(
            "SELECT id, nome, capacidade FROM laboratorios WHERE ativo = 1 ORDER BY nome")]
        tipos = [dict(r) for r in con.execute(
            "SELECT id, nome FROM tipos_atividade WHERE ativo = 1 ORDER BY id")]
        self._json(200, {
            "escola": "Colégio Estadual Professora Dirce Celestino do Amaral",
            "grade": GRADE,
            "laboratorios": labs,
            "tipos": tipos,
            "hoje": hoje().isoformat(),
            "dias_antecedencia_max": DIAS_ANTECEDENCIA_MAX,
            "max_repeticao_dias": MAX_REPETICAO_DIAS,
        })

    def r_me(self, con, consulta):
        self._json(200, {"usuario": self._usuario(con)})

    def r_feriados(self, con, consulta):
        try:
            ano = int((consulta.get("ano") or [hoje().year])[0])
        except ValueError:
            raise ApiErro(400, "Ano inválido.")
        if not 2020 <= ano <= 2100:
            raise ApiErro(400, "Informe um ano entre 2020 e 2100.")
        mapa = feriados_periodo(con, date(ano, 1, 1), date(ano, 12, 31))
        lista = [{"data": d, "nome": v["nome"], "tipo": v["tipo"]} for d, v in sorted(mapa.items())]
        self._json(200, {"ano": ano, "feriados": lista})

    def r_escala(self, con, consulta):
        try:
            lab_id = int((consulta.get("lab") or [""])[0])
        except ValueError:
            raise ApiErro(400, "Informe o laboratório.")
        lab = con.execute("SELECT id, nome FROM laboratorios WHERE id = ?", (lab_id,)).fetchone()
        if not lab:
            raise ApiErro(404, "Laboratório não encontrado.")
        ref = parse_data((consulta.get("inicio") or [hoje().isoformat()])[0])
        segunda = segunda_da_semana(ref)
        dias = [(segunda + timedelta(days=i)).isoformat() for i in range(5)]
        usuario = self._usuario(con)
        uid = usuario["id"] if usuario else -1
        linhas = con.execute(
            """SELECT d.data, a.aula, s.professor, s.componente, s.turma, s.status,
                      s.repetir_ate, t.nome AS tipo
               FROM solicitacoes s
               JOIN solicitacao_datas d ON d.solicitacao_id = s.id
               JOIN solicitacao_aulas a ON a.solicitacao_id = s.id
               JOIN tipos_atividade t ON t.id = s.tipo_id
               WHERE s.laboratorio_id = ? AND d.data BETWEEN ? AND ?
                 AND (s.status = 'aprovada' OR (s.status = 'pendente' AND s.usuario_id = ?))
               ORDER BY d.data, a.aula""",
            (lab_id, dias[0], dias[-1], uid),
        ).fetchall()
        reservas = [{
            "data": r["data"], "aula": r["aula"], "professor": r["professor"],
            "componente": r["componente"], "turma": r["turma"], "tipo": r["tipo"],
            "semanal": r["repetir_ate"] is not None,
            "estado": "aprovada" if r["status"] == "aprovada" else "pendente_minha",
        } for r in linhas]
        feriados = feriados_periodo(con, date.fromisoformat(dias[0]), date.fromisoformat(dias[-1]))
        self._json(200, {"laboratorio": dict(lab), "inicio": dias[0], "dias": dias,
                         "reservas": reservas, "feriados": feriados})

    # ---- autenticação
    def r_cadastro(self, con, corpo):
        nome = texto(corpo, "nome", 3, 80, rotulo="nome")
        email = texto(corpo, "email", 5, 120, rotulo="e-mail").lower()
        senha = corpo.get("senha")
        if not RE_EMAIL.match(email):
            raise ApiErro(400, "Informe um e-mail válido.")
        if not isinstance(senha, str) or len(senha) < 8:
            raise ApiErro(400, "A senha deve ter pelo menos 8 caracteres.")
        if len(senha) > 128:
            raise ApiErro(400, "A senha deve ter no máximo 128 caracteres.")
        senha_hash = hash_senha(senha)
        with transacao(con):
            if con.execute("SELECT 1 FROM usuarios WHERE email = ?", (email,)).fetchone():
                raise ApiErro(409, "Já existe um usuário com este e-mail.")
            cur = con.execute(
                "INSERT INTO usuarios (nome, email, senha_hash, papel, criado_em) VALUES (?, ?, ?, 'professor', ?)",
                (nome, email, senha_hash, agora_iso()),
            )
        cab = self._abrir_sessao(con, cur.lastrowid)
        self._json(201, {"usuario": {"id": cur.lastrowid, "nome": nome, "email": email, "papel": "professor"}}, cab)

    def _abrir_sessao(self, con, uid):
        token = secrets.token_urlsafe(32)
        con.execute("DELETE FROM sessoes WHERE expira_em < ?", (time.time(),))
        con.execute(
            "INSERT INTO sessoes (token_hash, usuario_id, expira_em) VALUES (?, ?, ?)",
            (hashlib.sha256(token.encode()).hexdigest(), uid, time.time() + SESSAO_HORAS * 3600),
        )
        return self._cookie_sessao(token, SESSAO_HORAS * 3600)

    def r_login(self, con, corpo):
        email = str(corpo.get("email", "")).strip().lower()
        senha = corpo.get("senha")
        chave = (self.client_address[0], email)
        with _trava_tentativas:
            recentes = [t for t in _tentativas.get(chave, []) if t > time.time() - 300]
            _tentativas[chave] = recentes
            if len(recentes) >= 5:
                raise ApiErro(429, "Muitas tentativas. Aguarde alguns minutos e tente de novo.")
        linha = con.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()
        valido = isinstance(senha, str) and linha is not None and confere_senha(senha, linha["senha_hash"])
        if not valido:
            if linha is None:
                hash_senha("tempo-constante")
            with _trava_tentativas:
                _tentativas.setdefault(chave, []).append(time.time())
            raise ApiErro(401, "E-mail ou senha incorretos.")
        with _trava_tentativas:
            _tentativas.pop(chave, None)
        cab = self._abrir_sessao(con, linha["id"])
        self._json(200, {"usuario": {"id": linha["id"], "nome": linha["nome"],
                                     "email": linha["email"], "papel": linha["papel"]}}, cab)

    def r_logout(self, con, corpo):
        token = self._token_cookie()
        if token:
            con.execute("DELETE FROM sessoes WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),))
        self._json(200, {"ok": True}, self._cookie_sessao("", 0))

    # ---- solicitações
    def _validar_reserva(self, con, corpo, com_data=True):
        """Valida os campos de uma reserva (criação ou edição) e devolve os valores prontos."""
        try:
            lab_id = int(corpo.get("laboratorio_id"))
            tipo_id = int(corpo.get("tipo_id"))
        except (TypeError, ValueError):
            raise ApiErro(400, "Escolha o laboratório e o tipo de atividade.")
        aulas = corpo.get("aulas")
        if (not isinstance(aulas, list) or not aulas
                or any(not isinstance(a, int) or isinstance(a, bool) or a not in AULAS_VALIDAS for a in aulas)):
            raise ApiErro(400, "Escolha ao menos uma aula entre a 1ª e a 6ª.")
        aulas = sorted(set(aulas))
        professor = texto(corpo, "professor", 3, 80, rotulo="professor")
        componente = texto(corpo, "componente", 2, 80, rotulo="componente curricular")
        turma = texto(corpo, "turma", 0, 30, obrigatorio=False, rotulo="turma")
        observacao = texto(corpo, "observacao", 0, 300, obrigatorio=False, rotulo="observação")
        if not con.execute("SELECT 1 FROM laboratorios WHERE id = ? AND ativo = 1", (lab_id,)).fetchone():
            raise ApiErro(400, "Laboratório indisponível.")
        if not con.execute("SELECT 1 FROM tipos_atividade WHERE id = ? AND ativo = 1", (tipo_id,)).fetchone():
            raise ApiErro(400, "Tipo de atividade inválido.")
        r = {"lab_id": lab_id, "tipo_id": tipo_id, "aulas": aulas, "professor": professor,
             "componente": componente, "turma": turma, "observacao": observacao,
             "datas": None, "ate": None, "ignoradas": []}
        if not com_data:
            return r

        data = parse_data(corpo.get("data"))
        hoje_ = hoje()
        if data < hoje_:
            raise ApiErro(400, "Não é possível solicitar uma data que já passou.")
        if data > hoje_ + timedelta(days=DIAS_ANTECEDENCIA_MAX):
            raise ApiErro(400, f"A data deve estar nos próximos {DIAS_ANTECEDENCIA_MAX} dias.")
        if data.weekday() > 4:
            raise ApiErro(400, "O laboratório funciona de segunda a sexta-feira.")
        ate = None
        if corpo.get("repetir") is True:
            ate = parse_data(corpo.get("repetir_ate"), "Data final da repetição")
            if ate <= data:
                raise ApiErro(400, "A data final da repetição deve ser posterior à data inicial.")
            if ate > data + timedelta(days=MAX_REPETICAO_DIAS):
                raise ApiErro(400, f"A repetição pode durar no máximo {MAX_REPETICAO_DIAS} dias (1 ano).")
            datas = [data + timedelta(days=7 * i) for i in range(((ate - data).days // 7) + 1)]
        else:
            datas = [data]
        feriados = feriados_periodo(con, datas[0], datas[-1])
        if data.isoformat() in feriados:
            raise ApiErro(400, f"{dia_br(data.isoformat())} é {feriados[data.isoformat()]['nome']}. "
                               "O laboratório não funciona neste dia.")
        r["ignoradas"] = [{"data": d.isoformat(), "nome": feriados[d.isoformat()]["nome"]}
                          for d in datas if d.isoformat() in feriados]
        r["datas"] = [d.isoformat() for d in datas if d.isoformat() not in feriados]
        r["ate"] = ate.isoformat() if ate else None
        return r

    def r_solicitar(self, con, corpo):
        usuario = self._exigir_login(con)
        v = self._validar_reserva(con, corpo)
        direta = usuario["papel"] == "moderador"  # a moderação cria já aprovado
        with transacao(con):
            conf = conflitos_aprovados(con, v["lab_id"], v["datas"], v["aulas"])
            if conf:
                raise ApiErro(409, "Há datas e aulas já reservadas neste laboratório.",
                              {"conflitos": conf[:MAX_CONFLITOS_LISTADOS], "total_conflitos": len(conf)})
            cur = con.execute(
                """INSERT INTO solicitacoes (usuario_id, laboratorio_id, tipo_id, data, repetir_ate, professor,
                   componente, turma, observacao, status, moderador_id, criado_em, moderado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (usuario["id"], v["lab_id"], v["tipo_id"], v["datas"][0], v["ate"], v["professor"],
                 v["componente"], v["turma"], v["observacao"],
                 "aprovada" if direta else "pendente", usuario["id"] if direta else None,
                 agora_iso(), agora_iso() if direta else None),
            )
            con.executemany("INSERT INTO solicitacao_aulas (solicitacao_id, aula) VALUES (?, ?)",
                            [(cur.lastrowid, a) for a in v["aulas"]])
            con.executemany("INSERT INTO solicitacao_datas (solicitacao_id, data) VALUES (?, ?)",
                            [(cur.lastrowid, d) for d in v["datas"]])
        self._json(201, {"id": cur.lastrowid, "status": "aprovada" if direta else "pendente",
                         "total_datas": len(v["datas"]), "ignoradas": v["ignoradas"]})

    def r_editar(self, con, sid, corpo):
        """Moderação altera uma reserva: campos, aulas e, se enviada, a data/repetição."""
        moderador = self._exigir_moderador(con)
        refazer_datas = bool(corpo.get("data"))
        v = self._validar_reserva(con, corpo, com_data=refazer_datas)
        with transacao(con):
            s = con.execute("SELECT * FROM solicitacoes WHERE id = ?", (sid,)).fetchone()
            if not s:
                raise ApiErro(404, "Solicitação não encontrada.")
            if s["status"] not in ("pendente", "aprovada"):
                raise ApiErro(409, "Só é possível editar reservas pendentes ou aprovadas.")
            if refazer_datas:
                datas, ate = v["datas"], v["ate"]
            else:
                datas, ate = datas_da_solicitacao(con, sid), s["repetir_ate"]
            if s["status"] == "aprovada":
                futuras = [d for d in datas if d >= hoje().isoformat()]
                conf = conflitos_aprovados(con, v["lab_id"], futuras, v["aulas"], sid)
                if conf:
                    raise ApiErro(409, "Há datas e aulas já reservadas neste laboratório.",
                                  {"conflitos": conf[:MAX_CONFLITOS_LISTADOS], "total_conflitos": len(conf)})
            con.execute(
                """UPDATE solicitacoes SET laboratorio_id = ?, tipo_id = ?, professor = ?, componente = ?,
                   turma = ?, observacao = ?, data = ?, repetir_ate = ?, moderador_id = ?, moderado_em = ?
                   WHERE id = ?""",
                (v["lab_id"], v["tipo_id"], v["professor"], v["componente"], v["turma"], v["observacao"],
                 datas[0], ate, moderador["id"], agora_iso(), sid))
            con.execute("DELETE FROM solicitacao_aulas WHERE solicitacao_id = ?", (sid,))
            con.executemany("INSERT INTO solicitacao_aulas (solicitacao_id, aula) VALUES (?, ?)",
                            [(sid, a) for a in v["aulas"]])
            if refazer_datas:
                con.execute("DELETE FROM solicitacao_datas WHERE solicitacao_id = ?", (sid,))
                con.executemany("INSERT INTO solicitacao_datas (solicitacao_id, data) VALUES (?, ?)",
                                [(sid, d) for d in datas])
        self._json(200, {"ok": True, "total_datas": len(datas), "ignoradas": v["ignoradas"]})

    def r_minhas(self, con, consulta):
        usuario = self._exigir_login(con)
        linhas = con.execute(
            CONSULTA_SOLICITACOES + " WHERE s.usuario_id = ? ORDER BY s.data DESC, s.id DESC", (usuario["id"],)
        ).fetchall()
        self._json(200, {"solicitacoes": [montar_solicitacao(con, r) for r in linhas]})

    def r_cancelar(self, con, sid):
        usuario = self._exigir_login(con)
        with transacao(con):
            linha = con.execute("SELECT usuario_id, status FROM solicitacoes WHERE id = ?", (sid,)).fetchone()
            if not linha or (linha["usuario_id"] != usuario["id"] and usuario["papel"] != "moderador"):
                raise ApiErro(404, "Solicitação não encontrada.")
            if linha["status"] not in ("pendente", "aprovada"):
                raise ApiErro(409, "Esta solicitação não pode mais ser cancelada.")
            con.execute("UPDATE solicitacoes SET status = 'cancelada', moderado_em = COALESCE(moderado_em, ?) "
                        "WHERE id = ?", (agora_iso(), sid))
        self._json(200, {"ok": True})

    def r_cancelar_data(self, con, sid, corpo):
        """Cancela apenas uma data de uma reserva semanal, mantendo as demais."""
        usuario = self._exigir_login(con)
        data = parse_data(corpo.get("data"))
        if data < hoje():
            raise ApiErro(400, "Não é possível cancelar uma data que já passou.")
        with transacao(con):
            linha = con.execute("SELECT usuario_id, status FROM solicitacoes WHERE id = ?", (sid,)).fetchone()
            if not linha or (linha["usuario_id"] != usuario["id"] and usuario["papel"] != "moderador"):
                raise ApiErro(404, "Solicitação não encontrada.")
            if linha["status"] not in ("pendente", "aprovada"):
                raise ApiErro(409, "Esta solicitação não pode mais ser alterada.")
            cur = con.execute("DELETE FROM solicitacao_datas WHERE solicitacao_id = ? AND data = ?",
                              (sid, data.isoformat()))
            if cur.rowcount == 0:
                raise ApiErro(404, "Esta data não faz parte da solicitação.")
            restantes = datas_da_solicitacao(con, sid)
            if restantes:
                con.execute("UPDATE solicitacoes SET data = ? WHERE id = ?", (restantes[0], sid))
            else:
                con.execute("UPDATE solicitacoes SET status = 'cancelada', moderado_em = COALESCE(moderado_em, ?) "
                            "WHERE id = ?", (agora_iso(), sid))
        self._json(200, {"ok": True, "restantes": len(restantes)})

    # ---- moderação
    def r_moderacao_lista(self, con, consulta):
        self._exigir_moderador(con)
        status = (consulta.get("status") or ["pendente"])[0]
        if status not in ROTULOS_STATUS and status != "todas":
            raise ApiErro(400, "Status inválido.")
        filtro, params = ("", []) if status == "todas" else (" WHERE s.status = ?", [status])
        ordem = " ORDER BY s.data ASC, s.id ASC" if status == "pendente" else " ORDER BY s.data DESC, s.id DESC"
        linhas = con.execute(CONSULTA_SOLICITACOES + filtro + ordem + " LIMIT 300", params).fetchall()
        saida = []
        limite = hoje().isoformat()
        for r in linhas:
            item = montar_solicitacao(con, r)
            if r["status"] == "pendente":
                futuras = [d for d in item["datas"] if d >= limite]
                conf = conflitos_aprovados(con, r["laboratorio_id"], futuras, item["aulas"], r["id"])
                item["conflitos"] = conf[:MAX_CONFLITOS_LISTADOS]
                item["total_conflitos"] = len(conf)
            saida.append(item)
        total = con.execute("SELECT COUNT(*) FROM solicitacoes WHERE status = 'pendente'").fetchone()[0]
        self._json(200, {"solicitacoes": saida, "pendentes": total})

    def r_moderar(self, con, sid, corpo):
        moderador = self._exigir_moderador(con)
        acao = corpo.get("acao")
        if acao not in ("aprovar", "recusar"):
            raise ApiErro(400, "Ação inválida.")
        motivo = texto(corpo, "motivo", 0, 300, obrigatorio=False, rotulo="motivo")
        if acao == "recusar" and not motivo:
            raise ApiErro(400, "Informe o motivo da recusa para o professor.")
        with transacao(con):
            s = con.execute("SELECT * FROM solicitacoes WHERE id = ?", (sid,)).fetchone()
            if not s:
                raise ApiErro(404, "Solicitação não encontrada.")
            if s["status"] != "pendente":
                raise ApiErro(409, "Esta solicitação já foi moderada ou cancelada.")
            if acao == "aprovar":
                futuras = datas_da_solicitacao(con, sid, hoje().isoformat())
                if not futuras:
                    raise ApiErro(409, "Todas as datas desta solicitação já passaram. Só é possível recusar.")
                conf = conflitos_aprovados(con, s["laboratorio_id"], futuras,
                                           aulas_da_solicitacao(con, sid), sid)
                if conf:
                    raise ApiErro(409, "Conflito com reserva já aprovada. Recuse ou peça ajuste.",
                                  {"conflitos": conf[:MAX_CONFLITOS_LISTADOS], "total_conflitos": len(conf)})
            novo = "aprovada" if acao == "aprovar" else "recusada"
            con.execute(
                "UPDATE solicitacoes SET status = ?, motivo = ?, moderador_id = ?, moderado_em = ? WHERE id = ?",
                (novo, motivo, moderador["id"], agora_iso(), sid),
            )
        self._json(200, {"ok": True, "status": novo})

    # ---- administração de laboratórios, tipos e dias sem aula
    def r_labs_lista(self, con, consulta):
        self._exigir_moderador(con)
        self._json(200, {
            "laboratorios": [dict(r) for r in con.execute(
                "SELECT id, nome, capacidade, ativo FROM laboratorios ORDER BY nome")],
            "tipos": [dict(r) for r in con.execute("SELECT id, nome, ativo FROM tipos_atividade ORDER BY id")],
            "dias_sem_aula": [dict(r) for r in con.execute(
                "SELECT id, data, descricao FROM dias_sem_aula ORDER BY data")],
        })

    def r_lab_criar(self, con, corpo):
        self._exigir_moderador(con)
        nome = texto(corpo, "nome", 3, 80, rotulo="nome do laboratório")
        try:
            capacidade = int(corpo.get("capacidade", 30))
        except (TypeError, ValueError):
            raise ApiErro(400, "Capacidade inválida.")
        if not 1 <= capacidade <= 200:
            raise ApiErro(400, "A capacidade deve estar entre 1 e 200.")
        try:
            with transacao(con):
                cur = con.execute("INSERT INTO laboratorios (nome, capacidade) VALUES (?, ?)", (nome, capacidade))
        except sqlite3.IntegrityError:
            raise ApiErro(409, "Já existe um laboratório com este nome.")
        self._json(201, {"id": cur.lastrowid})

    def r_lab_editar(self, con, lab_id, corpo):
        self._exigir_moderador(con)
        nome = texto(corpo, "nome", 3, 80, rotulo="nome do laboratório")
        try:
            capacidade = int(corpo.get("capacidade", 30))
        except (TypeError, ValueError):
            raise ApiErro(400, "Capacidade inválida.")
        if not 1 <= capacidade <= 200:
            raise ApiErro(400, "A capacidade deve estar entre 1 e 200.")
        try:
            with transacao(con):
                cur = con.execute("UPDATE laboratorios SET nome = ?, capacidade = ? WHERE id = ?",
                                  (nome, capacidade, lab_id))
        except sqlite3.IntegrityError:
            raise ApiErro(409, "Já existe um laboratório com este nome.")
        if cur.rowcount == 0:
            raise ApiErro(404, "Laboratório não encontrado.")
        self._json(200, {"ok": True})

    def r_lab_ativo(self, con, lab_id, corpo):
        self._exigir_moderador(con)
        ativo = 1 if corpo.get("ativo") else 0
        with transacao(con):
            cur = con.execute("UPDATE laboratorios SET ativo = ? WHERE id = ?", (ativo, lab_id))
        if cur.rowcount == 0:
            raise ApiErro(404, "Laboratório não encontrado.")
        self._json(200, {"ok": True})

    def r_tipo_criar(self, con, corpo):
        self._exigir_moderador(con)
        nome = texto(corpo, "nome", 3, 80, rotulo="tipo de atividade")
        try:
            with transacao(con):
                cur = con.execute("INSERT INTO tipos_atividade (nome) VALUES (?)", (nome,))
        except sqlite3.IntegrityError:
            raise ApiErro(409, "Este tipo de atividade já existe.")
        self._json(201, {"id": cur.lastrowid})

    def r_dia_criar(self, con, corpo):
        self._exigir_moderador(con)
        data = parse_data(corpo.get("data"))
        descricao = texto(corpo, "descricao", 3, 80, rotulo="descrição")
        try:
            with transacao(con):
                cur = con.execute("INSERT INTO dias_sem_aula (data, descricao) VALUES (?, ?)",
                                  (data.isoformat(), descricao))
        except sqlite3.IntegrityError:
            raise ApiErro(409, "Esta data já está cadastrada.")
        self._json(201, {"id": cur.lastrowid})

    def r_dia_remover(self, con, dia_id):
        self._exigir_moderador(con)
        with transacao(con):
            cur = con.execute("DELETE FROM dias_sem_aula WHERE id = ?", (dia_id,))
        if cur.rowcount == 0:
            raise ApiErro(404, "Registro não encontrado.")
        self._json(200, {"ok": True})


# ---------------------------------------------------------------- adaptador WSGI

class _CabecalhosWSGI:
    """Expõe os cabeçalhos do ambiente WSGI com a interface .get() usada pelo Handler."""

    def __init__(self, environ):
        self._e = environ

    def get(self, nome, padrao=None):
        chave = nome.upper().replace("-", "_")
        if chave in ("CONTENT_TYPE", "CONTENT_LENGTH"):
            return self._e.get(chave) or padrao
        return self._e.get("HTTP_" + chave, padrao)


class HandlerWSGI(Handler):
    """Reaproveita todas as rotas do Handler dentro de uma aplicação WSGI."""

    def __init__(self, environ):  # não chama super().__init__ (não há socket)
        self.headers = _CabecalhosWSGI(environ)
        self.rfile = environ["wsgi.input"]
        self.wfile = io.BytesIO()
        self.client_address = (environ.get("REMOTE_ADDR") or "0.0.0.0", 0)
        consulta = environ.get("QUERY_STRING", "")
        self.path = environ.get("PATH_INFO", "/").replace("?", "%3F") + ("?" + consulta if consulta else "")
        self.status = 200
        self.cabecalhos = []

    def send_response(self, codigo, mensagem=None):
        self.status = codigo

    def send_header(self, chave, valor):
        self.cabecalhos.append((chave, valor))

    def end_headers(self):
        pass


def aplicacao_wsgi(environ, start_response):
    metodo = environ.get("REQUEST_METHOD", "GET")
    h = HandlerWSGI(environ)
    if metodo in ("GET", "HEAD", "POST"):
        h._despachar("POST" if metodo == "POST" else "GET")
    else:
        h._json(405, {"erro": "Método não permitido."})
    corpo = b"" if metodo == "HEAD" else h.wfile.getvalue()
    start_response(f"{h.status} {HTTPStatus(h.status).phrase}", h.cabecalhos)
    return [corpo]


# ---------------------------------------------------------------- execução local

def criar_servidor(host="127.0.0.1", porta=8000):
    iniciar_banco()
    return ThreadingHTTPServer((host, porta), Handler)


def principal():
    ap = argparse.ArgumentParser(description="Escala de Laboratórios")
    ap.add_argument("--host", default="127.0.0.1", help="endereço de escuta (use 0.0.0.0 para a rede da escola)")
    ap.add_argument("--porta", type=int, default=int(os.environ.get("PORT", 8000)))
    args = ap.parse_args()
    servidor = criar_servidor(args.host, args.porta)
    print(f"Servidor ativo em http://{args.host}:{args.porta}  (Ctrl+C para encerrar)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")
    finally:
        servidor.server_close()


if __name__ == "__main__":
    principal()
