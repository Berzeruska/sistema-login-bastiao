# Sistema Login Bastião

## O que é

Registro de quem usa cada notebook compartilhado da escola (Windows). O aluno digita sala + nome + PIN de 4 dígitos, conferidos no servidor contra a lista da turma (nenhuma lista de nomes é mostrada). O sistema grava entrada, saída e um sinal a cada 60 s; os notebooks guardam tudo numa fila local e enviam a um servidor central; professor e adm consultam um painel.

Projeto aprovado pelo TI do Núcleo Regional de Educação.

**Fonte da verdade:** `docs/ESPECIFICACAO.md`. Se algo neste arquivo ou num pedido a contradisser, pare e pergunte antes de programar.

## Decisões fixas

- Python 3.11+.
- Cliente: Tkinter. Servidor: Flask + SQLite (módulo `sqlite3` da biblioteca padrão, sem ORM). Painel: templates Jinja do próprio Flask, sem framework de front-end.
- PIN e senhas: só hash com sal (PBKDF2 via `hashlib.pbkdf2_hmac`); comparação com `hmac.compare_digest`. Nunca texto puro, nem em log.
- Sessões, eventos e auditoria em **cadeia de hash**: cada registro guarda o hash do anterior; existe uma função que verifica a cadeia inteira e aponta onde quebrou.
- Hora de referência: a do servidor. No banco, UTC; na tela, America/Sao_Paulo.
- Cada notebook tem token próprio; a API recusa envio sem token válido.
- A partir do 5º PIN errado seguido no mesmo aluno, cada nova tentativa só é aceita 30 segundos depois do último erro (sem bloqueio). O acerto e o professor zeram a contagem. Cada tentativa errada vai para a auditoria com o nome da máquina de onde veio.
- Nenhum PIN nem hash de PIN fica guardado no notebook. Sem rede: login provisório, conferido depois pelo servidor (PIN errado ou nome inexistente → sessão suspeita).
- **Fase atual: sem trava pesada** (sem quiosque nem Shell Launcher). Compensação: o painel marca "uso sem registro" quando o Windows registra logon numa máquina e não há sessão do software no mesmo período.
- O login roda **só em notebooks Windows**. Chromebooks e tablets entram apenas no controle de empréstimo (módulo 5). Os PCs Linux do laboratório ficam fora.
- Cada notebook tem um **número físico** (escrito na parte de trás). Ele é um campo da máquina, que só o adm altera, com registro na auditoria. Será preenchido manualmente na implantação; até lá, fica opcional.
- Fora do escopo: registro de sites, bloqueio de teclas ou atalhos, câmera, captura de tela, conteúdo de arquivos.
- O desenvolvimento é feito em Ubuntu. A parte que só existe no Windows (leitura do Event Log) fica atrás de uma interface, com uma versão falsa para testes no Linux.

## Módulos, em ordem

1. **Servidor base:** banco, cadeia de hash, importação da lista de alunos (CSV), API de cadastro de PIN, login, sinal e encerramento; autenticação de professor e adm. ✔ concluído
2. **Cliente Tkinter:** tela de login em tela cheia, fila local cifrada (Fernet), sinal a cada 60 s. ✔ concluído (parte só-Windows ainda não testada num Windows)
   - O aluno **digita** sala e nome (campos de texto, sem lista); o servidor normaliza e confere.
   - Pendência (a), resolvida: sessão fechada por falta de sinal é retomada sozinha com o token de sessão (sessão nova "retomada"); com a tela apagada, só depois do PIN.
   - Pendência (b), resolvida: desbloqueio do adm sem rede contra o hash guardado no notebook, com registro pela fila.
3. **Painel web:** sessões com filtros, gestão de professores e PINs, troca de senha. ✔ concluído
   - Mostrar ao adm: sessões suspeitas, sessões com relógio a revisar, ocorrências de adulteração e máquinas suspeitas (versão do cliente desconhecida ou ausente).
   - Cadastro de professores simples como cadastrar um produto num PDV: formulário curto (nome, usuário, senha inicial), lista com busca e botão de ativar/desativar.
   - Sessões encerradas por "novo login do aluno em outra máquina" (indício de PIN compartilhado) devem ser fáceis de consultar.
4. **Coletor de eventos do Windows** + detecção de uso sem registro. ← próximo
   - A tela "Uso sem registro" do painel já existe, vazia, à espera destes dados.
   - Pendência (g): a tabela `eventos` e `regras.registrar_evento` já existem (com cadeia de hash); falta a rota da API que os notebooks usarão para enviar os eventos.
5. **Tela de distribuição:** ver `docs/MODULO_DISTRIBUICAO.md` (aguarda definição; não implementar antes).
6. **Build:** .exe com PyInstaller via GitHub Actions (`windows-latest`).

## Como trabalhar

- Um módulo por vez. Não comece o próximo sem pedido.
- Testes com pytest para toda regra da especificação que o módulo cobre.
- Código, comentários e mensagens em português; nomes de variáveis e funções em português, sem acento.
- Explique de forma didática e curta o que fez e por quê, sem travar o trabalho.
- Commit local ao fim de cada módulo, com mensagem descritiva. Nunca faça push sem pedido.
- Não invente requisito. O que a especificação não decide, pergunte ou registre em "Pendências".

## Resumo obrigatório ao final de cada tarefa

Use exatamente este formato:

- **Feito:** o que foi entregue.
- **Arquivos:** criados e alterados.
- **Como testar:** os comandos.
- **Decisões que tomei:** cada uma com o porquê.
- **Pendências / dúvidas:** o que ficou em aberto.
- **Aula rápida:** o fundamento técnico principal do módulo, em 3 a 5 linhas.

## Registro de decisões

- 2026-11-04: especificação escrita e enviada ao TI do Núcleo.
- 2026-11-18: Núcleo autorizou. MVP sem trava pesada; a detecção de uso sem registro compensa.
- 2026-11-18: o TI pediu a tela de distribuição (módulo 5).
- 2026-11-18: login só em notebooks Windows; Chromebooks e tablets só no empréstimo; laboratório Linux fora. Número físico do notebook: só o adm altera. Sem planilha colorida no sistema.
- 2026-11-18: módulo 1. Login com sessão já aberta (mesma máquina, ou mesmo aluno em outra) encerra a anterior como "sem aviso", com saída no último sinal, gravando o motivo ("novo login na mesma máquina" ou "novo login do aluno em outra máquina"). O segundo indica PIN compartilhado e tem consulta própria.
- 2026-11-18: reimportação do CSV só adiciona alunos novos; quem já existe (nome + sala) fica como está. Ao final, avisa possíveis duplicados (mesmo nome em sala diferente), sem alterar nada.
- 2026-11-18: até o painel (módulo 3), professores são criados pelo comando `criar-professor`, que pede a senha do adm e grava na auditoria.
- 2026-11-18: ajustes do módulo 1. PIN com pepper (HMAC com chave fora do banco, em `config/servidor.json`, gerado por `instalar`) antes do PBKDF2; iterações do PIN calibradas na instalação para ~100 ms; senhas continuam com 600 mil. O aluno digita sala e nome (sem lista); erros de nome, sala e PIN têm a mesma resposta genérica. Bloqueado, sem PIN e já tem PIN mantêm mensagem própria. Senhas de professor e adm: 5 erros seguidos bloqueiam por 15 min, toda tentativa errada vai para a auditoria. Carência de 3 min ao ligar o servidor. Novos comandos: revogar-maquina, trocar-senha-adm, gravar-ancora. Servidor de produção: waitress.
- 2026-11-18: ajustes finais do módulo 1. Bloqueio do aluno passa a ser temporário (15 min; professor libera antes); cada PIN errado vai para a auditoria com a máquina. Caminho da âncora absoluto, no `config/servidor.json`. Comando `reemitir-token` (só para máquina revogada). Login do professor bloqueado responde igual a usuário inexistente e senha errada. Guia do TI em `docs/INSTALACAO.md`.
- 2026-11-18: módulo 2. Bloqueio do aluno trocado por espera de 30 s a partir do 5º PIN errado seguido. Cliente: login provisório sem rede (sem PIN nem hash no notebook), espera de 30 s lembrada a partir do que o servidor informou, tela apagada pede o PIN (offline: confere depois), botão "Outro aluno", retomada com token de sessão. Horário offline: hora do notebook corrigida pela diferença de relógios; mais de 5 min marca a sessão para revisão. Integridade: o servidor guarda o hash oficial do cliente (`registrar-versao-cliente`); máquina ativa com hash diferente ou ausente fica suspeita. Comando `copiar-banco`.
- 2026-11-18: módulo 3. Painel em `/painel/`, servido pelo mesmo servidor (Flask + Jinja, CSS próprio, nenhum JavaScript). Login por cookie de sessão (HttpOnly, SameSite=Strict, 8 h) e CSRF em todo formulário; CSP bloqueia script e estilo embutidos. O adm entra com o usuário fixo "adm" (reservado). Professor com senha inicial troca a senha antes de usar o painel ou a API. Turnos do filtro no `servidor.json` (padrão: manhã 07:00–12:10, do horário da escola; tarde 12:10–18:00 e noite 18:00–23:00, a confirmar). Comando `semear-demo` cria um banco de demonstração (recusa o banco real e bancos com dados).
