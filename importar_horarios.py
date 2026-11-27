"""Importa o horário fixo dos laboratórios a partir de uma planilha CSV.

Cada linha é uma aula: laboratorio;dia;aula;turma;professor;componente;tipo
Aulas seguidas e idênticas (mesmo dia, turma, professor e componente) viram uma única reserva.
Cada reserva é semanal, aprovada, e pula feriados e dias sem aula já cadastrados.

Uso:
    python3 importar_horarios.py horarios_lab1.csv --fim 2026-12-18           (só mostra o que seria feito)
    python3 importar_horarios.py horarios_lab1.csv --fim 2026-12-18 --aplicar (grava no banco)

--inicio (padrão: hoje) e --fim (padrão: 31/12 do ano atual). A repetição pode durar no máximo 1 ano.
Rodar de novo é seguro: horários já gravados aparecem como conflito e são ignorados.
"""
import argparse
import csv
import sys
from datetime import date, timedelta

import server

DIAS = {"segunda": 0, "seg": 0, "terca": 1, "terça": 1, "ter": 1, "quarta": 2, "qua": 2,
        "quinta": 3, "qui": 3, "sexta": 4, "sex": 4}


def ler_csv(caminho):
    try:
        bruto = open(caminho, encoding="utf-8-sig").read()
    except UnicodeDecodeError:
        bruto = open(caminho, encoding="cp1252").read()
    linhas = bruto.splitlines()
    delim = ";" if linhas[0].count(";") >= linhas[0].count(",") else ","
    itens = []
    for n, r in enumerate(csv.DictReader(linhas, delimiter=delim), start=2):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        if not any(r.values()):
            continue
        dia = DIAS.get(r.get("dia", "").lower().replace("-feira", "").strip())
        if dia is None or not r.get("aula", "").isdigit():
            sys.exit(f"Linha {n}: dia ou aula inválidos ({r.get('dia')!r}, {r.get('aula')!r}).")
        itens.append({"lab": r["laboratorio"], "dia": dia, "aula": int(r["aula"]), "turma": r.get("turma", ""),
                      "professor": r["professor"], "componente": r["componente"],
                      "tipo": r.get("tipo") or "Aula prática"})
    return itens


def agrupar(itens):
    itens.sort(key=lambda i: (i["lab"], i["dia"], i["professor"], i["turma"], i["componente"], i["tipo"], i["aula"]))
    grupos = []
    for i in itens:
        chave = (i["lab"], i["dia"], i["professor"], i["turma"], i["componente"], i["tipo"])
        if grupos and grupos[-1]["chave"] == chave and grupos[-1]["aulas"][-1] + 1 == i["aula"]:
            grupos[-1]["aulas"].append(i["aula"])
        else:
            grupos.append({"chave": chave, "aulas": [i["aula"]]})
    return grupos


def principal():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--inicio")
    ap.add_argument("--fim")
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()

    server.iniciar_banco()
    inicio = date.fromisoformat(a.inicio) if a.inicio else server.hoje()
    fim = date.fromisoformat(a.fim) if a.fim else date(inicio.year, 12, 31)
    if fim - inicio > timedelta(days=server.MAX_REPETICAO_DIAS):
        sys.exit("O período pode ter no máximo 1 ano.")

    grupos = agrupar(ler_csv(a.csv))
    con = server.conectar()
    try:
        mod = con.execute("SELECT id FROM usuarios WHERE papel = 'moderador' ORDER BY id LIMIT 1").fetchone()["id"]
        criadas = puladas = 0
        for g in grupos:
            lab, dia, prof, turma, comp, tipo = g["chave"]
            aulas = g["aulas"]
            primeira = inicio + timedelta(days=(dia - inicio.weekday()) % 7)
            todas = [primeira + timedelta(days=7 * k) for k in range(((fim - primeira).days // 7) + 1)]
            if not todas:
                continue
            fer = server.feriados_periodo(con, todas[0], todas[-1])
            datas = [d.isoformat() for d in todas if d.isoformat() not in fer]
            rotulo = f"{lab} | dia {dia + 1}+1 | aulas {aulas} | {turma} {prof} {comp}".replace("dia %d+1" % (dia + 1), "dia " + ["seg", "ter", "qua", "qui", "sex"][dia])
            with server.transacao(con):
                lr = con.execute("SELECT id FROM laboratorios WHERE nome = ?", (lab,)).fetchone()
                if not lr:
                    if a.aplicar:
                        lid = con.execute("INSERT INTO laboratorios (nome, capacidade) VALUES (?, 30)", (lab,)).lastrowid
                    else:
                        lid = -1
                else:
                    lid = lr["id"]
                tr = con.execute("SELECT id FROM tipos_atividade WHERE nome = ?", (tipo,)).fetchone()
                if not tr:
                    if a.aplicar:
                        tid = con.execute("INSERT INTO tipos_atividade (nome) VALUES (?)", (tipo,)).lastrowid
                    else:
                        tid = -1
                else:
                    tid = tr["id"]
                conf = server.conflitos_aprovados(con, lid, datas, aulas) if lid > 0 else []
                if conf:
                    print("IGNORADA (conflito com reserva existente):", rotulo)
                    puladas += 1
                    continue
                print(("GRAVADA: " if a.aplicar else "criaria:  ") + rotulo + f" ({len(datas)} datas)")
                criadas += 1
                if not a.aplicar:
                    continue
                agora = server.agora_iso()
                sid = con.execute(
                    """INSERT INTO solicitacoes (usuario_id, laboratorio_id, tipo_id, data, repetir_ate, professor,
                       componente, turma, observacao, status, moderador_id, criado_em, moderado_em)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'aprovada', ?, ?, ?)""",
                    (mod, lid, tid, datas[0], fim.isoformat(), prof, comp, turma, mod, agora, agora)).lastrowid
                con.executemany("INSERT INTO solicitacao_aulas (solicitacao_id, aula) VALUES (?, ?)",
                                [(sid, x) for x in aulas])
                con.executemany("INSERT INTO solicitacao_datas (solicitacao_id, data) VALUES (?, ?)",
                                [(sid, d) for d in datas])
        print(f"\n{criadas} reservas {'gravadas' if a.aplicar else 'a gravar'}, {puladas} ignoradas.")
        if not a.aplicar:
            print("Nada foi gravado. Para gravar, rode de novo com --aplicar.")
    finally:
        con.close()


if __name__ == "__main__":
    principal()
