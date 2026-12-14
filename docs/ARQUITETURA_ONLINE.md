# Arquitetura online — Sistema Login Bastião (v2)

Substitui o modelo de servidor em rede local. Hospedagem online autorizada pelo TI em 23/11/2026.

## O que mudou, em uma linha

De "servidor instalado no Linux Mint, só rede interna" para "backend e banco hospedados num site (HTTPS), com um `.exe` baixável em cada notebook que valida o login pela internet". Sem sudo, sem servidor local.

## Componentes

- **Site (backend + API + banco):** hospedado, em HTTPS. Guarda turmas, alunos, PINs (hash), máquinas e todos os registros. É a única fonte da verdade; nenhum dado de aluno fica no PC.
- **Painel web do admin:** a gestão, no mesmo site. Operador, professor e adm entram pelo navegador.
- **Cliente (`.exe`):** baixado do site (num `.zip`, formato de pasta), roda em cada notebook como usuário comum. É a tela de bloqueio; pergunta ao site e obedece.

## Identidade e login

- Cada aluno é cadastrado numa **turma**, com o **e-mail escolar** como identificador único. Domínio aceito: **@escola.pr.gov.br** (configurável em `dominios_email`, no `servidor.json`; pode haver mais de um).
- Na tela do note: o aluno **escolhe a turma** (lista das turmas cadastradas), digita o **e-mail** e o **PIN**. O site valida.
- **Quem não está cadastrado — e-mail desconhecido ou turma não cadastrada — não passa da tela.** A trava continua.

## PIN

- Criado uma única vez, no primeiro acesso, e guardado como hash no site.
- Só se recria depois que o **operador** (ou o professor, ou o adm) clica em **"Excluir PIN"** no painel, com confirmação que nomeia o aluno. Toda exclusão vai para a auditoria.
- **Liberação:** o cadastro **inicial** é liberado por **turma** (30 min). Quem libera a turma é o professor, o operador ou o adm (o adm desde 09/12/2026). O **reset** de PIN esquecido não tem liberação à parte: **excluir o PIN já deixa aquele aluno** criar outro na hora (desde 07/12/2026).

## Fluxo do aluno

1. Liga o note → o `.exe` abre a tela de bloqueio: tela cheia, sem X, sempre por cima; se fechada, **volta sozinha**.
2. Escolhe a turma, digita e-mail e PIN.
3. O `.exe` envia ao site; o site valida.
4. **Validou:** a tela some e o note libera. O site grava o log (e-mail, número da máquina, hora).
5. Durante o uso, o `.exe` avisa o site de tempos em tempos (60 s). Numa queda curta de rede, os avisos esperam **na memória** e sobem depois; se o `.exe` fechar, o site encerra a sessão pelo último aviso.
6. **Ocioso por 5 minutos** (ou tela do Windows bloqueada, troca de usuário do Windows, volta da suspensão): a tela volta e pede só o **PIN do mesmo aluno**, validado online, para outra pessoa não herdar a sessão. O botão **"Outro aluno"** encerra a sessão e pede o login completo. (5 min desde 14/12/2026; antes, 2 min; antes ainda, 30 s e login completo.)
6a. **50 minutos depois do login:** a sessão acaba (aviso 1 minuto antes) e a tela pede o login completo; entra qualquer aluno, inclusive o mesmo. Durante a sessão, um botão **"Sair"** fica no canto da tela. (Decidido em 14/12/2026.)
7. **30 minutos na tela bloqueada:** a sessão é encerrada, com a saída no momento do bloqueio ("encerrada por inatividade"). Não é burla. Quem voltar faz login novo.
8. **PIN errado ou sem internet:** continua travado.

## Bloqueios e alertas

- **5 PINs errados seguidos → bloqueio de 30 segundos + marca AMARELA no painel** ("precisa de reset de PIN"). É aviso, não incidente: a maioria é aluno que esqueceu o PIN.
- **BURLA DO LOGIN (preto):** só quando a máquina é **usada de verdade sem sessão válida** — alguém contornou e operou o desktop.
  - A tela **voltar sozinha** depois de fechada **NÃO é burla**; é o comportamento normal e **nunca** gera preto.
  - Heurística sem admin: o agente olha uma vez por segundo. Só marca preto se, sem sessão válida, houver **outra janela à vista por cima da tela** E **teclado ou mouse em uso** nela, de forma contínua, por **5 segundos** (configurável: `vigia.segundos`). Outro programa com o foco, mas escondido atrás da tela, não conta. Cada abertura ou volta da tela tem **10 s de tolerância** (`vigia.tolerancia`); a corrida do relançamento nunca cruza esse limite. Leitura incerta zera a contagem.
  - Na dúvida, **não marca**. O log preto precisa ser confiável.
  - Limite honesto: sem admin, detectar "desktop em uso" é aproximado; alguns contornos podem ficar só como suspeita, não preto. O flagrante perfeito depende de sinal do sistema (logon do Windows), que pede admin — fora deste modelo.
- Cada caso preto tem o check **"Verificado"** (um clique, sem texto), que o tira da faixa vermelha e grava quem verificou.

## O número da máquina

- Cada notebook tem um número fixo, posto **manualmente, uma vez**, na configuração inicial do `.exe`: é a **única** coisa que se digita na instalação (decidido em 09/12/2026).
- Fica no PC junto do endereço do site, do **token da máquina** e da **impressão da senha mestra** daquela máquina (nunca a senha). Sem internet, alguns **eventos da máquina** (fechado à força, desligamento inesperado, senha mestra usada; só tipo e hora) esperam em `%LOCALAPPDATA%\Bastiao` até o site confirmar, por no máximo 7 dias e 200 itens (desde 14/12/2026). **Nenhum dado de aluno, nenhum PIN** e nenhum log ficam no notebook.
- O endereço do site vem dentro do programa. Ao configurar, o notebook manda o número e o site devolve o token (`POST /api/notebook/configurar`): número novo cria a máquina, número existente passa para este notebook e o anterior volta a pedir o número. A tela de configuração também cobre o notebook; se o arquivo for apagado ou estragado, ou o token for recusado, ela volta.
- Um note sem número configurado não valida; pede a configuração.

## Segurança (agora na internet)

- **HTTPS obrigatório** — o backend fica exposto à internet, não mais só à rede interna.
- PIN e senhas: hash com sal e **pepper** (chave fora do banco). A **cadeia de hash** dos registros se mantém.
- **Limite de tentativas na rede** (rate limiting) nas rotas de login, porque agora qualquer um na internet alcança a API.
- **Senha de professor e adm: sem bloqueio por erros** (nem por conta, nem por conta + IP); senão, qualquer um na internet trancaria a conta alheia. A defesa é a senha forte (professor: mínimo 10; adm: mínimo 12), o limite por IP e a espera crescente por IP. Toda senha errada vai para a auditoria. O bloqueio por contagem fica só para o PIN, que é fraco (espera de 30 s). (Decidido em 23/11/2026.)
- **No notebook, só a senha mestra daquela máquina** (desde 14/12/2026; saíram o desbloqueio do adm pelo Ctrl+Shift+F12 e a senha do dia). Ela confere **sem internet**, pela impressão guardada no `cliente.json` (PBKDF2), e fecha o Bastião só até o próximo logon; o site a troca depois de usada. A senha do adm continua sem nada no notebook que a confira. Isso muda de propósito a regra antiga "nada que confere senha fica no notebook": o pior que a senha mestra faz é fechar um notebook, o mesmo que o Gerenciador de Tarefas.
- Cada máquina tem um **token**, entregue ao se configurar pelo número; o site recusa quem não tem.
- Painel: cookie protegido (CSRF, SameSite, HttpOnly); troca de senha no 1º acesso do professor.
- Registrar por escrito a autorização da escola/TI para os dados dos alunos (menores) ficarem hospedados.

## Retenção dos registros

- **Os registros são mantidos:** sessões, ocorrências, eventos, auditoria e a cadeia de hash. Retenção **mínima de 1 mês**; a final é definida com a escola.
- **Nenhum processo automático apaga registro ou mexe na cadeia.** A limpeza de fim de retenção é um processo deliberado, a ser feito depois, à parte.
- A única limpeza automática é a do **CSV de importação abandonado** (enviado e não confirmado): o arquivo é apagado depois de 1 hora. Ele não é registro.

## A trava, com honestidade

Sem admin, o `.exe` é um **impedimento forte e um registrador**, não uma tranca absoluta: quem souber mata o processo. A **restrição real às turmas de DS** (Desenvolvimento de Sistemas) é a **entrega física** dos notes pela operadora, só para essas turmas; o software registra quem usou e denuncia o contorno que consegue ver.

- **Matar os dois processos juntos** ("Finalizar árvore de processos") **passa sem registro até o próximo logon**: só então aparece o caso "fechado à força" (BURLA), separado de queda de energia pelos eventos 41/6008 do Windows; se o Windows não deixar ler os eventos, fica como "desligamento inesperado", sem alarme. A defesa nesse caso é a **entrega física pela operadora**.
- **A trava cobre só a tela principal.** Segundo monitor e projetor ficam de fora, por ora.
- A lista completa está em `ESPECIFICACAO.md`, "Limites conhecidos".

## O que sai e o que entra

**Sai (obsoleto):** o instalador de servidor para o Linux Mint; a restrição "só rede interna" (403); todo o modelo de implantação em LAN. (O login provisório já havia saído.)

**Entra:** a hospedagem do backend no site; o download do `.exe` pelo site; a configuração do cliente apontando para a URL pública; o rate limiting.

## Papéis

- **Operador** (sala dos PCs, leigo): vê os registros e alertas, marca "Verificado", exclui PIN e libera o cadastro da turma, igual ao professor: um PIN esquecido é resolvido por uma pessoa só. Não zera contagem nem gerencia cadastros.
- **Professor:** libera o cadastro da turma, vê o painel, exclui PIN, marca "Verificado", zera a contagem de erros e **manda notebooks ao login** (todos ou um; desde 14/12/2026).
- **Histórico de navegação** (14/12/2026, aval do TI): o notebook lê o histórico do Edge, Chrome e Firefox da conta do Windows e manda ao site a cada 1 minuto; o site liga cada visita (endereço, título, hora) ao aluno da sessão aberta naquele notebook naquele horário. Adm e professor veem no painel *Navegação*; o operador não. A tela de login avisa sempre. No notebook fica só o marcador `navegacao.json` (até onde já foi enviado), sem sites.
- **Adm:** gerencia turmas, alunos, máquinas, professores e operadores. Quem saiu da escola é **desativado** (não entra mais), nunca apagado: o histórico fica. O adm exclui PIN (o que já libera o aluno), libera a turma (desde 09/12/2026), **refaz o PIN da turma inteira** e manda ao login (desde 14/12/2026). Só o adm vê a **senha mestra** de cada notebook (painel *Máquinas*, número ↔ senha); o uso aparece como "MANUTENÇÃO — senha mestra usada". O que é só do adm fica no painel; o que o aluno usa fica no programa.

## Ordem sugerida

1. Re-arquitetar o backend para hospedagem (remover o que é LAN; manter API, painel, lógica, cadeia).
2. Ajustar o cliente: login por turma + e-mail + PIN, online puro, número da máquina manual, re-lock em 5 min (PIN do mesmo aluno; eram 2 até 14/12/2026), trava que relança sem gerar preto.
3. Empacotar o `.exe` (PyInstaller via GitHub Actions) e disponibilizá-lo para download no site.
4. Hospedar e testar ponta a ponta.
5. Depois: coletor de eventos (se o ambiente permitir) e a tela de empréstimo da operadora.
