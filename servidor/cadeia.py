"""Cadeia de hash: cada registro guarda o hash do anterior.

hash = SHA-256( tabela, id, hash_anterior, campos do registro )

Se alguém alterar um campo, o hash daquela linha deixa de bater.
Se recalcular o hash da linha alterada, a linha seguinte deixa de bater
(o hash_anterior dela aponta para o valor antigo).
Se apagar uma linha do meio, sobra um buraco na numeração e a ligação quebra.
Se apagar a última, o contador do SQLite (sqlite_sequence) fica maior que o
último id existente.

Âncora: quem tem acesso total ao banco pode reescrever a cadeia inteira (e o
contador). Para pegar isso, `gravar_ancora` copia o último hash de cada cadeia
para um arquivo FORA do banco. Se depois o registro ancorado sumir ou mudar de
hash, a verificação acusa.
"""

import hashlib
import json
import sqlite3
from pathlib import Path

HASH_INICIAL = "0" * 64

# Campos protegidos de cada tabela encadeada, em ordem fixa.
CAMPOS = {
    "registros_sessao": (
        "sessao_id", "tipo", "horario", "aluno_id", "maquina_id",
        "tipo_encerramento", "motivo_encerramento", "origem", "detalhe", "hora_notebook",
    ),
    "eventos": ("recebido_em", "maquina_id", "codigo", "horario_maquina", "detalhes"),
    "ocorrencias": (
        "recebido_em", "maquina_id", "tipo", "horario", "hora_notebook", "sessao_id", "aluno_id", "detalhes",
    ),
    "auditoria": ("horario", "ator_tipo", "ator_id", "acao", "alvo", "detalhes"),
    "navegacao": (
        "recebido_em", "maquina_id", "horario", "hora_notebook", "navegador", "url", "titulo",
        "sessao_id", "aluno_id", "email", "turma",
    ),
}


def calcular_hash(tabela: str, id_registro: int, hash_anterior: str, dados: dict) -> str:
    conteudo = json.dumps(
        {
            "tabela": tabela,
            "id": id_registro,
            "hash_anterior": hash_anterior,
            "dados": [dados.get(campo) for campo in CAMPOS[tabela]],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def _proximo_id(con: sqlite3.Connection, tabela: str) -> int:
    linha = con.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (tabela,)).fetchone()
    return (linha["seq"] if linha else 0) + 1


def anexar(con: sqlite3.Connection, tabela: str, **dados) -> int:
    """Grava um registro novo no fim da cadeia. Chamar dentro de `transacao()`."""
    if tabela not in CAMPOS:
        raise ValueError(f"tabela sem cadeia: {tabela}")
    ultimo = con.execute(f"SELECT hash FROM {tabela} ORDER BY id DESC LIMIT 1").fetchone()
    hash_anterior = ultimo["hash"] if ultimo else HASH_INICIAL
    novo_id = _proximo_id(con, tabela)
    novo_hash = calcular_hash(tabela, novo_id, hash_anterior, dados)
    campos = CAMPOS[tabela]
    colunas = ", ".join(("id",) + campos + ("hash_anterior", "hash"))
    marcas = ", ".join("?" * (len(campos) + 3))
    valores = [novo_id] + [dados.get(c) for c in campos] + [hash_anterior, novo_hash]
    con.execute(f"INSERT INTO {tabela} ({colunas}) VALUES ({marcas})", valores)
    return novo_id


def verificar_tabela(con: sqlite3.Connection, tabela: str) -> list[dict]:
    """Percorre a cadeia de uma tabela e devolve a lista de problemas."""
    problemas = []
    esperado_anterior = HASH_INICIAL
    esperado_id = 1
    for linha in con.execute(f"SELECT * FROM {tabela} ORDER BY id"):
        dados = dict(linha)
        if dados["id"] != esperado_id:
            problemas.append({
                "tabela": tabela, "id": dados["id"],
                "problema": f"faltam os registros {esperado_id} a {dados['id'] - 1} (apagados?)",
            })
        if dados["hash_anterior"] != esperado_anterior:
            problemas.append({
                "tabela": tabela, "id": dados["id"],
                "problema": "hash_anterior não bate com o registro anterior "
                            "(o anterior foi alterado ou apagado)",
            })
        recalculado = calcular_hash(tabela, dados["id"], dados["hash_anterior"], dados)
        if recalculado != dados["hash"]:
            problemas.append({
                "tabela": tabela, "id": dados["id"],
                "problema": "conteúdo alterado (o hash não confere)",
            })
        esperado_anterior = dados["hash"]
        esperado_id = dados["id"] + 1

    ultimo_emitido = _proximo_id(con, tabela) - 1
    if ultimo_emitido >= esperado_id:
        problemas.append({
            "tabela": tabela, "id": ultimo_emitido,
            "problema": f"registros {esperado_id} a {ultimo_emitido} foram apagados do fim da cadeia",
        })
    return problemas


def verificar_sessoes_contra_cadeia(con: sqlite3.Connection) -> list[dict]:
    """Confere se a tabela `sessoes` (estado) bate com `registros_sessao` (cadeia)."""
    problemas = []
    for s in con.execute("SELECT * FROM sessoes ORDER BY id"):
        registros = con.execute(
            "SELECT * FROM registros_sessao WHERE sessao_id = ? ORDER BY id", (s["id"],)
        ).fetchall()
        por_tipo = {}
        for r in registros:
            por_tipo.setdefault(r["tipo"], []).append(r)
        entrada = por_tipo.get("entrada", [])
        saida = por_tipo.get("saida", [])
        sinais = por_tipo.get("sinal", [])

        def acusar(texto):
            problemas.append({"tabela": "sessoes", "id": s["id"], "problema": texto})

        if len(entrada) != 1:
            acusar("sessão sem registro de entrada na cadeia")
            continue
        e = entrada[0]
        if (s["entrada"], s["aluno_id"], s["maquina_id"], s["origem"]) != (
            e["horario"], e["aluno_id"], e["maquina_id"], e["origem"]
        ):
            acusar("entrada, aluno, máquina ou origem diferem da cadeia")
        try:
            gravado = json.loads(e["detalhe"] or "{}")
        except ValueError:  # mexido à mão: o hash da linha já acusa; aqui não pode quebrar a verificação
            gravado = {}
        if (s["email"], s["turma"]) != (gravado.get("email"), gravado.get("turma")):
            acusar("e-mail ou turma diferem da cadeia")
        ultimo = sinais[-1]["horario"] if sinais else e["horario"]
        if s["ultimo_sinal"] != ultimo:
            acusar("último sinal difere da cadeia")
        if saida:
            f = saida[-1]
            if (s["saida"], s["tipo_encerramento"], s["motivo_encerramento"]) != (
                f["horario"], f["tipo_encerramento"], f["motivo_encerramento"]
            ):
                acusar("saída, tipo ou motivo do encerramento diferem da cadeia")
        elif s["saida"] is not None:
            acusar("sessão marcada como encerrada, mas a cadeia não tem a saída")
        if bool(s["suspeita"]) != bool(por_tipo.get("suspeita")):
            acusar("marca de suspeita difere da cadeia")
        if bool(s["revisar_relogio"]) != bool(por_tipo.get("revisar_relogio")):
            acusar("marca de relógio a revisar difere da cadeia")
    return problemas


# ------------------------------------------------------------------- âncora

def ponta_da_cadeia(con: sqlite3.Connection, tabela: str) -> dict:
    linha = con.execute(f"SELECT id, hash FROM {tabela} ORDER BY id DESC LIMIT 1").fetchone()
    return {"ultimo_id": linha["id"], "hash": linha["hash"]} if linha else {"ultimo_id": 0, "hash": HASH_INICIAL}


def gravar_ancora(con: sqlite3.Connection, caminho: str | Path, gravada_em: str) -> dict:
    """Acrescenta ao arquivo uma linha JSON com a ponta de cada cadeia.

    Recusa se a cadeia já estiver quebrada: ancorar uma cadeia adulterada
    "lavaria" a adulteração.
    """
    problemas = verificar_tudo(con, caminho)
    if problemas:
        raise ValueError(f"A cadeia tem {len(problemas)} problema(s); a âncora não foi gravada.")
    ancora = {"gravada_em": gravada_em, "cadeias": {t: ponta_da_cadeia(con, t) for t in CAMPOS}}
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("a", encoding="utf-8") as arquivo:
        arquivo.write(json.dumps(ancora, ensure_ascii=False) + "\n")
    return ancora


def ultima_ancora(caminho: str | Path) -> dict | None:
    caminho = Path(caminho)
    if not caminho.exists():
        return None
    linhas = [l for l in caminho.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not linhas:
        return None
    return json.loads(linhas[-1])


def verificar_contra_ancora(con: sqlite3.Connection, caminho: str | Path) -> list[dict]:
    try:
        ancora = ultima_ancora(caminho)
    except json.JSONDecodeError:
        return [{"tabela": "ancora", "id": 0, "problema": f"arquivo de âncora {caminho} ilegível"}]
    if ancora is None:
        return []
    problemas = []
    for tabela, ponta in ancora.get("cadeias", {}).items():
        if tabela not in CAMPOS or not ponta.get("ultimo_id"):
            continue
        linha = con.execute(f"SELECT hash FROM {tabela} WHERE id = ?", (ponta["ultimo_id"],)).fetchone()
        quando = ancora.get("gravada_em", "?")
        if linha is None:
            problemas.append({"tabela": tabela, "id": ponta["ultimo_id"],
                              "problema": f"registro ancorado em {quando} não existe mais (apagado)"})
        elif linha["hash"] != ponta["hash"]:
            problemas.append({"tabela": tabela, "id": ponta["ultimo_id"],
                              "problema": f"hash difere da âncora de {quando} (cadeia reescrita)"})
    return problemas


def verificar_tudo(con: sqlite3.Connection, caminho_ancora: str | Path | None = None) -> list[dict]:
    problemas = []
    for tabela in CAMPOS:
        problemas.extend(verificar_tabela(con, tabela))
    problemas.extend(verificar_sessoes_contra_cadeia(con))
    if caminho_ancora:
        problemas.extend(verificar_contra_ancora(con, caminho_ancora))
    return problemas
