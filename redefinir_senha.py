#!/usr/bin/env python3
"""Redefine a senha de uma conta de moderação sem apagar usuários nem reservas.

Uso (na pasta do projeto, com o servidor parado ou ligado):
    python redefinir_senha.py
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import server  # noqa: E402


def principal():
    server.iniciar_banco()
    con = server.conectar()
    try:
        moderadores = con.execute(
            "SELECT id, nome, email FROM usuarios WHERE papel = 'moderador' ORDER BY id").fetchall()
        if not moderadores:
            print("Nenhuma conta de moderação encontrada.")
            return 1
        print("Contas de moderação:")
        for m in moderadores:
            print(f"  {m['id']}: {m['email']}")
        escolhido = moderadores[0]
        if len(moderadores) > 1:
            resposta = input("Digite o número da conta que deseja redefinir: ").strip()
            achados = [m for m in moderadores if str(m["id"]) == resposta]
            if not achados:
                print("Conta não encontrada.")
                return 1
            escolhido = achados[0]
        nova = getpass.getpass(f"Nova senha para {escolhido['email']} (mínimo 8 caracteres): ")
        if len(nova) < 8:
            print("A senha deve ter pelo menos 8 caracteres.")
            return 1
        if nova != getpass.getpass("Repita a nova senha: "):
            print("As senhas não conferem.")
            return 1
        con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?", (server.hash_senha(nova), escolhido["id"]))
        con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (escolhido["id"],))
        print(f"Senha redefinida. Entre com o e-mail {escolhido['email']} e a nova senha.")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(principal())
