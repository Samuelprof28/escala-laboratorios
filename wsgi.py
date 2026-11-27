"""Ponto de entrada WSGI para hospedagem online (PythonAnywhere, entre outras).

No PythonAnywhere, o arquivo WSGI da aba Web deve apenas importar `application` daqui
(veja o README). Os cookies de sessão passam a exigir HTTPS, que a hospedagem já oferece.
"""
import os
import sys
from pathlib import Path

PASTA = Path(__file__).resolve().parent
if str(PASTA) not in sys.path:
    sys.path.insert(0, str(PASTA))

os.environ.setdefault("ESCALA_COOKIE_SECURE", "1")
os.environ.setdefault("ESCALA_LOG", "0")

import server  # noqa: E402

server.iniciar_banco()
application = server.aplicacao_wsgi
