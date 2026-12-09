# Sistema Login Bastião

## O que é

Registro de quem usa cada notebook compartilhado da escola (Windows). O site (backend, banco e painel) fica hospedado na internet, em HTTPS; em cada notebook roda um `.exe`, sem administrador, que trava a tela. O aluno escolhe a turma, digita o e-mail escolar e um PIN de 4 dígitos, sempre conferidos no site. Cadastrado = pode; não cadastrado = recusado. O site grava entrada, sinal a cada 60 s e saída; operador, professor e adm consultam o painel.

Projeto aprovado pelo TI do Núcleo Regional de Educação (18/11/2026); hospedagem online autorizada pelo TI em 23/11/2026. **Nenhum dado real antes da autorização por escrito da escola.**

**Fonte da verdade:** `docs/ARQUITETURA_ONLINE.md`; o detalhe de cada regra está em `docs/ESPECIFICACAO.md`, e como instalar, em `docs/INSTALACAO.md`. Se algo neste arquivo ou num pedido as contradisser, pare e pergunte antes de programar. O "Registro de decisões", no fim, é histórico: as entradas antigas foram superadas pelas mais novas.

## Decisões fixas

**Base**
- Python 3.11+. Cliente: Tkinter, só com a biblioteca padrão. Servidor: Flask + SQLite (módulo `sqlite3`, sem ORM), **um processo** atrás de um proxy HTTPS (no PythonAnywhere, pela entrada `servidor/wsgi.py`; num VPS, o waitress). Painel: Jinja, sem JavaScript.
- Desenvolvimento em Ubuntu. O que só existe no Windows fica em `plataforma_windows.py`, atrás da interface `Plataforma`, com versão falsa para testes. Fora do Windows a trava não liga sem `--dev`.
- **Testes nunca abrem janela** (o `conftest.py` proíbe o tkinter).
- Hora de referência: a do servidor. No banco, UTC; na tela, America/Sao_Paulo.

**Segurança**
- PIN e senhas: só hash com sal (PBKDF2); PIN com pepper fora do banco. Comparação com `hmac.compare_digest`. Nunca texto puro, nem em log.
- Sessões, ocorrências, eventos e auditoria em **cadeia de hash**. **Nomes na exibição, chaves na cadeia:** os tipos gravados (`uso_sem_sessao`, `janela_contornada`, `apagar_pin`...) entram no hash e não mudam; renomear é só trocar o rótulo.
- **Nada apaga registro.** Retenção mínima de 1 mês; a limpeza final é um processo deliberado, à parte. A única limpeza automática é a do CSV de importação não confirmado (1 h). Um teste cobra decisão para qualquer `DELETE` novo.
- HTTPS obrigatório dos dois lados. `modo_local` (HTTP) só em 127.0.0.1, para demo e testes.
- Limite de tentativas por máquina e por aluno; por IP, só login do painel e token inválido (a escola pode sair por um único IP). **Senha de professor, operador e adm não bloqueia a conta**: espera crescente. Bloqueio por contagem é só para o PIN: do 5º erro em diante, 30 segundos entre tentativas.
- Cada notebook tem token próprio. No disco dele, só `cliente.json` (site, número, token): **nenhum dado de aluno**, fila ou log. Nada que confira a senha do adm fica no notebook.

**Login e sessão**
- O aluno escolhe a turma e digita e-mail e PIN. **Login só online: não há login provisório.** Sem internet, continua travado.
- Só cadastrados: e-mail ou turma fora da lista = "acesso não autorizado", recusa limpa e registrada.
- **Re-lock:** 2 min parado pede **só o PIN do mesmo aluno**; "Outro aluno" encerra e pede tudo. **30 min na tela bloqueada** encerra por inatividade, com a saída no momento do bloqueio.
- Sessão e cadeia guardam e-mail, turma e número da máquina do momento.
- Aluno sai da escola = **desativado**, nunca apagado.

**PIN**
- Liberação por **turma** para o cadastro inicial; por **aluno** para quem teve o PIN excluído. Só professor e operador liberam, com login próprio; **a conta adm nunca libera**.
- "Excluir PIN": um aluno por vez, com confirmação que nomeia o aluno ("Excluir o PIN de Fulano, 2º DS?"); sem pedir senha.
- **Marca amarela** = 5 erros seguidos. Aviso, não incidente; não some com o tempo.

**Trava e BURLA DO LOGIN**
- **Impedimento forte e registro, não tranca absoluta: cortina, não porta.** Sem administrador.
- Tela e vigia se reabrem; relançar **nunca** gera ocorrência.
- **BURLA DO LOGIN** (caso em preto, faixa do topo em vermelho): outra janela à vista por cima da tela + teclado/mouse em uso, 5 s contínuos, com 10 s de tolerância ao abrir. Na dúvida, não marca. Instrução: "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook.". Check **"Verificado"**: um clique, na auditoria.
- `--dev`: janela comum, sem trava e sem vigilância.

**Limites conhecidos (nunca prometer mais do que isto)**
- **Matar os dois processos juntos ("Finalizar árvore") passa sem registro até o próximo logon.** A defesa nesse caso é a **entrega física pela operadora**.
- A trava cobre **só a tela principal**: segundo monitor e projetor ficam de fora, por ora.
- Fechar a tela sem parar, desativar a inicialização automática, trocar o site no `cliente.json`, outro usuário do Windows: fora do alcance. Lista completa em `docs/ESPECIFICACAO.md`.
- Reforço recomendado ao TI, não exigido: **usuário padrão**, Gerenciador de Tarefas bloqueado, quiosque.
- **Pasta do programa:** com a trava aberta, a vigia segura os arquivos; com os dois processos mortos, quem puder escrever na pasta pode apagá-la. Recomendado: `C:\Program Files`.
- `.exe` sem assinatura: o TI libera no antivírus/SmartScreen antes do piloto (`docs/INSTALACAO.md`, seção 6).

**Fora do escopo:** registro de sites, bloqueio de teclas, câmera, captura de tela, conteúdo de arquivos. Chromebooks e tablets só no empréstimo (módulo 5); PCs Linux, fora.

## Módulos e etapas

Arquitetura online, em 7 etapas:

1. Backend HTTPS e limite de tentativas ✔
2. Turmas, e-mail, cadastro e demo ✔
3. Painel: operador, Excluir PIN, marca amarela ✔
4. Cliente online puro ✔
5. Trava que relança e BURLA só com uso contínuo ✔
6. Documentos ✔
7. `.exe` (PyInstaller via GitHub Actions) e hospedagem ← em andamento. `.exe`, workflow, download, implantação em VPS (`implantar/`) e entrada WSGI (`servidor/wsgi.py`) prontos; site no ar no PythonAnywhere (01/12); testado numa VM Windows 11 (01/12); falta publicar o programa no site real e o piloto. **Pedir autorização antes do push.** Hospedagem: PythonAnywhere (plano gratuito, renovar a cada 3 meses; conta repassada à escola). Repositório **público**, segredos fora dele.

Depois, só com pedido:

4. **Coletor de eventos do Windows** (exige administrador; só se o ambiente permitir). Logon ativo sem sessão do Bastião viraria BURLA DO LOGIN, e o logon ativo sem sessão do Bastião é o que flagraria o caminho Ctrl+Alt+Del → encerrar os processos → usar a área de trabalho. Os eventos 41 e 6008 separam queda de energia de encerramento proposital. A tabela `eventos` e `regras.registrar_evento` já existem; falta a rota da API.
5. **Tela de distribuição:** `docs/MODULO_DISTRIBUICAO.md` (aguarda definição; não implementar antes). Empréstimo só por contagem, operado por pessoa leiga.

## Como trabalhar

- Uma etapa por vez. Não comece a próxima sem pedido.
- Testes com pytest para toda regra da especificação que a etapa cobre.
- Código, comentários e mensagens em português; nomes de variáveis e funções em português, sem acento.
- Explique de forma didática e curta o que fez e por quê, sem travar o trabalho.
- Commit local ao fim de cada etapa, com mensagem descritiva. Nunca faça push sem pedido.
- Não invente requisito. O que a especificação não decide, pergunte ou registre em "Pendências".
- Mudou uma regra? Mude a especificação junto: `tests/test_online_etapa6.py` confere os valores citados nos documentos.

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
- 2026-11-20: ajustes nos módulos 1–3. Login só online: **não há login provisório**; toda sessão é verificada na entrada; sem servidor, o notebook não libera ("Sem conexão com o servidor — chame o responsável"), e a tela apagada também não. Sessão já verificada continua numa queda curta (fila + carência de 3 min). Só as turmas de DS usam os notebooks; fora da lista = "acesso não autorizado" (recusa limpa, registrada; deixa de ser a resposta genérica "dados não conferem", que fica só para PIN errado). A tela de login trava o notebook, mas é cortina, não porta: trava completa depende do TI (usuário padrão restrito, quiosque). Contorno (área de trabalho sem sessão verificada, cliente encerrado à força, janela contornada) = alerta vermelho (antes "USO INDEVIDO"; renomeado e redefinido no mesmo dia, ver abaixo), severidade alta, faixa vermelha no topo do painel e aviso na tela do notebook. Apagar PIN: um aluno por vez, confirmação com o nome, sem senha. Módulo 5: empréstimo só por contagem, operado por pessoa leiga.
- 2026-11-20 (2ª rodada): o alerta vermelho (antes "USO INDEVIDO") vira **BURLA DO LOGIN** no painel, com a instrução "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook." (só rótulo; as chaves gravadas na cadeia não mudam, a demo não precisa ser refeita). BURLA DO LOGIN só quando a máquina é usada por cima da tela de verificação (tela empurrada para trás ou minimizada com a máquina em uso); "cliente encerrado à força" sai da lista (vira ocorrência comum). Check "verificado" com um clique, na auditoria; a faixa conta só os não verificados. `--dev` nunca liga a trava. Instalador do servidor para o Linux Mint da operadora (só rede interna). Teste de calibração do PIN com limite folgado; a conta é testada à parte.
- 2026-11-23: **arquitetura online** (hospedagem autorizada pelo TI), em 7 etapas, um commit local cada: (1) backend HTTPS + limite de tentativas ✔; (2) turmas, e-mail, esquema 6 e demo ✔; (3) painel: operador, "Excluir PIN", marca amarela ✔; (4) cliente: turma + e-mail + PIN, configuração na 1ª abertura, só https, fila na memória ✔; (5) trava que relança e BURLA DO LOGIN só com uso contínuo ✔; (6) documentos; (7) `.exe`, e aí pedir o push. Decisões: no notebook ficam só URL, número e token da máquina; re-lock após **2 min** pede só o PIN do mesmo aluno, online, com "Outro aluno" (aí, login completo); sem internet o adm não desbloqueia; recriar PIN excluído exige liberação do professor; caso em preto, faixa do topo em vermelho; 5 s contínuos (configurável) de uso fora da tela e 10 s de tolerância ao abrir. Hospedagem e repositório (público ou privado) decididos na etapa 7. Dados reais só depois da autorização por escrito da escola.
- 2026-11-23 (etapa 1): HTTPS obrigatório, com recusa (403) em vez de redirecionar; `modo_local` (HTTP só em 127.0.0.1) para demo e testes. Limite de tentativas por máquina e por aluno; por IP só login do painel e token inválido, porque a escola pode sair por um único IP. Contagem na memória: um processo só. Fotos de `docs/referencias/` retiradas do repositório e do histórico (hashes dos commits mudaram).
- 2026-11-23 (etapa 2): tabela `turmas`; o **e-mail escolar** (minúsculas, só ASCII) é o identificador único do aluno; login e primeiro acesso por turma + e-mail + PIN (o e-mail precisa ser daquela turma). Cada sessão guarda o e-mail e a turma do momento, e o registro de entrada na cadeia traz e-mail, turma e número da máquina: mudar de turma não reescreve o histórico. CSV `nome,email,turma`: cria turma que falta (a prévia avisa), não muda quem já existe (avisa se a turma é outra). O adm cria turma, exclui turma vazia, cadastra e edita aluno no painel. O cliente já escolhe a turma numa lista fechada, vinda de `GET /api/notebook/turmas` (só na memória). **Senha de professor e adm sem bloqueio por erros**: limite por IP, espera crescente (após 10 erros: 1, 2, 4… até 30 s; por IP no painel, por máquina no desbloqueio do notebook) e mínimo de 10 para professor. **Desbloqueio do adm só online**: o hash da senha não sai mais do servidor. Esquema 6 (já prevê o papel `operador`, da etapa 3); banco de esquema 5 é recusado.
- 2026-11-23 (etapa 3): papel **operador** (linha em `professores` com `papel`; na auditoria, `ator_tipo` "operador"): vê registros e alertas, marca "Verificado" e exclui PIN; o resto é recusado na tela E na regra; não usa a API de professor. "Apagar PIN" virou **"Excluir PIN"** só no rótulo (a chave `apagar_pin` da auditoria não muda). **Marca amarela** = 5 ou mais PINs errados seguidos: faixa amarela em todas as páginas e lista em Turmas e PINs; some com o PIN certo, o PIN excluído ou a contagem zerada; não é ocorrência. Caso de BURLA em preto, faixa do topo em vermelho. **Domínio do e-mail** configurável (`dominios_email`; padrão `escola.pr.gov.br`; exato, sem subdomínio). **Retenção: nada apaga registro** (mínimo de 1 mês; a final com a escola; limpeza só por processo deliberado, depois); a única limpeza automática é a do CSV de importação não confirmado, após 1 h. Turma que já teve liberação de PIN não é excluída.
- 2026-11-23 (ajustes da etapa 3): o operador também **libera a recriação de PIN** (liberação da turma, igual ao professor); continua sem zerar contagem. **Desativar aluno** (adm): tratado como não cadastrado no login e no primeiro acesso, não volta da tela bloqueada nem retoma sessão; nada é apagado, reativar devolve o mesmo PIN, e a importação não reativa (avisa). Esquema 7.
- 2026-11-23 (etapa 4): no disco do notebook só o `cliente.json` (site, número, token); fila e estado na memória; sem arquivo de log; sem `cryptography`. Configuração na 1ª abertura, confirmada em `GET /api/notebook/maquina`; a tela cobre o notebook. Só `https://` (`http` só em 127.0.0.1 com `--dev`), certificado conferido, redirecionamento recusado, timeout de 8 s. Só vale como resposta um JSON do Bastião: página de erro ou de portal conta como sem rede (não libera e não descarta registro). **Re-lock: 2 min, só o PIN do mesmo aluno, online; "Outro aluno" encerra e pede o login completo.** O tempo não é editável no notebook. Como a fila é da memória, saem as ocorrências `fila_*` e `cliente_encerrado_a_forca` (as chaves continuam aceitas, por causa da cadeia) e o servidor não acusa mais fila nova nem número pulado. Retomada recusada se houve login posterior do aluno ou na máquina.
- 2026-11-23 (liberação e inatividade): liberação por **turma** só para o cadastro inicial; por **aluno** (`liberar_pin_do_aluno`) para quem teve o PIN excluído (`alunos.pin_excluido_em`), 30 min, uma por exclusão. Só professor e operador liberam, com login próprio; a conta adm não libera (continua podendo excluir PIN). **30 min na tela bloqueada** encerram a sessão (`tipo_encerramento` "inatividade"), com a saída no momento do bloqueio; os sinais da tela bloqueada ficam marcados na cadeia, e a saída nunca é anterior ao último sinal em uso. Esquema 8.
- 2026-11-23 (etapa 5): **vigia** (`cliente/vigia.py`): dois processos do mesmo programa que se reabrem (tela e vigia), sem administrador; início automático em HKCU. Relançar nunca gera ocorrência. Só param com "Fechar o Bastião" (manutenção, depois da senha do adm online; código de saída 77) ou com o Windows desligando; desligamento cancelado ou não concluído em 60 s volta ao normal, e a sessão só é encerrada quando ele é confirmado. Fora do Windows a trava não liga sem `--dev`. **BURLA DO LOGIN** (`cliente/burla.py`): outra janela à vista por cima da tela + teclado/mouse em uso, contínuo por 5 s, com 10 s de tolerância ao abrir ou voltar; configurável no site (`vigia`, entregue em `/api/notebook/turmas`, com faixa segura no cliente). A detecção roda numa thread que não espera a rede. Janela minimizada ou escondida, sozinha, não marca mais. A turma é uma lista fixa na tela (lista suspensa seria escondida pela trava).
- 2026-12-09 (instalação simples): o notebook se configura **só com o número**: o endereço vem no programa (`cliente/configuracao.py`, `SITE_DO_PROGRAMA`; `BASTIAO_SITE` troca nos testes) e o token vem de `POST /api/notebook/configurar` (`regras.configurar_notebook`, sem senha, limite `configurar_ip` por IP; número novo cria `NB-<número>`, número existente recebe token novo e o antigo para de valer; auditoria `notebook_configurado` / `notebook_reconfigurado`, ator `maquina`). Token recusado com a tela no login: o cliente apaga o `cliente.json` e a vigia reabre pedindo o número. O adm publica o `Bastiao.zip` pelo painel (*Baixar o programa → Publicar*; só nessa rota e só com adm logado o limite de envio passa de 2 MB).
- 2026-12-07 (PIN e senha do dia): **excluir o PIN já libera** aquele aluno a criar outro em "Primeiro acesso" (sai `liberar_pin_do_aluno`, a rota e o botão "Liberar novo PIN"; a liberação da turma continua só para o cadastro inicial). **Senha do dia** (`regras.senha_do_dia`): HMAC da `chave_secreta` com a data de Brasília, 8 caracteres `ABCD-EFGH`; só o adm vê (*Máquinas*); no campo do PIN da tela de login libera o notebook em manutenção (`POST /api/notebook/senha-do-dia`); certa ou errada vai para a auditoria como `entrada_senha_do_dia` / `senha_do_dia_errada` (ator `maquina`), com a espera crescente da senha do adm.
- 2026-11-23 (etapa 6): `ESPECIFICACAO.md`, `INSTALACAO.md` e este arquivo reescritos para a arquitetura online. A especificação v2 substitui a v1 e ainda precisa ser apresentada ao TI e à direção. Limites sem administrador explícitos nos quatro documentos.
- 2026-11-23 (etapa 7, 1ª parte): `empacotar/` (PyInstaller, arquivo único, sem console, sem UPX, sem administrador) e `.github/workflows/exe.yml`: testes no Linux, build e teste de fumaça num Windows real (a tela volta, a vigia volta, uma instância só, abre no logon). Ações fixadas por SHA; nenhum segredo. `publicar-cliente` + *Baixar o programa* no painel (com login; só entrega o arquivo cujo SHA-256 é o publicado). No `.exe` de arquivo único, a tela sai se matarem só o processo de fora; um erro não tratado encerra o processo, para a vigia reabrir. Padronizado "DS". Nomes fictícios em `MODULO_DISTRIBUICAO.md`. Histórico reescrito (nomes e e-mail de autor); os hashes citados antes desta data não existem mais.
- 2026-11-24 (etapa 7, 2ª parte): reabertura da trava medida no Windows do Actions (workflow `medir`, 10 vezes cada, Defender em tempo real desligado): arquivo único 1,95 s (1,85 a 2,23), pasta 0,28 s (0,25 a 0,45). **O formato entregue continua o arquivo único** até decisão. `implantar/`: Caddyfile, serviço e backup gerados de um `implantacao.conf` (domínio, destinos e caminhos fora do código; sem segredo), com `conferir`, `gerar` e `instalar`. Código do root, serviço sem privilégio; `servidor.json` fora da pasta de dados e fora do backup. Backup diário: banco e âncora datados, em dois destinos, sem sobrescrever nem apagar; disco não montado falha; cadeia quebrada copia, avisa e não ancora. Ensaio completo em máquina descartável (Ubuntu 24.04 e Debian 12). Nenhum servidor real nem domínio.
- 2026-11-24 (formato de pasta): o programa dos notebooks passa a ser uma **pasta** (PyInstaller, `Bastiao.exe` + `_internal`), entregue em `Bastiao.zip`; substitui o arquivo único. Um processo por papel: saiu o tratamento do "processo de fora". **Versão = hash da pasta inteira** (caminho + conteúdo de todo arquivo, menos `desktop.ini` e `Thumbs.db`); o site faz a mesma conta sobre o `.zip` (`servidor/pacote.py`), que é conferido antes de publicar. O hash é calculado em segundo plano, depois de a tela abrir. A vigia segura os arquivos do programa enquanto roda (sem isso, apagar um bastaria para a tela não voltar). O teste de fumaça extrai e prova o próprio `.zip` entregue. Backup: um disco que não monta não impede mais o backup de começar (achado no ensaio do Actions).
- 2026-11-30: **hospedagem no PythonAnywhere** (substitui o VPS da escola/Núcleo): conta criada para o serviço e repassada à escola; o TI aceitou o plano gratuito, com renovação manual a cada 3 meses. Entrada `servidor/wsgi.py`: confia no proxy como o waitress (`proxy_confiavel` "*": só o proxy da hospedagem alcança o programa; IP e esquema pelo N-ésimo valor da direita em `X-Forwarded-*`), apaga os cabeçalhos de proxy, recusa `modo_local` e exige o banco em caminho absoluto; no 1º pedido, uma linha no log com o IP visto, para conferir `proxies`. Backup por *Scheduled task* diária (âncora + cópia, no mesmo disco), baixado à mão toda semana. **Repositório público** (antes, privado). O caminho do VPS (`implantar/`) fica no repositório como alternativa. Token de máquina nunca começa com "-".
- 2026-12-01: **teste numa VM Windows 11 LTSC** (usuário padrão, `C:\Program Files`, site de teste em HTTPS): checklist do piloto passou (ver `INSTALACAO.md`, 10). Achado e corrigido: numa **área de trabalho virtual nova** (Win+Ctrl+D) a tela ficava esquecida na outra; agora a trava, a cada 250 ms, leva a tela para a área à vista (`IVirtualDesktopManager`, API documentada; usa a área da janela da frente ou de outra janela visível nela; área vazia fica sem cobertura até se abrir algo). O menu Iniciar fica por cima da tela (é do Windows), mas o que se abre por ele fica atrás.
