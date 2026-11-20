# Especificação — Sistema de Registro de Acesso aos Notebooks

Versão validada pelo TI do Núcleo Regional · escrita em 04/11/2026 · autorizada em 18/11/2026 · ajustada em 18/11/2026 (o aluno digita sala e nome, em vez de escolher numa lista; PIN errado 5 vezes pede espera de 30 segundos, sem bloqueio; login provisório sem rede; tela apagada pede o PIN de novo) · ajustada em 20/11/2026 (login só online: **não há login provisório**, toda sessão é verificada na entrada; só as turmas de Desenvolvimento de Sistemas usam os notebooks, e quem está fora da lista recebe "acesso não autorizado"; contorno da trava vira alerta vermelho (antes "USO INDEVIDO", hoje **BURLA DO LOGIN**); apagar PIN com confirmação, um aluno por vez)

## Resumo do acordado

O sistema registra quem usou cada notebook, quando entrou e quando saiu. Não registra sites nem conteúdo acessado.

- **Login:** o aluno digita sala, nome e um PIN de 4 dígitos, sempre conferidos no servidor contra a lista de alunos cadastrados. Nenhuma lista de nomes aparece na tela. Sem servidor, o notebook não libera.
- **Quem usa:** só as turmas de Desenvolvimento de Sistemas (DS). A lista cadastrada é a dessas turmas. Regra geral: cadastrado = pode; não cadastrado = recusado. Incluir outra turma depois é só cadastrá-la.
- **Primeiro uso:** o PIN é criado na primeira vez, com o professor presente. Se alguém gravar o PIN de outro, o professor apaga e o aluno refaz ao lado dele.
- **Três papéis:** estudante; professor, com login próprio e senha que ele mesmo troca; adm do software, com senha mais forte, que desbloqueia a máquina e gerencia tudo.
- **Onde ficam os dados:** cada notebook grava primeiro no próprio disco e envia ao servidor, um PC fixo da escola. Se o servidor cair, nada se perde: a sessão já verificada continua e os registros sobem quando ele volta. Só a **entrada** exige o servidor.
- **Contra adulteração:** cada registro carrega a assinatura (hash) do anterior; mexer em um quebra a cadeia, e o servidor percebe.
- **Tranca da tela:** a tela de login ocupa a tela inteira, fica sempre por cima e não tem botão de fechar: o notebook não é usável sem um PIN verificado. Mas a tela sozinha é **cortina, não porta**: a trava só é completa com a configuração do TI (usuário padrão restrito e, onde for possível, quiosque), com as ferramentas oficiais do Windows. O que a cortina não impede, ela denuncia: usar a máquina por cima da tela de verificação vira **BURLA DO LOGIN**.
- **Painel:** sessões por aluno, sala, máquina e horário; logs do Windows (logon, logoff, desligamento) em área separada, consultável.
- **Antes de programar:** validação do TI, autorização da direção e aviso aos alunos.

## Problema e objetivo

Hoje os notebooks são usados por alunos de várias salas sem identificação. Quando um equipamento aparece danificado, não há como saber quem o usou.

Objetivo: saber, para cada notebook e cada horário, qual aluno o usava, sem criar uma conta do Windows por aluno.

O registro diz quem usou e quando. Para atribuir um dano, ele precisa vir junto da conferência do professor na entrega e na devolução do equipamento.

## Escopo

| Dentro | Fora |
| --- | --- |
| Tela de login com nome, sala e PIN | Registro de sites ou histórico de navegação |
| Cadastro do PIN no primeiro uso | Bloqueio de teclas ou atalhos pelo software |
| Registro de entrada e saída por máquina | Uma conta do Windows por aluno |
| Logins de professor e adm | Câmera, captura de tela ou conteúdo de arquivos |
| Servidor central com fila local nos notebooks | Acesso pela internet fora da rede da escola |
| Painel de sessões e área de logs do Windows | |
| Instalador .exe gerado automaticamente | |

## Papéis e permissões

| Papel | Credencial | Pode | Não pode |
| --- | --- | --- | --- |
| Estudante | Nome + sala + PIN de 4 dígitos | Entrar e encerrar a própria sessão | Ver registros; alterar o PIN depois de criado |
| Professor | Usuário próprio + senha (mín. 8 caracteres) | Liberar o cadastro inicial da turma; apagar o PIN de um aluno; ver o painel; trocar a própria senha | Desbloquear a máquina sem login; criar professores |
| Adm do software | Senha longa (mín. 12 caracteres) | Desbloquear a máquina; criar e revogar professores; carregar a lista de alunos; ver os logs do Windows | — |

O adm do software não é o administrador do Windows, que continua sendo do Estado. Cada professor tem login próprio: se uma senha vazar, o adm revoga só aquela, e o registro mostra qual professor fez o quê.

## Fluxos

**Cadastro do PIN (uma vez por aluno)**

1. O professor entra com o login dele e libera o cadastro da turma.
2. O aluno digita a sala e o nome e um PIN de 4 dígitos duas vezes. O servidor confere sala e nome com o banco e não devolve lista nenhuma.
3. O servidor grava só o hash do PIN. Se o nome já tiver PIN, o cadastro é recusado. Sala e nome fora da lista recebem "acesso não autorizado", como no login.
4. Troca indevida: o professor (ou o adm) apaga o PIN daquele aluno, e ele refaz o cadastro ao lado do professor. Apagar é **um aluno por vez**, nunca uma turma inteira, sem pedir senha (quem apaga já entrou no painel) e depois de uma confirmação simples que nomeia o aluno ("Apagar o PIN de Fulano, 2º DS?").

**Login do aluno**

1. Ao ligar ou desbloquear o notebook, a tela de login ocupa a tela inteira.
2. O aluno digita sala, nome e PIN. Antes de comparar, o servidor ignora acentos, maiúsculas e espaços extras; na sala, ignora também º, ª, hífen e espaço ("2º B", "2b" e "2-B" são a mesma sala).
3. Sala + nome fora da lista: **"acesso não autorizado"**. Não é sessão suspeita: é uma recusa limpa, registrada com a sala e o nome digitados, a máquina e a hora, e mostrada no painel em lista própria. PIN errado de um aluno da lista: "dados não conferem". A partir do 5º erro seguido no mesmo nome, cada nova tentativa só é aceita 30 segundos depois do último erro, e a tela mostra quantos segundos faltam. O acerto zera a contagem, e o professor também pode zerá-la. Cada tentativa errada fica registrada, com o notebook de onde veio.
4. Tudo certo: a sessão abre e o registro de entrada é gravado.
5. Sem rede, ou se o servidor não responder em 3 segundos: o notebook **não libera**. A tela mostra "Sem conexão com o servidor — chame o responsável" e continua travada. Não há login provisório: toda sessão é verificada na entrada. Nenhum PIN nem hash de PIN fica guardado no notebook.
6. O primeiro acesso (cadastro do PIN) também só funciona com o servidor.

**Durante a sessão e na saída**

1. A cada 60 segundos, o notebook envia um sinal de vida ao servidor. Numa queda curta de rede, a sessão já verificada continua: o que não sobe fica na fila e é enviado, em ordem, quando a rede volta (o servidor espera 3 minutos sem sinal antes de encerrar, e dá 3 minutos de carência ao ligar).
2. Ao sair ou desligar normalmente, grava a saída como encerramento normal.
3. Desligado à força ou sem bateria: a saída é o último sinal recebido, marcada como encerramento sem aviso.
4. **Tela apagada:** depois de 5 minutos sem uso (configurável) ou quando o Windows bloqueia a tela, o notebook pede de novo o PIN do mesmo aluno, conferido no servidor. Sem rede, continua bloqueado ("Sem conexão com o servidor — chame o responsável"). Nessa tela, o botão "Outro aluno" encerra a sessão atual como normal e abre um login novo: o notebook pode ser revezado entre alunos.
5. **Retomada:** se o servidor encerrou a sessão por falta de sinal enquanto o notebook seguia em uso (rede ou servidor fora do ar), o notebook a retoma sozinho com o token da sessão, sem pedir PIN, numa sessão nova marcada como "retomada". Se a tela tiver apagado, a retomada espera o PIN. Uma sessão encerrada porque o mesmo aluno entrou em outra máquina não é retomada.
6. **Horário do que ficou na fila:** o notebook manda a hora do evento e a hora do envio; o servidor desloca o evento pela diferença entre os relógios e guarda também as horas brutas. Diferença acima de 5 minutos marca a sessão para o adm revisar. A compensação não cobre quem mexe no relógio durante a sessão; para isso servem as horas brutas.

**Sinais de adulteração**

Registrados com máquina, horário e aluno da sessão, enviados pela fila, e mostrados ao adm no painel:

- arquivos do cliente alterados: o notebook apresenta a cada conexão o hash dos seus arquivos, e o servidor compara com a versão oficial registrada pelo adm. Máquina ativa com hash diferente, **ou sem hash reconhecido**, fica suspeita;
- fila do notebook alterada, apagada ou trocada (o servidor também percebe buracos na numeração dos itens);
- cliente encerrado sem aviso (pode ser bateria, falta de energia ou encerramento à força: sozinho, não distingue; é ocorrência comum);
- tela de verificação empurrada para trás com a máquina em uso;
- tela de verificação minimizada ou escondida com a máquina em uso.

Os dois últimos são **BURLA DO LOGIN**: a máquina usada por cima da tela de verificação, detectada pelo cliente vivo. Não disparam com bateria acabando, falta de energia, desligamento normal nem com a tela do Windows bloqueada. Severidade alta: faixa vermelha no topo de todas as páginas do painel e quadro próprio, separado das ocorrências comuns. A faixa e cada caso trazem a instrução: "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook.". Cada caso tem um check **"verificado"** (um clique, sem texto): quem verificou e quando vão para a auditoria, e o caso sai da faixa, que conta só os não verificados. No próximo contato com o servidor, a própria máquina mostra o aviso de BURLA DO LOGIN na tela de login.

O caminho Ctrl+Alt+Del → encerrar o cliente → usar a área de trabalho só é flagrado com segurança no módulo 4, cruzando o logon do Windows ativo sem sessão do Bastião; esse caso também vira BURLA DO LOGIN.

**Desbloqueio pelo adm**

1. Na tela de login, um atalho discreto abre o campo do adm.
2. A senha do adm libera a máquina sem sessão de aluno, para manutenção. Isso também fica registrado.
3. Com rede, a senha é conferida no servidor. Sem rede, é conferida contra o hash da senha do adm guardado no notebook (atualizado a cada conexão), e o desbloqueio vai para a auditoria pela fila.

**Troca de senha do professor**

1. O professor troca a própria senha no painel, informando a atual.
2. Se esquecer a senha, ou se ela vazar, o adm a redefine ou a revoga.

## Dados coletados e retenção

Coleta-se o mínimo necessário para saber quem usou cada máquina, e quando.

| Dado | Exemplo | Para quê |
| --- | --- | --- |
| Nome e sala do aluno | Ana Souza, 2º B | Identificar quem usou |
| Máquina | NB-ESC-07 | Saber qual notebook |
| Entrada e saída | 08:02 – 09:41 (hora do servidor) | Saber quando |
| Tipo de encerramento | normal / sem aviso | Apontar desligamentos forçados |
| Hash do PIN | (irreversível) | Conferir o PIN sem guardá-lo |
| Ações de professor e adm | Prof. X apagou o PIN de Ana, 10:15 | Auditar quem administra |
| Eventos do Windows | logon, logoff, liga/desliga, queda de energia | Cruzar com as sessões |

Os eventos do Windows usados são: logon (4624), logoff (4634), desligamento normal (6006) e desligamento inesperado (41 e 6008). Ler esses registros exige permissão de administrador, por isso a parte que os coleta é instalada pelo TI.

Por quanto tempo os dados ficam guardados é decisão da direção e do TI (sugestão: até o fim do ano letivo). Como são dados de alunos, em boa parte menores, a LGPD se aplica: finalidade declarada, aviso aos alunos e acesso restrito a professores e adm.

## Arquitetura

```
NOTEBOOK DO ALUNO (Windows)               PC SERVIDOR DA ESCOLA
┌───────────────────────────┐             ┌───────────────────────────┐
│ Tela de login             │             │ Banco SQLite              │
│ (nome, sala, PIN)         │             │ (sessões, hashes, auditoria)
│          ↓                │  sessões,   │          ↑                │
│ Fila local cifrada  ──────┼─ sinais e ──┼→ API de registro          │
│          ↑                │  eventos    │  (token, PIN, cadeia)     │
│ Coletor de eventos        │  a cada 60 s│                           │
│ (logon, logoff, liga/desl.)│ rede interna│ Painel web ← lê o banco   │
└───────────────────────────┘             └───────────────────────────┘
            ↑ instalado pelo TI                       ↑
      GitHub Actions gera o .exe            Professor e adm (navegador)
```

A tela de login e o coletor gravam na fila local; a fila envia ao servidor quando a rede responde, e o painel lê do banco.

- **Cliente (notebook):** Python 3 com Tkinter. Abre em tela cheia ao iniciar a sessão e envia um sinal a cada 60 segundos.
- **Servidor:** Python 3 com Flask e banco SQLite, acessível só pela rede interna. O mesmo programa serve a API e o painel.
- **Comunicação:** HTTP na rede interna, com token por máquina; HTTPS com certificado interno, se o TI preferir.
- **Instalador:** o PyInstaller gera o .exe, e o GitHub Actions o compila num ambiente Windows e o deixa para download no repositório.
- **Lista de alunos:** o adm carrega um CSV (nome, sala) pelo painel.

## Segurança

A proteção principal é tornar visível qualquer adulteração, mais do que esconder os dados.

- **PIN e senhas:** guardados só como hash com sal (PBKDF2), nunca em texto puro.
- **Cadeia de registros:** cada registro inclui o hash do anterior. Se alguém alterar ou apagar uma linha, a cadeia quebra e o servidor acusa.
- **Hora de referência:** vale a do servidor; a hora do notebook, que o aluno pode mudar, fica só como apoio (eventos que chegam pela fila são corrigidos pela diferença entre os relógios).
- **Fila local cifrada:** o que ainda não subiu fica num arquivo cifrado (Fernet). Isso afasta a curiosidade, mas não detém quem tem acesso de administrador; contra esse, a defesa é a cadeia somada ao envio rápido ao servidor.
- **Identidade das máquinas:** cada notebook tem um token próprio; o servidor recusa envios sem token válido.
- **Tentativas:** a partir do 5º PIN errado seguido no mesmo nome, cada nova tentativa só é aceita 30 segundos depois do último erro (não há bloqueio). O acerto ou o professor zeram a contagem. Cada tentativa errada vai para a auditoria com o notebook de onde veio.

**Limites conhecidos**

1. O software, sozinho, não impede o aluno de sair da tela de login; isso depende da configuração do TI (seção seguinte).
2. Um aluno que conta o PIN a outro torna os dois indistinguíveis.
3. O registro mostra quem usou e quando, mas não quando o dano ocorreu; para isso é preciso a conferência na entrega e na devolução.

## O que cabe ao TI configurar

Estas tarefas exigem a conta de administrador do Windows, que é do Estado. O software não as faz por conta própria.

- [ ] Manter as contas usadas pelos alunos como **usuário padrão**, sem direitos de administrador.
- [ ] Configurar o **ambiente restrito** (quiosque e políticas) para que a tela de login não possa ser contornada. O recurso oficial para trocar a interface do Windows por um aplicativo, o [Shell Launcher](https://learn.microsoft.com/windows/configuration/shell-launcher), só existe nas edições Enterprise, Education e IoT Enterprise. Se as máquinas forem Pro, o TI define a alternativa.
- [ ] Instalar o cliente para iniciar com o sistema, e a parte que coleta os logs com permissão para ler os eventos do Windows.
- [ ] Ativar a **auditoria de logon e logoff** nos notebooks.
- [ ] Definir o PC servidor, dar a ele um **IP fixo** e liberar a porta do sistema na rede interna (sugestão: TCP 8080).
- [ ] Programar a **cópia de segurança** do banco do servidor (sugestão: diária).

## Requisitos de infraestrutura

| Item | Requisito |
| --- | --- |
| PC servidor | Ligado durante as aulas; Windows ou Linux; Python 3.11 ou superior; 1 GB livre em disco |
| Rede | Servidor e notebooks na mesma rede interna; IP fixo no servidor; porta liberada |
| Notebooks | Windows (edição a confirmar); contas de aluno como usuário padrão |
| Lista de alunos | Planilha ou CSV com as colunas nome e sala |
| Lista de professores | Nome e usuário de cada um |
| Código e instalador | Repositório no GitHub; o .exe é gerado pelo GitHub Actions num ambiente Windows |
| Teste | Um notebook liberado para o piloto |

## Plano de implantação e critérios de aceite

1. O TI valida esta especificação e responde às perguntas.
2. Fazem-se os ajustes que o TI pedir.
3. Desenvolvimento do cliente, do servidor e do instalador.
4. Teste em um notebook.
5. Piloto com uma sala, por 1 a 2 dias.
6. Implantação nos demais notebooks.

**Critérios de aceite** (o piloto só passa se todos forem cumpridos)

- [ ] Aluno da lista entra com nome, sala e PIN; nome fora da lista é recusado.
- [ ] O PIN só é criado com o cadastro liberado pelo professor, e não pode ser recriado sem que ele o apague.
- [ ] A sessão aparece no painel em até 1 minuto.
- [ ] Desligar o notebook à força registra a saída pelo último sinal, marcada como sem aviso.
- [ ] Com o servidor desligado, os registros ficam na fila e chegam quando ele volta.
- [ ] Um registro alterado à mão é acusado pela verificação da cadeia.
- [ ] O professor troca a própria senha, e o adm revoga a de qualquer professor.
- [ ] A senha do adm desbloqueia a máquina, e o desbloqueio fica registrado.
