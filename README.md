# Escala de Laboratórios (Projeto Integrador, Programação Web)

Sistema web para solicitação e consulta da escala dos laboratórios do Colégio Estadual Professora Dirce Celestino do Amaral.

## O que o sistema faz

- Cadastro e login de professores.
- Solicitação de horário: nome do professor, componente curricular, turma, tipo de atividade (7 tipos iniciais), laboratório, data e aulas.
- **Repetição semanal**: ao marcar "Repetir toda semana", a reserva se repete até a data escolhida (máximo de 1 ano). Datas de feriado são puladas e informadas.
- Moderação: o moderador aprova ou recusa (recusa exige motivo). Conflitos de horário são bloqueados.
- Consulta pública da escala semanal, sem login.
- **Feriados**: nacionais, Sexta-feira Santa, pontos facultativos (Carnaval, Quarta de Cinzas, Corpus Christi) e dias sem aula do calendário estadual 2026 (Decreto 12.134/2025). A moderação pode cadastrar outros dias (feriado municipal, conselho de classe).
- Cancelamento de uma única data ou de toda a série.
- **Moderador com controle total**: cria reservas já aprovadas (em nome de qualquer professor, com repetição semanal), edita qualquer reserva (laboratório, aulas, professor, componente, turma, datas) e cancela qualquer reserva ou data. Conflitos de horário continuam bloqueados.

Grade: aulas às 07:15, 08:05, 08:55, intervalo 09:45 a 10:05, aulas às 10:05, 10:55 e 11:45 (até 12:30).

Observação: o Paraná não tem feriado estadual próprio desde a Lei 18.384/2014 (revogou o 19 de dezembro).

## Rodar no seu computador

Requer Python 3.10 ou superior. Não precisa instalar nada.

```
python3 server.py
```

Abra http://localhost:8000. Na primeira execução o terminal mostra o e-mail e a senha do moderador. Para trocar a senha depois:

```
python3 redefinir_senha.py
```

## Testes

```
python3 -I -m unittest discover -s tests -v
```

## Publicar online de graça (PythonAnywhere)

O GitHub não é necessário para isso. O banco SQLite fica no disco da hospedagem e persiste.

1. Crie uma conta gratuita em pythonanywhere.com.
2. Aba **Files**: envie `escala-laboratorio.zip` (Upload a file).
3. Aba **Consoles** > **Bash**: `unzip escala-laboratorio.zip` e depois `cd escala-laboratorio && python3 -c "import server; server.iniciar_banco()"`. Anote o e-mail e a senha do moderador exibidos (ou use `python3 redefinir_senha.py`).
4. Aba **Web** > **Add a new web app** > **Manual configuration** > escolha a versão do Python (3.10 ou superior).
5. Em **Source code**, informe `/home/SEU_USUARIO/escala-laboratorio`.
6. Clique no link do arquivo WSGI e substitua todo o conteúdo por:

```python
import sys
caminho = "/home/SEU_USUARIO/escala-laboratorio"
if caminho not in sys.path:
    sys.path.insert(0, caminho)
from wsgi import application
```

7. Volte à aba Web e clique em **Reload**. O endereço será `https://SEU_USUARIO.pythonanywhere.com`.
8. No plano gratuito, a aplicação precisa ser renovada periodicamente pelo botão de extensão na aba Web. Confira o prazo atual no painel.

Não use Render gratuito para este projeto: o disco é efêmero e o banco seria apagado.

## Importar um horário fixo (planilha)

Preencha um CSV com as colunas `laboratorio;dia;aula;turma;professor;componente;tipo` (veja `horarios_lab1.csv`, que também abre no Excel e no Google Planilhas). Depois:

```
python3 importar_horarios.py horarios_lab1.csv --fim 2026-12-18           # só mostra o que seria criado
python3 importar_horarios.py horarios_lab1.csv --fim 2026-12-18 --aplicar # grava
```

As reservas ficam aprovadas, semanais, e pulam feriados e dias sem aula. Rodar de novo ignora o que já existe.

## Alterações comuns

- Dias sem aula, laboratórios e tipos de atividade: menu **Laboratórios** (logado como moderador).
- Variáveis de ambiente opcionais: `ESCALA_ADMIN_EMAIL`, `ESCALA_ADMIN_SENHA`, `ESCALA_DB`, `PORT`.

## Estrutura

- `server.py`: API REST, regras de negócio, banco SQLite, adaptador WSGI.
- `wsgi.py`: ponto de entrada para hospedagem.
- `static/`: página, estilos e JavaScript.
- `tests/test_fluxo.py`: testes de ponta a ponta (servidor próprio e WSGI).
