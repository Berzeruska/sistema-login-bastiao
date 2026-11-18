"""Comandos de terminal do servidor.

Uso: python -m servidor <comando> [opções]
O banco padrão é dados/bastiao.sqlite3 (ou a variável BASTIAO_BANCO).
"""

import argparse
import getpass
import os
import sys

from . import cadeia, regras
from .banco import agora_utc, conectar, para_tela
from .regras import ErroRegra

BANCO_PADRAO = os.environ.get("BASTIAO_BANCO", "dados/bastiao.sqlite3")


def pedir_senha(texto: str, confirmar: bool = False) -> str:
    senha = getpass.getpass(texto)
    if confirmar and getpass.getpass("Repita a senha: ") != senha:
        raise ErroRegra("senhas_diferentes", "As senhas digitadas são diferentes.")
    return senha


def cmd_iniciar_banco(con, args):
    print(f"Banco pronto em {args.banco}.")


def cmd_criar_adm(con, args):
    if regras.existe_adm(con):
        raise ErroRegra("adm_ja_existe", "O adm já foi criado.")
    senha = pedir_senha(f"Nova senha do adm (mín. {regras.TAMANHO_MINIMO_SENHA_ADM} caracteres): ", True)
    regras.criar_adm(con, agora_utc(), senha)
    print("Adm criado.")


def cmd_criar_professor(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    regras.exigir_adm(con, senha_adm)
    senha = pedir_senha(f"Senha inicial do professor (mín. {regras.TAMANHO_MINIMO_SENHA_PROFESSOR}): ", True)
    regras.criar_professor(con, agora_utc(), senha_adm, args.usuario, args.nome, senha)
    print(f"Professor {args.usuario} criado.")


def cmd_registrar_maquina(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    token = regras.registrar_maquina(con, agora_utc(), senha_adm, args.nome, args.numero_fisico)
    print(f"Máquina {args.nome} registrada.")
    print("Token (aparece só agora; guarde para configurar o notebook):")
    print(token)


def cmd_alterar_numero_fisico(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    numero = None if args.limpar else args.numero
    if numero is None and not args.limpar:
        raise ErroRegra("dados_incompletos", "Informe --numero ou --limpar.")
    regras.alterar_numero_fisico(con, agora_utc(), senha_adm, args.maquina, numero)
    print(f"Número físico de {args.maquina}: {numero or '(vazio)'}.")


def cmd_importar_alunos(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    resultado = regras.importar_alunos(con, agora_utc(), senha_adm, args.arquivo)
    print(f"Adicionados: {resultado['adicionados']}. Já existiam (mantidos como estão): {resultado['ja_existiam']}.")
    if resultado["possiveis_duplicados"]:
        print("\nAVISO — possíveis duplicados (mesmo nome em salas diferentes). Nada foi alterado:")
        for grupo in resultado["possiveis_duplicados"]:
            salas = ", ".join(f"{a['sala']} (id {a['id']})" for a in grupo["alunos"])
            print(f"  - {grupo['nome']}: {salas}")


def cmd_verificar_cadeia(con, args):
    problemas = cadeia.verificar_tudo(con)
    if not problemas:
        print("Cadeia íntegra: nenhum problema encontrado.")
        return 0
    print(f"ATENÇÃO: {len(problemas)} problema(s) encontrado(s). O primeiro de cada tabela é onde a cadeia quebrou.")
    for p in problemas:
        print(f"  - {p['tabela']} #{p['id']}: {p['problema']}")
    return 2


def cmd_encerrar_sem_sinal(con, args):
    total = regras.encerrar_sessoes_sem_sinal(con, agora_utc())
    print(f"{total} sessão(ões) encerrada(s) como sem aviso.")


def cmd_listar_pin_compartilhado(con, args):
    linhas = regras.sessoes_com_pin_compartilhado(con)
    if not linhas:
        print("Nenhuma sessão encerrada por novo login do aluno em outra máquina.")
        return
    print("Sessões encerradas porque o mesmo aluno entrou em outra máquina (indício de PIN compartilhado):")
    for l in linhas:
        print(f"  - {l['nome']} ({l['sala']}) em {l['maquina']}: {para_tela(l['entrada'])} até {para_tela(l['saida'])}")


def cmd_rodar(con, args):
    from .api import criar_app
    con.close()
    criar_app(args.banco).run(host=args.host, port=args.porta)


def montar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m servidor", description="Servidor do Sistema Login Bastião")
    parser.add_argument("--banco", default=BANCO_PADRAO, help=f"arquivo do banco (padrão: {BANCO_PADRAO})")
    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("iniciar-banco", help="cria o banco e as tabelas").set_defaults(func=cmd_iniciar_banco)
    sub.add_parser("criar-adm", help="cria o adm do software").set_defaults(func=cmd_criar_adm)

    p = sub.add_parser("criar-professor", help="cria um professor (pede a senha do adm)")
    p.add_argument("--usuario", required=True)
    p.add_argument("--nome", required=True)
    p.set_defaults(func=cmd_criar_professor)

    p = sub.add_parser("registrar-maquina", help="registra um notebook e mostra o token")
    p.add_argument("--nome", required=True, help="ex.: NB-ESC-07")
    p.add_argument("--numero-fisico", help="número escrito atrás do notebook (opcional)")
    p.set_defaults(func=cmd_registrar_maquina)

    p = sub.add_parser("alterar-numero-fisico", help="altera o número físico de um notebook")
    p.add_argument("--maquina", required=True)
    grupo = p.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--numero")
    grupo.add_argument("--limpar", action="store_true", help="deixa o número vazio")
    p.set_defaults(func=cmd_alterar_numero_fisico)

    p = sub.add_parser("importar-alunos", help="importa alunos de um CSV com colunas nome e sala")
    p.add_argument("arquivo")
    p.set_defaults(func=cmd_importar_alunos)

    sub.add_parser("verificar-cadeia", help="verifica a cadeia de hash").set_defaults(func=cmd_verificar_cadeia)
    sub.add_parser("encerrar-sem-sinal", help="fecha sessões sem sinal há mais de 3 min").set_defaults(
        func=cmd_encerrar_sem_sinal)
    sub.add_parser("listar-pin-compartilhado", help="sessões fechadas por login do aluno em outra máquina"
                   ).set_defaults(func=cmd_listar_pin_compartilhado)

    p = sub.add_parser("rodar", help="sobe a API (servidor de desenvolvimento do Flask)")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 para aceitar a rede interna")
    p.add_argument("--porta", type=int, default=8080)
    p.set_defaults(func=cmd_rodar)
    return parser


def main(argv=None) -> int:
    args = montar_parser().parse_args(argv)
    con = conectar(args.banco)
    try:
        return args.func(con, args) or 0
    except ErroRegra as erro:
        print(f"Erro: {erro.mensagem}", file=sys.stderr)
        return 1
    except FileNotFoundError as erro:
        print(f"Erro: arquivo não encontrado: {erro.filename}", file=sys.stderr)
        return 1
    finally:
        try:
            con.close()
        except Exception:
            pass
