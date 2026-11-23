"""Teste de carga: N notebooks fazendo login quase juntos e mandando sinais.

Sobe o servidor de verdade (waitress, HTTP de verdade) num banco temporário,
com o PIN nas iterações calibradas para esta máquina (~100 ms).

Uso direto (simulação completa, sinais a cada 60 s):
    python -m tests.carga --notebooks 30 --rodadas 5 --intervalo 60

O pytest roda uma versão curta em tests/test_carga.py.
"""

import argparse
import http.client
import json
import random
import statistics
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path

import waitress

from servidor import configuracao, regras, seguranca
from servidor.api import criar_app
from servidor.banco import agora_utc, conectar, para_texto, transacao

SENHA_ADM = "senha-do-adm-carga"


def preparar(pasta: Path, notebooks: int, iteracoes_pin: int):
    """Cria banco, máquinas e alunos (em turmas diferentes), já com PIN."""
    cfg = configuracao.Configuracao(pepper=b"c" * 32, iteracoes_pin=iteracoes_pin,
                                    chave_secreta="carga", arquivo_ancora=str(pasta / "ancoras.jsonl"),
                                    modo_local=True)
    caminho = pasta / "carga.sqlite3"
    con = conectar(caminho)
    agora = agora_utc()
    regras.criar_adm(con, agora, SENHA_ADM)
    csv = pasta / "alunos.csv"
    linhas = ["nome,email,turma"] + [f"Aluno Carga {i:02d},aluno{i:02d}@escola.example,{i % 6 + 1}º {'ABC'[i % 3]}" for i in range(notebooks)]
    csv.write_text("\n".join(linhas), encoding="utf-8")
    regras.importar_alunos(con, agora, SENHA_ADM, csv, dominios=("escola.example",))

    alunos, tokens = [], []
    with transacao(con):
        for i in range(notebooks):
            _, email, turma = linhas[i + 1].split(",")
            pin = f"{i:04d}"
            con.execute("UPDATE alunos SET pin_hash = ? WHERE email = ?",
                        (seguranca.gerar_hash_pin(pin, cfg.pepper, iteracoes_pin), email))
            alunos.append({"email": email, "turma": turma, "pin": pin})
            token = seguranca.gerar_token()
            con.execute("INSERT INTO maquinas (nome, token_hash, criado_em) VALUES (?, ?, ?)",
                        (f"NB-CARGA-{i:02d}", seguranca.hash_token(token), para_texto(agora)))
            tokens.append(token)
    con.close()
    return caminho, cfg, alunos, tokens


def subir_servidor(caminho, cfg, threads: int):
    app = criar_app(caminho, cfg)
    servidor = waitress.create_server(app, host="127.0.0.1", port=0, threads=threads)
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    return servidor.effective_port, servidor


def _pedido(porta, metodo, caminho, token, corpo=None):
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=30)
    inicio = time.perf_counter()
    try:
        conexao.request(metodo, caminho, body=json.dumps(corpo) if corpo is not None else None,
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        resposta = conexao.getresponse()
        dados = resposta.read()
        return resposta.status, time.perf_counter() - inicio, dados
    finally:
        conexao.close()


def simular(porta, alunos, tokens, rodadas: int, intervalo: float, espalhar: float):
    """Cada notebook: login (todos soltos juntos por uma barreira), depois um
    sinal a cada `intervalo` s (com até `espalhar` s de diferença entre eles),
    e por fim o encerramento."""
    tempos = defaultdict(list)
    erros = []
    trava = threading.Lock()
    largada = threading.Barrier(len(tokens))

    def anotar(tipo, status, duracao, corpo, esperado):
        with trava:
            tempos[tipo].append(duracao)
            if status != esperado:
                erros.append((tipo, status, corpo[:200].decode("utf-8", "replace")))

    def notebook(i):
        token, aluno = tokens[i], alunos[i]
        try:
            largada.wait()
            status, duracao, corpo = _pedido(porta, "POST", "/api/notebook/login", token, aluno)
            anotar("login", status, duracao, corpo, 201)
            if status != 201:
                return
            sessao = json.loads(corpo)["sessao_id"]
            base = time.monotonic()
            for rodada in range(1, rodadas + 1):
                alvo = base + rodada * intervalo + random.uniform(0, espalhar)
                time.sleep(max(0.0, alvo - time.monotonic()))
                status, duracao, corpo = _pedido(porta, "POST", f"/api/notebook/sessoes/{sessao}/sinal", token)
                anotar("sinal", status, duracao, corpo, 200)
            status, duracao, corpo = _pedido(porta, "POST", f"/api/notebook/sessoes/{sessao}/encerramento", token)
            anotar("encerramento", status, duracao, corpo, 200)
        except Exception as erro:  # noqa: BLE001 — queremos contar qualquer falha
            with trava:
                erros.append(("excecao", None, repr(erro)))

    fios = [threading.Thread(target=notebook, args=(i,)) for i in range(len(tokens))]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    return tempos, erros


def resumir(tempos) -> dict:
    resumo = {}
    for tipo, lista in tempos.items():
        resumo[tipo] = {
            "pedidos": len(lista),
            "media_ms": round(statistics.mean(lista) * 1000, 1),
            "pior_ms": round(max(lista) * 1000, 1),
        }
    return resumo


def executar(notebooks=30, rodadas=3, intervalo=60.0, espalhar=1.0, threads=16, iteracoes_pin=None):
    iteracoes_pin = iteracoes_pin or configuracao.calibrar_iteracoes_pin()
    with tempfile.TemporaryDirectory() as pasta:
        caminho, cfg, alunos, tokens = preparar(Path(pasta), notebooks, iteracoes_pin)
        porta, servidor = subir_servidor(caminho, cfg, threads)
        try:
            tempos, erros = simular(porta, alunos, tokens, rodadas, intervalo, espalhar)
        finally:
            servidor.close()
        con = conectar(caminho)
        from servidor.cadeia import verificar_tudo
        problemas = verificar_tudo(con)
        sessoes = con.execute("SELECT COUNT(*) FROM sessoes WHERE tipo_encerramento = 'normal'").fetchone()[0]
        con.close()
    return {
        "notebooks": notebooks, "rodadas": rodadas, "intervalo_s": intervalo, "threads": threads,
        "iteracoes_pin": iteracoes_pin, "resumo": resumir(tempos), "erros": erros,
        "problemas_na_cadeia": problemas, "sessoes_encerradas_normalmente": sessoes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--notebooks", type=int, default=30)
    parser.add_argument("--rodadas", type=int, default=5)
    parser.add_argument("--intervalo", type=float, default=60)
    parser.add_argument("--espalhar", type=float, default=1.0, help="diferença máxima entre os sinais (s)")
    parser.add_argument("--threads", type=int, default=16)
    args = parser.parse_args()
    resultado = executar(args.notebooks, args.rodadas, args.intervalo, args.espalhar, args.threads)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
