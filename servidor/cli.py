"""Comandos de terminal do servidor.

Uso: python -m servidor <comando> [opções]
Banco padrão: dados/bastiao.sqlite3 (ou a variável BASTIAO_BANCO).
Configuração: config/servidor.json (ou a variável BASTIAO_CONFIG).
"""

import argparse
import getpass
import os
import sys
import time

from . import cadeia, regras, seguranca
from .banco import ErroBanco, agora_utc, conectar, copiar_banco, para_tela, para_texto
from .configuracao import (CAMINHO_PADRAO, ALVO_CONFERENCIA_PIN, DOMINIOS_PADRAO, PROXY_CONFIAVEL_PADRAO,
                           ErroConfiguracao,
                           carregar_configuracao, gerar_configuracao)
from .regras import ErroRegra

BANCO_PADRAO = os.environ.get("BASTIAO_BANCO", "dados/bastiao.sqlite3")


def pedir_senha(texto: str, confirmar: bool = False) -> str:
    senha = getpass.getpass(texto)
    if confirmar and getpass.getpass("Repita a senha: ") != senha:
        raise ErroRegra("senhas_diferentes", "As senhas digitadas são diferentes.")
    return senha


def _cfg(args):
    return carregar_configuracao(args.config)


def _arquivo_ancora(args, obrigatorio: bool):
    if args.ancora:
        return os.path.abspath(args.ancora)
    try:
        return _cfg(args).arquivo_ancora
    except ErroConfiguracao:
        if obrigatorio:
            raise
        return None


def _medir_conferencia_pin(iteracoes: int, vezes: int = 5) -> float:
    pepper = os.urandom(32)
    guardado = seguranca.gerar_hash_pin("1234", pepper, iteracoes)
    tempos = []
    for _ in range(vezes):
        inicio = time.perf_counter()
        seguranca.conferir_hash_pin("1234", pepper, guardado)
        tempos.append(time.perf_counter() - inicio)
    return sorted(tempos)[len(tempos) // 2]  # mediana


# ------------------------------------------------------------------ comandos

def cmd_instalar(con, args):
    print("Medindo esta máquina para calibrar o PIN...")
    cfg = gerar_configuracao(args.config, iteracoes_pin=args.iteracoes_pin, arquivo_ancora=args.arquivo_ancora,
                             proxy_confiavel=args.proxy_confiavel, proxies=args.proxies,
                             dominios_email=args.dominio_email or DOMINIOS_PADRAO)
    tempo = _medir_conferencia_pin(cfg.iteracoes_pin)
    print(f"Configuração criada em {os.path.abspath(args.config)}.")
    print(f"PIN: {cfg.iteracoes_pin} iterações, conferência em {tempo * 1000:.0f} ms nesta máquina.")
    print(f"Arquivo de âncoras: {cfg.arquivo_ancora}")
    print("IMPORTANTE: guarde uma cópia deste arquivo SEPARADA do backup do banco.")
    print("Sem ele, nenhum PIN confere e todos os alunos precisam refazer o cadastro.")


def cmd_medir_pin(con, args):
    cfg = _cfg(args)
    tempo = _medir_conferencia_pin(cfg.iteracoes_pin)
    print(f"PIN: {cfg.iteracoes_pin} iterações, conferência em {tempo * 1000:.0f} ms nesta máquina "
          f"(alvo: até {ALVO_CONFERENCIA_PIN * 1000:.0f} ms).")


def cmd_iniciar_banco(con, args):
    print(f"Banco pronto em {args.banco}.")


def cmd_criar_adm(con, args):
    if regras.existe_adm(con):
        if getattr(args, "se_nao_existir", False):
            print("O adm já existe; nada a fazer.")
            return
        raise ErroRegra("adm_ja_existe", "O adm já foi criado.")
    senha = pedir_senha(f"Nova senha do adm (mín. {regras.TAMANHO_MINIMO_SENHA_ADM} caracteres): ", True)
    regras.criar_adm(con, agora_utc(), senha)
    print("Adm criado.")


def cmd_trocar_senha_adm(con, args):
    atual = pedir_senha("Senha atual do adm: ")
    regras.exigir_adm(con, agora_utc(), atual, "trocar_senha_adm")
    nova = pedir_senha(f"Nova senha do adm (mín. {regras.TAMANHO_MINIMO_SENHA_ADM} caracteres): ", True)
    regras.trocar_senha_adm(con, agora_utc(), atual, nova)
    print("Senha do adm trocada.")


def cmd_criar_professor(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    regras.exigir_adm(con, agora_utc(), senha_adm, f"criar_{args.papel}")
    senha = pedir_senha(f"Senha inicial do {args.papel} (mín. {regras.TAMANHO_MINIMO_SENHA_PROFESSOR}): ", True)
    regras.criar_professor(con, agora_utc(), senha_adm, args.usuario, args.nome, senha, args.papel)
    print(f"{args.papel.capitalize()} {args.usuario} criado.")


def cmd_registrar_maquina(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    token = regras.registrar_maquina(con, agora_utc(), senha_adm, args.nome, args.numero_fisico)
    print(f"Máquina {args.nome} registrada.")
    print("Token (aparece só agora; guarde para configurar o notebook):")
    print(token)


def cmd_revogar_maquina(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    regras.revogar_maquina(con, agora_utc(), senha_adm, args.nome)
    print(f"Máquina {args.nome} revogada: o token dela não é mais aceito.")


def cmd_reemitir_token(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    token = regras.reemitir_token(con, agora_utc(), senha_adm, args.nome)
    print(f"Novo token da máquina {args.nome} (aparece só agora; configure-o no notebook):")
    print(token)


def cmd_alterar_numero_fisico(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    numero = None if args.limpar else args.numero
    regras.alterar_numero_fisico(con, agora_utc(), senha_adm, args.maquina, numero)
    print(f"Número físico de {args.maquina}: {numero or '(vazio)'}.")


def cmd_importar_alunos(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    # Sem arquivo de configuração, vale o domínio padrão.
    dominios = _cfg(args).dominios_validos() if os.path.exists(args.config) else None
    resultado = regras.importar_alunos(con, agora_utc(), senha_adm, args.arquivo, dominios=dominios)
    print(f"Adicionados: {resultado['adicionados']}. Já existiam (mantidos como estão): {resultado['ja_existiam']}.")
    if resultado["turmas_criadas"]:
        print(f"Turmas criadas: {', '.join(resultado['turmas_criadas'])}.")
    for a in resultado["turma_diferente"]:
        print(f"AVISO — {a['nome']} ({a['email']}) está em {a['turma_atual']}; no arquivo, {a['turma_arquivo']}. "
              "Não mudou: corrija no painel.")
    for a in resultado["desativados"]:
        print(f"AVISO — {a['nome']} ({a['email']}) está desativado e continua assim.")
    if resultado["possiveis_duplicados"]:
        print("\nAVISO — possíveis duplicados (mesmo nome com e-mails diferentes). Nada foi alterado:")
        for grupo in resultado["possiveis_duplicados"]:
            quem = ", ".join(f"{a['email']} ({a['turma']})" for a in grupo["alunos"])
            print(f"  - {grupo['nome']}: {quem}")


def cmd_verificar_cadeia(con, args):
    ancora = _arquivo_ancora(args, obrigatorio=False)
    problemas = cadeia.verificar_tudo(con, ancora)
    if ancora is None:
        print("(Sem arquivo de configuração: a comparação com a âncora foi pulada.)")
    else:
        ultima = cadeia.ultima_ancora(ancora) if os.path.exists(ancora) else None
        if ultima:
            print(f"Comparado com a âncora de {para_tela(ultima['gravada_em'])}.")
        else:
            print("(Nenhuma âncora gravada ainda; rode gravar-ancora.)")
    if not problemas:
        print("Cadeia íntegra: nenhum problema encontrado.")
        return 0
    print(f"ATENÇÃO: {len(problemas)} problema(s) encontrado(s). O primeiro de cada tabela é onde a cadeia quebrou.")
    for p in problemas:
        print(f"  - {p['tabela']} #{p['id']}: {p['problema']}")
    return 2


def cmd_gravar_ancora(con, args):
    caminho = _arquivo_ancora(args, obrigatorio=True)
    try:
        ancora = cadeia.gravar_ancora(con, caminho, para_texto(agora_utc()))
    except ValueError as erro:
        print(f"Erro: {erro} Rode verificar-cadeia para ver onde.", file=sys.stderr)
        return 2
    print(f"Âncora gravada em {caminho} ({para_tela(ancora['gravada_em'])}):")
    for tabela, ponta in ancora["cadeias"].items():
        print(f"  - {tabela}: registro {ponta['ultimo_id']}, hash {ponta['hash'][:16]}…")
    print("Dica: copie este arquivo para fora do servidor (outro PC, pendrive, e-mail do TI).")


def cmd_copiar_banco(con, args):
    try:
        destino = copiar_banco(con, args.destino, agora_utc())
    except FileExistsError as erro:
        print(f"Erro: {erro} já existe; nada foi sobrescrito.", file=sys.stderr)
        return 1
    print(f"Cópia verificada gravada em {destino}.")


def cmd_registrar_versao_cliente(con, args):
    if args.pasta:
        from cliente.integridade import hash_da_versao
        hash_versao = hash_da_versao(args.pasta)
    else:
        hash_versao = args.hash
    senha_adm = pedir_senha("Senha do adm: ")
    regras.registrar_versao_cliente(con, agora_utc(), senha_adm, hash_versao, args.descricao)
    print(f"Versão do cliente registrada: {hash_versao}")


def cmd_publicar_cliente(con, args):
    senha_adm = pedir_senha("Senha do adm: ")
    publicado = regras.publicar_cliente(con, agora_utc(), senha_adm, args.banco, args.arquivo, args.versao)
    print(f"Versão {args.versao} publicada no painel (Baixar o programa).")
    print(f"SHA-256 do Bastiao.zip: {publicado['sha256']}")
    print(f"SHA-256 do Bastiao.exe: {publicado['exe_sha256']}")
    print(f"Versão (pasta inteira): {publicado['versao_hash']}")


def cmd_semear_demo(con, args):
    from .demo import semear_demo
    con.close()
    resultado = semear_demo(args.banco, args.config, banco_real=BANCO_PADRAO)
    print(f"Banco de DEMONSTRAÇÃO criado em {args.banco}: {resultado['sessoes']} sessões, "
          f"{resultado['ocorrencias']} ocorrências (dados fictícios).")
    print(f"\nPara abrir o painel:\n  python -m servidor --banco {args.banco} --config {args.config} rodar")
    print("  e no navegador: http://127.0.0.1:8080/painel/")
    usuario, senha = resultado["adm"]
    print(f"\nAdm: usuário {usuario}, senha {senha}")
    for usuario, senha, trocou in resultado["professores"]:
        extra = "" if trocou else "  (primeiro acesso: vai pedir para trocar a senha)"
        print(f"Professor: usuário {usuario}, senha {senha}{extra}")
    usuario, senha = resultado["operador"]
    print(f"Operador: usuário {usuario}, senha {senha}")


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
        print(f"  - {l['nome']} ({l['turma']}) em {l['maquina']}: {para_tela(l['entrada'])} até {para_tela(l['saida'])}")


def opcoes_do_waitress(cfg) -> dict:
    """Em quem o waitress acredita quando um cabeçalho diz "vim por https".

    Cabeçalhos X-Forwarded-* de qualquer outro endereço são apagados antes de
    chegar ao programa: ninguém finge HTTPS nem falsifica o IP de origem.
    """
    if cfg.modo_local:
        # Sem proxy. Os cabeçalhos ficam para o programa ver e recusar o pedido
        # (sinal de que puseram um proxy ou túnel na frente do modo local).
        return {"clear_untrusted_proxy_headers": False}
    return {"trusted_proxy": cfg.proxy_confiavel, "trusted_proxy_count": cfg.proxies,
            "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto"},
            "clear_untrusted_proxy_headers": True}


def cmd_rodar(con, args):
    from .api import criar_app
    cfg = _cfg(args)
    con.close()
    if cfg.modo_local and args.host not in ("127.0.0.1", "::1", "localhost"):
        raise ErroRegra("modo_local", "O modo local é HTTP sem proteção: só escuta em 127.0.0.1.")
    if args.dev and not cfg.modo_local:
        raise ErroRegra("dev_so_local", "--dev só funciona com \"modo_local\": true na configuração.")
    app = criar_app(args.banco, cfg)
    if args.dev:
        print("Servidor de DESENVOLVIMENTO do Flask (não use na escola).")
        app.run(host=args.host, port=args.porta)
        return
    import waitress
    if cfg.modo_local:
        print(f"Modo LOCAL (só esta máquina): http://{args.host}:{args.porta}/painel/")
    else:
        print(f"Bastião escutando em {args.host}:{args.porta} ({args.threads} threads), atrás do proxy HTTPS "
              f"({cfg.proxy_confiavel}). Pedidos sem HTTPS são recusados.")
    waitress.serve(app, host=args.host, port=args.porta, threads=args.threads, **opcoes_do_waitress(cfg))


class _ConexaoNula:
    def close(self):
        pass


def montar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m servidor", description="Servidor do Sistema Login Bastião")
    parser.add_argument("--banco", default=BANCO_PADRAO, help=f"arquivo do banco (padrão: {BANCO_PADRAO})")
    parser.add_argument("--config", default=CAMINHO_PADRAO, help=f"arquivo de configuração (padrão: {CAMINHO_PADRAO})")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("instalar", help="gera o arquivo de configuração (uma vez, na instalação)")
    p.add_argument("--iteracoes-pin", type=int, help="pula a calibração e usa este valor")
    p.add_argument("--arquivo-ancora", help="onde gravar as âncoras (padrão: ./ancoras/ancoras.jsonl, absoluto)")
    p.add_argument("--proxy-confiavel", default=PROXY_CONFIAVEL_PADRAO,
                   help="IP do proxy que termina o HTTPS (padrão: %(default)s), ou * se só ele alcança a porta")
    p.add_argument("--proxies", type=int, default=1, help="quantos proxies em sequência (padrão: 1)")
    p.add_argument("--dominio-email", action="append", metavar="DOMINIO",
                   help=f"domínio aceito no e-mail do aluno; repita para mais de um (padrão: {DOMINIOS_PADRAO[0]})")
    p.set_defaults(func=cmd_instalar)
    sub.add_parser("medir-pin", help="mede o tempo de uma conferência de PIN").set_defaults(func=cmd_medir_pin)

    sub.add_parser("iniciar-banco", help="cria o banco e as tabelas").set_defaults(func=cmd_iniciar_banco)
    p = sub.add_parser("criar-adm", help="cria o adm do software")
    p.add_argument("--se-nao-existir", action="store_true", help="se o adm já existe, não faz nada")
    p.set_defaults(func=cmd_criar_adm)
    sub.add_parser("trocar-senha-adm", help="troca a senha do adm").set_defaults(func=cmd_trocar_senha_adm)

    p = sub.add_parser("criar-professor", help="cria um professor ou operador (pede a senha do adm)")
    p.add_argument("--usuario", required=True)
    p.add_argument("--nome", required=True)
    p.add_argument("--papel", choices=regras.PAPEIS, default="professor")
    p.set_defaults(func=cmd_criar_professor)

    p = sub.add_parser("registrar-maquina", help="registra um notebook e mostra o token")
    p.add_argument("--nome", required=True, help="ex.: NB-ESC-07")
    p.add_argument("--numero-fisico", help="número escrito atrás do notebook (opcional)")
    p.set_defaults(func=cmd_registrar_maquina)

    p = sub.add_parser("revogar-maquina", help="invalida o token de um notebook")
    p.add_argument("--nome", required=True)
    p.set_defaults(func=cmd_revogar_maquina)

    p = sub.add_parser("reemitir-token", help="gera um token novo para uma máquina revogada")
    p.add_argument("--nome", required=True)
    p.set_defaults(func=cmd_reemitir_token)

    p = sub.add_parser("alterar-numero-fisico", help="altera o número físico de um notebook")
    p.add_argument("--maquina", required=True)
    grupo = p.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--numero")
    grupo.add_argument("--limpar", action="store_true", help="deixa o número vazio")
    p.set_defaults(func=cmd_alterar_numero_fisico)

    p = sub.add_parser("importar-alunos", help="importa alunos de um CSV com colunas nome, email e turma")
    p.add_argument("arquivo")
    p.set_defaults(func=cmd_importar_alunos)

    for nome, func, ajuda in (("verificar-cadeia", cmd_verificar_cadeia, "verifica a cadeia de hash e a âncora"),
                              ("gravar-ancora", cmd_gravar_ancora, "grava o último hash de cada cadeia fora do banco")):
        p = sub.add_parser(nome, help=ajuda)
        p.add_argument("--ancora", help="arquivo de âncoras (padrão: o do arquivo de configuração)")
        p.set_defaults(func=func)

    p = sub.add_parser("copiar-banco", help="backup seguro do banco em uso")
    p.add_argument("--destino", required=True, help="arquivo ou pasta (na pasta, o nome leva data e hora)")
    p.set_defaults(func=cmd_copiar_banco)

    p = sub.add_parser("registrar-versao-cliente", help="registra o hash oficial dos arquivos do cliente")
    grupo = p.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--pasta", help="pasta do cliente (calcula o hash)")
    grupo.add_argument("--hash", help="hash já calculado (64 caracteres hexadecimais)")
    p.add_argument("--descricao", help="ex.: v1.0 piloto")
    p.set_defaults(func=cmd_registrar_versao_cliente)

    p = sub.add_parser("publicar-cliente", help="põe o .zip do programa para download no painel e registra o hash dele")
    p.add_argument("arquivo", help="o Bastiao.zip gerado pelo GitHub Actions")
    p.add_argument("--versao", required=True, help="ex.: 1.0.0")
    p.set_defaults(func=cmd_publicar_cliente)

    sub.add_parser("semear-demo", help="cria um banco de DEMONSTRAÇÃO com dados fictícios (nunca no real)"
                   ).set_defaults(func=cmd_semear_demo)

    sub.add_parser("encerrar-sem-sinal", help="fecha sessões sem sinal há mais de 3 min").set_defaults(
        func=cmd_encerrar_sem_sinal)
    sub.add_parser("listar-pin-compartilhado", help="sessões fechadas por login do aluno em outra máquina"
                   ).set_defaults(func=cmd_listar_pin_compartilhado)

    p = sub.add_parser("rodar", help="sobe o servidor (waitress)")
    p.add_argument("--host", default="127.0.0.1", help="onde escutar (padrão: só esta máquina, atrás do proxy HTTPS)")
    p.add_argument("--porta", type=int, default=8080)
    p.add_argument("--threads", type=int, default=16)
    p.add_argument("--dev", action="store_true", help="usa o servidor de desenvolvimento do Flask (só no modo local)")
    p.set_defaults(func=cmd_rodar)
    return parser


def main(argv=None) -> int:
    args = montar_parser().parse_args(argv)
    if args.comando == "semear-demo":  # não abre o banco
        try:
            return args.func(_ConexaoNula(), args) or 0
        except (ErroRegra, ErroConfiguracao) as erro:
            print(f"Erro: {getattr(erro, 'mensagem', erro)}", file=sys.stderr)
            return 1
    try:
        con = conectar(args.banco)
    except ErroBanco as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    try:
        return args.func(con, args) or 0
    except (ErroRegra, ErroConfiguracao) as erro:
        print(f"Erro: {getattr(erro, 'mensagem', erro)}", file=sys.stderr)
        return 1
    except FileNotFoundError as erro:
        print(f"Erro: arquivo não encontrado: {erro.filename}", file=sys.stderr)
        return 1
    finally:
        try:
            con.close()
        except Exception:
            pass
