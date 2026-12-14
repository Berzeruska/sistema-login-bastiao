# Especificação — Sistema Login Bastião (v2, online)

**Histórico:** v1 (rede local) escrita em 04/11/2026 e autorizada pelo TI do Núcleo em 18/11/2026. Hospedagem online autorizada pelo TI em 23/11/2026. Esta v2 substitui a v1 por inteiro e **ainda precisa ser apresentada ao TI e à direção** junto com a autorização por escrito (ver [Dados e retenção](#dados-e-retenção)).

A visão geral está em `ARQUITETURA_ONLINE.md`; como pôr no ar, em `INSTALACAO.md`. Se esta especificação e a arquitetura divergirem, vale a arquitetura, e a divergência deve ser corrigida aqui.

## Resumo

O sistema registra **quem usou cada notebook, quando entrou e quando saiu**, e **os sites abertos no navegador**, ligados ao login de quem estava no notebook naquele horário (desde 14/12/2026, autorizado pelo TI; ver [Histórico de navegação](#histórico-de-navegação)). Não registra conteúdo de arquivos, telas nem teclas.

- **Login:** o aluno escolhe a turma numa lista, digita o e-mail escolar e um PIN de 4 dígitos, conferidos no site. Sem internet, o notebook não libera: **não há login provisório**.
- **Quem usa:** só as turmas cadastradas (hoje, as de Desenvolvimento de Sistemas). Cadastrado = pode; não cadastrado = recusado.
- **Onde ficam os dados:** só no site. No notebook ficam o endereço do site, o número e o token da máquina, a **impressão da senha mestra** daquela máquina (nunca a senha) e, sem internet, alguns **eventos da máquina** esperando para subir (sem nenhum dado de aluno; ver [Eventos guardados no notebook](#eventos-guardados-no-notebook)).
- **Instalar num notebook:** baixar o programa no painel, abrir o `.exe` e digitar **só o número** escrito atrás do notebook, uma vez. O endereço do site vem no programa, e o token o site entrega na hora: número novo cria a máquina `NB-<número>`; número que já existe passa para este notebook, e o anterior volta a pedir o número. Fica na auditoria. (Decidido em 09/12/2026.)
- **Trava:** a tela cobre o notebook e volta sozinha se for fechada. É um **impedimento forte e um registro, não uma tranca absoluta** (ver [Limites conhecidos](#limites-conhecidos-sem-administrador)).
- **Contra adulteração:** os registros formam uma cadeia de hash; mexer em um quebra a cadeia, e o site percebe.

## Problema e objetivo

Os notebooks são usados por alunos de várias turmas. Quando um aparece danificado, é preciso saber quem o usou, **sem criar uma conta do Windows por aluno**.

O registro diz quem usou e quando. Para atribuir um dano, ele precisa vir junto da conferência do equipamento na entrega e na devolução.

## Escopo

| Dentro | Fora |
| --- | --- |
| Login com turma, e-mail e PIN | Conteúdo de páginas, senhas e formulários digitados |
| PIN criado no primeiro uso | Bloqueio de teclas ou atalhos |
| Entrada e saída por notebook | Uma conta do Windows por aluno |
| Painel web para operador, professor e adm | Câmera, captura de tela, conteúdo de arquivos |
| Trava de tela, sem administrador | Trava absoluta (exigiria administrador) |
| Histórico de navegação ligado ao login (aluno × turma × notebook × horário) | Bloqueio de sites |
| Notebooks Windows | Chromebooks, tablets e PCs Linux (só no empréstimo, módulo 5) |

## Papéis

| Papel | Credencial | Pode | Não pode |
| --- | --- | --- | --- |
| Aluno | Turma + e-mail + PIN de 4 dígitos | Entrar, voltar da tela bloqueada, sair ("Sair") | Ver registros; trocar o PIN sozinho |
| Operador (leigo, sala dos PCs) | Usuário + senha (mín. 10) | Ver registros e alertas; marcar "Verificado"; excluir PIN; liberar o cadastro inicial da turma | Zerar contagem de erros; mandar ao login; cadastros; máquinas |
| Professor | Usuário + senha (mín. 10) | O mesmo que o operador; zerar contagem de erros; **mandar ao login** | Refazer PIN da turma; cadastros; máquinas |
| Adm | Usuário fixo `adm` + senha (mín. 12) | Turmas, alunos, máquinas, professores e operadores; importar lista; liberar o cadastro da turma; excluir PIN; **refazer PIN da turma**; zerar contagem; **mandar ao login**; ver a **senha mestra** de cada notebook; desligar o bloqueio; publicar o programa; ver tudo | — |

- O adm também **libera a turma** para o cadastro inicial (desde 09/12/2026; antes, só professor e operador). A conta adm é compartilhada: a auditoria registra "adm", não a pessoa. Excluir o PIN de um aluno ela pode, e a exclusão já deixa aquele aluno criar outro.
- **Desligar o bloqueio (adm, painel *Máquinas*):** em todos os notebooks ou em um só. Desligado, o programa se fecha sozinho em até 1 minuto, e ao abrir de novo também se fecha, até o adm religar; dá para testar, configurar e apagar a pasta sem precisar da senha em cada notebook. Precisa de internet: sem ela, o notebook continua travado. Religado, volta a travar na próxima abertura (logon). Vai para a auditoria. (Decidido em 09/12/2026.)
- **Mandar ao login (adm e professor, painel *Turmas e PINs*):** um botão manda **todos** os notebooks ao login; outro, **um** notebook escolhido. A sessão aberta é encerrada (motivo "mandado ao login pelo painel") e o notebook pede turma, e-mail e PIN; o aluno pode entrar de novo logo depois. O notebook vê a ordem na consulta de cada minuto: **atraso máximo de cerca de 70 segundos** (60 da consulta + até 8 de resposta), com internet; sem internet, quando ela voltar. Ordem dada antes de o programa abrir não vale. Vai para a auditoria. (Decidido em 14/12/2026.)
- **Senha mestra (adm, painel *Máquinas*):** cada notebook tem a sua, de 10 letras e números (ex.: `ABCDE-FGHJK`). O painel do adm mostra a lista **número ↔ senha**. Digitada **no campo do PIN** (do login ou da tela bloqueada), ela **fecha o Bastião só agora, mesmo sem internet**; no próximo logon do Windows ele volta (o mesmo efeito do Gerenciador de Tarefas, mas autorizado e registrado). No site, ela não fica guardada: sai da chave secreta do `servidor.json`, da máquina e de um número de troca, e por isso pode ser mostrada. No notebook fica **só a impressão** dela (PBKDF2, lenta de propósito), no `cliente.json`: dá para conferir sem rede, mas não para ler a senha. **Depois de usada, o site troca a senha daquela máquina** quando o aviso de uso chegar. O uso aparece no painel como **"MANUTENÇÃO — senha mestra usada"** (cinza/azul, nunca vermelho). 5 erros seguidos: 30 segundos de espera. Substitui a senha do dia e o desbloqueio do adm pelo Ctrl+Shift+F12, que saíram em 14/12/2026: **no próprio notebook só há duas saídas**, a senha mestra (autorizada) e a força bruta (Gerenciador de Tarefas), que vira ocorrência no próximo logon.
- **Onde vive cada coisa:** o que é só do adm fica no painel; o que o aluno usa fica no programa do notebook.
- O adm do software não é o administrador do Windows.
- Professor e operador trocam a senha inicial no primeiro acesso; o adm não conhece a definitiva.

## Cadastro

- **Turma:** nome único. "2º DS", "2ds" e "2-DS" são a mesma.
- **Aluno:** nome, e-mail e turma. O **e-mail é o identificador único** (minúsculas, sem acento). Domínio aceito: `@escola.pr.gov.br`, exato; configurável, e pode haver mais de um.
- **Importação (CSV `nome,email,turma`):** mostra uma prévia. Só acrescenta quem é novo; cria a turma que falta, avisando; não muda quem já existe (avisa se a turma é outra ou se o aluno está desativado). Um erro em qualquer linha recusa o arquivo todo. O arquivo enviado e não confirmado é apagado em 1 hora.
- **Desativar:** quem saiu da escola é desativado, nunca apagado. Não entra, não cria PIN, não volta da tela bloqueada nem retoma sessão. O histórico fica; reativar devolve o mesmo PIN.

## PIN

1. **Criado uma vez**, em "Primeiro acesso", no notebook, digitado duas vezes. O site guarda só o hash.
2. **Cadastro inicial:** professor, operador ou adm libera a **turma** por 30 minutos.
3. **Refazer o PIN de um aluno:** professor, operador ou adm clica em **"Excluir PIN"**, com uma confirmação que nomeia o aluno. **A exclusão já libera:** no próximo acesso, o aluno cai direto em "Crie seu PIN", **com a turma e o e-mail já preenchidos**, sem outro passo. Vale só para **aquele aluno** (a turma continua fechada) e uma vez: criado o PIN novo, só outra exclusão abre de novo.
4. **Refazer o PIN da turma (só o adm):** o botão **"Refazer PIN da turma"**, com confirmação que nomeia a turma e a contagem ("Refazer o PIN dos 32 alunos do 2º DS?"), exclui o PIN de **todos** os alunos ativos daquela turma, e todos caem em "Crie seu PIN". Na auditoria, um "Excluir PIN" por aluno e uma linha da turma. Os dois níveis convivem: o individual continua valendo a qualquer hora, e nenhum mexe em outra turma. (Decidido em 14/12/2026.)
5. **Erros:** a partir do 5º PIN errado seguido, cada nova tentativa só é aceita **30 segundos** depois da anterior, em qualquer notebook. Não há bloqueio permanente.
6. **Marca amarela** ("precisa de reset de PIN"): aparece com 5 erros seguidos. É aviso, não incidente. Some com o PIN certo, o PIN excluído ou a contagem zerada; não some com o tempo.

## Sessão

1. **Entrada:** sempre conferida no site. Não cadastrado (e-mail desconhecido, turma não cadastrada, ou um que não é do outro): "acesso não autorizado", recusa limpa, registrada com o que foi digitado, a máquina e a hora.
2. **Durante:** um sinal a cada 60 segundos. Numa queda curta de rede, a sessão continua; os sinais esperam **na memória** e sobem depois.
3. **Re-lock:** 5 minutos sem teclado nem mouse, tela do Windows bloqueada, troca para outro usuário do Windows ou volta da suspensão → a tela volta e pede **só o PIN do mesmo aluno**, conferido no site. A sessão é a mesma. **"Outro aluno"** encerra a sessão e pede o login completo. (Eram 2 minutos até 14/12/2026.)
4. **Sessão de 50 minutos:** 50 minutos depois do login, a sessão é encerrada (motivo "50 minutos de sessão") e a tela pede o **login completo**; entra qualquer aluno, inclusive o mesmo, sem reiniciar. Há um aviso 1 minuto antes, no canto da tela. Se a tela já estava bloqueada, a saída é a do bloqueio, como na inatividade. (Decidido em 14/12/2026.)
5. **Botão "Sair":** durante a sessão, um botão pequeno fica no canto de baixo da tela, por cima de tudo, com o nome do aluno. Encerra a sessão e volta ao login. (Decidido em 14/12/2026.)
6. **30 minutos na tela bloqueada:** a sessão é encerrada, com a **saída no momento do bloqueio** ("encerrada por inatividade"). Não é burla. Quem voltar faz login novo.
7. **Saída normal:** "Sair", "Outro aluno", 50 minutos, ordem do painel ou desligamento do Windows (um desligamento cancelado não encerra nada).
8. **Sem aviso:** 3 minutos sem sinal → o site encerra, com a saída no último sinal. Nos 3 primeiros minutos depois de ligar, o site não encerra ninguém por isso.
9. **Mesmo aluno em outro notebook**, ou outro aluno no mesmo: a sessão anterior é encerrada. O primeiro caso indica PIN compartilhado e tem consulta própria.
10. **Retomada:** sessão encerrada por falta de sinal, com o notebook ainda em uso, é retomada sozinha, marcada como "retomada". Não vale se houve outro login do aluno, ou na máquina, depois dela.
11. **Cliente fechado à força:** reabre travado no próximo logon; ninguém herda a sessão. Vira ocorrência (ver [Fechado à força](#fechado-à-força-x-desligamento-inesperado)).
12. **Histórico:** cada sessão guarda o e-mail, a turma e o número da máquina daquele momento.

## Trava e BURLA DO LOGIN

**A trava.** Tela cheia, sempre por cima, sem botão de fechar. Dois processos do mesmo programa (a tela e a vigia) se reabrem. Relançar é normal e **nunca** gera ocorrência. Só param com a **senha mestra** daquela máquina (no campo do PIN, mesmo sem internet), com o **bloqueio desligado no painel** ou com o Windows desligando. Começa sozinha no logon do Windows, sem administrador: o programa grava o início automático **do usuário do Windows que o abriu** (`HKCU\...\Run`); com duas contas (ex.: aluno e professor), abra o programa uma vez em cada, ou o TI grava uma vez para a máquina inteira (`HKLM`), como administrador (`INSTALACAO.md`). **Áreas de trabalho virtuais** (Win+Ctrl+D): "sempre por cima" só vale na área em que a tela está, então ela vai para a área à vista assim que aparece nela uma janela qualquer (numa área nova e vazia, só se vê o fundo e a barra de tarefas até o aluno abrir algo).

**BURLA DO LOGIN ("preto").** Só quando a máquina é usada de verdade, sem sessão válida. É preciso, ao mesmo tempo e de forma contínua por **5 segundos**:

- outra janela **à vista, por cima** da tela de verificação; e
- teclado ou mouse em uso.

Há **10 segundos de tolerância** cada vez que a tela abre ou volta. Os dois tempos são configuráveis no site. Não é burla: a tela que volta sozinha, uma janela que aparece e some, um programa com o foco escondido atrás da tela, a máquina parada, a tela do Windows bloqueada, bateria, falta de energia, desligamento. **Na dúvida, não marca.**

No painel: faixa vermelha em todas as páginas, caso em preto, com a instrução "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook." e o check **"Verificado"** (um clique; grava quem e quando). O notebook também mostra o aviso até o próximo login.

### Fechado à força x desligamento inesperado

Ao começar, o programa marca que está rodando; a marca só sai numa saída autorizada (senha mestra, bloqueio desligado) ou com o Windows desligando, reiniciando ou saindo da conta. Se no próximo logon a marca ainda estiver lá, o Bastião anterior não terminou direito (desde 14/12/2026):

- **O Windows não reiniciou** desde então: os processos foram mortos com o computador ligado → **"Bastião fechado à força"**, que é **BURLA DO LOGIN** (preto). Falta de luz e bateria sempre reiniciam o Windows, então não caem aqui.
- **O Windows reiniciou** e registrou um desligamento inesperado (eventos **41** ou **6008** do log *System*, que um usuário comum consegue ler) → **"Desligamento inesperado"**, ocorrência comum.
- **O Windows reiniciou sem registrar queda:** foi desligado direito, com o Bastião já morto → **BURLA** (fechado à força).
- **Se o Windows não deixar ler os eventos, nunca acusa:** registra "desligamento inesperado". Nada de alarme falso.

A vigia reaberta pela tela (quando só ela caiu) não confere nada: relançar nunca é ocorrência.

### Eventos guardados no notebook

Sem internet, três eventos **da máquina** esperam no disco do notebook, na pasta do usuário do Windows (`%LOCALAPPDATA%\Bastiao`): "fechado à força", "desligamento inesperado" e "senha mestra usada". Cada um tem **só o tipo, a hora e a troca da senha mestra**; nenhum nome, e-mail, turma ou PIN. Saem do disco quando o site confirma que recebeu; teto de **7 dias e 200 itens** (passou disso, o mais antigo sai). Login, sinais e PIN continuam só na memória. (Decidido em 14/12/2026; antes, nada além do `cliente.json` ficava no disco.)

### Histórico de navegação

Decidido em 14/12/2026, com o aval do TI.

- **O que:** cada site aberto no **Edge, Chrome ou Firefox** da conta do Windows em uso: **endereço completo, título da página e horário**. Só endereços `http`/`https` (nada de arquivos locais).
- **Ligado a quem:** o site liga cada visita à **sessão do Bastião aberta naquele notebook naquele horário**: aluno, e-mail, turma, número da máquina e hora. Visita sem sessão aberta aparece como **"sem login no Bastião"** (em vermelho): o navegador foi usado sem ninguém identificado.
- **Aviso:** a tela de login mostra sempre, antes de o aluno entrar: "Aviso: o uso deste notebook fica registrado com o seu login — turma, e-mail, horários e os sites abertos no navegador."
- **Como:** o programa copia o arquivo de histórico do navegador (sem administrador: fica na pasta da própria conta) e lê a cópia; manda ao site **a cada 1 minuto**, com internet. Sem internet, manda quando ela voltar. No notebook fica só o `navegacao.json` em `%LOCALAPPDATA%\Bastiao`, com até onde cada histórico já foi enviado (um número por navegador): nenhum site, nenhum dado de aluno. Começa a contar da primeira abertura do programa (o histórico de antes não sobe). O programa zera, só para a conta do Windows em que roda, o atraso de ~10 s que o Windows impõe aos programas do início automático, para a trava subir logo no logon.
- **Quem vê:** adm e professor, no painel *Navegação* (filtro por data, turma, máquina, aluno e site; em *Sessões*, o link "sites" de cada sessão). O operador não vê.
- **Em cadeia de hash**, como sessões e ocorrências. Reenvio não duplica.
- **Limites:** aba anônima não deixa histórico; quem apagar o histórico do navegador antes do envio (até 1 minuto, ou enquanto estiver sem internet) apaga também o que o Bastião iria mandar; outros navegadores (Opera, Brave...) não são lidos. A hora vem do relógio do notebook, compensada pela diferença para o site.

## Limites conhecidos (sem administrador)

O Bastião roda sem administrador do Windows. É um **impedimento forte e um registro, não uma tranca absoluta**. Estes limites são aceitos e devem ser conhecidos por quem usa os registros:

1. **Matar os dois processos juntos** (no Gerenciador de Tarefas, "Finalizar árvore de processos") **passa sem registro até o próximo logon** do Windows: só então aparece o caso "fechado à força" (ver acima), e o uso entre uma coisa e outra não aparece. Se havia sessão aberta, o site a encerra como "sem aviso". **A defesa nesse caso é a entrega física pela operadora**: os notebooks só saem para as turmas autorizadas, e quem recebeu está anotado.
2. **Fechar a tela de propósito, sem parar,** a cada poucos segundos: a tela volta, e relançar nunca gera preto. Uso em intervalos menores que a tolerância não é marcado.
3. **Impedir a abertura no logon:** a inicialização automática pode ser desativada pelo próprio usuário do Windows. Ela vale por usuário do Windows: uma conta que **nunca abriu o programa** (ex.: um usuário criado depois) não é travada, a não ser que o TI grave o início para a máquina inteira (`HKLM`).
4. **Contas do Windows com senha conhecida e conta de administrador:** se os alunos sabem a senha das contas (aluno e professor) e a "professor" é **administradora**, o programa não impede desinstalar, apagar a pasta nem encerrar os processos. É cortina + registro.
5. **Apagar ou alterar a pasta do programa:** com a trava aberta, a vigia não deixa. Com os dois processos mortos, e se o aluno puder escrever na pasta, ele pode apagá-la, e o programa não abre mais, sem registro. Alterada, a máquina aparece como suspeita na próxima conexão. Em `C:\Program Files` (o TI instala uma vez) o aluno não altera nada.
6. **Só a tela principal é coberta.** Com segundo monitor ou projetor, a outra tela fica de fora, por ora. Usar uma janela nela por 5 segundos contínuos pode gerar caso preto; olhar, não.
7. **Mexer nos arquivos do notebook:** apagá-lo leva à tela de configuração, que também trava. Trocar o endereço por um site próprio, com certificado válido, enganaria aquele notebook, e nada chegaria ao Bastião. Apagar os eventos guardados (`%LOCALAPPDATA%\Bastiao`) faz o caso "fechado à força" sumir. Quem copiar o `cliente.json` pode tentar adivinhar a senha mestra a partir da impressão, uma a uma, no próprio computador (com 10 caracteres e a conferência lenta, isso leva anos); mesmo que consiga, só fecha aquele notebook uma vez, o mesmo que o Gerenciador de Tarefas já faz.
8. **Copiar o token**, ou configurar outro computador com o número de um notebook, permite se passar por aquela máquina diante do site, mas ainda exige o e-mail e o PIN de um aluno. Configurar pelo número não pede senha (decidido em 09/12/2026, para a instalação ser só digitar o número); fica na auditoria, e o notebook que perdeu o número volta a pedi-lo.
9. **Outro sistema ou modo de segurança:** fora do alcance. Trocar para outro usuário do Windows bloqueia a sessão do aluno (pede o PIN), mas a outra conta só é travada se o programa abrir nela (item 3).
10. **A detecção é aproximada.** O flagrante certo dependeria dos eventos de logon do Windows, que exigem administrador.
11. **PIN contado a um colega:** os dois ficam indistinguíveis, a não ser que entrem em notebooks diferentes.
12. **O registro diz quem usou e quando,** não quando o dano ocorreu.

Ajuda muito, se o TI puder: contas de aluno como **usuário padrão**, Gerenciador de Tarefas bloqueado por política e, onde a edição do Windows permitir, modo **quiosque**. Nada disso é exigido.

## Segurança

- **HTTPS obrigatório**, no site e no cliente. O site recusa HTTP; o cliente confere o certificado, recusa redirecionamento e só aceita resposta do próprio Bastião.
- **PIN:** HMAC com pepper (chave fora do banco) e PBKDF2 com sal. **Senhas:** PBKDF2 com sal. Nunca em texto puro, nem em log.
- **Tentativas:** limite por máquina e por aluno. Por IP, só o login do painel e token inválido, porque a escola pode sair por um único IP. **Senha de professor, operador e adm não bloqueia a conta:** depois de 10 erros seguidos, espera crescente de 1 a 30 segundos, por IP no painel. Toda senha e todo PIN errados vão para a auditoria.
- **Token por máquina:** o site recusa quem não tem. O notebook o recebe ao se configurar pelo número (limite por IP).
- **Painel:** cookie `Secure`, `HttpOnly` e `SameSite=Strict`, por 8 horas; CSRF em todo formulário; nenhum JavaScript. Permissão conferida na tela, na rota e na regra; o papel é lido do banco a cada pedido.
- **Cadeia de hash** em sessões, ocorrências, eventos, navegação e auditoria, com âncora fora do banco.
- **Hora de referência:** a do site. A do notebook é compensada; diferença acima de 5 minutos marca a sessão para revisão.

## Dados e retenção

| Dado | Para quê |
| --- | --- |
| Nome, e-mail e turma do aluno | Identificar quem usou |
| Número da máquina, entrada e saída | Saber qual notebook, e quando |
| Como a sessão terminou | Normal (Sair, 50 minutos, painel), sem aviso ou inatividade |
| Hash do PIN | Conferir sem guardar o PIN |
| Sites abertos no navegador (endereço, título, horário) | Saber o que foi acessado, e por quem (desde 14/12/2026) |
| Ações de professor, operador e adm | Auditar quem administra |
| Tentativas recusadas (e-mail e turma digitados) | Saber quem tentou |

- São dados de alunos, em boa parte menores: a LGPD se aplica. **Nenhum dado real entra no sistema antes da autorização por escrito da escola/TI** e do aviso aos alunos.
- **Retenção mínima de 1 mês; a final é definida com a escola.** Nada apaga registro sozinho. A limpeza de fim de retenção é um processo deliberado, à parte, ainda não construído.
- Acesso só a operador, professores e adm, no painel. O histórico de navegação, só a professores e adm.
- O histórico de navegação é dado pessoal sensível de comportamento: o aviso fixo na tela de login cumpre o dever de informar; os alunos e responsáveis também devem ser avisados pela escola antes do uso real.

## Critérios de aceite do piloto

- [ ] Aluno cadastrado entra; e-mail desconhecido, turma errada ou aluno desativado não passa.
- [ ] Sem internet, o notebook não libera.
- [ ] PIN inicial só com a turma liberada; com o PIN excluído no painel, aquele aluno cria outro na hora.
- [ ] A senha mestra do notebook, no campo do PIN e **sem internet**, fecha o Bastião; no próximo logon ele volta, o uso aparece em *Máquinas* como MANUTENÇÃO e a senha muda.
- [ ] "Refazer PIN da turma" manda todos daquela turma para "Crie seu PIN"; "Excluir PIN" manda só um.
- [ ] "Mandar ao login" (todos ou um) leva o notebook ao login em até ~70 segundos.
- [ ] A sessão aparece no painel em até 1 minuto, com e-mail, turma e número da máquina.
- [ ] 5 minutos parado → pede só o PIN do mesmo aluno; "Outro aluno" pede tudo.
- [ ] 50 minutos depois do login → aviso 1 minuto antes, depois login completo (o mesmo aluno pode entrar).
- [ ] "Sair", no canto da tela, encerra a sessão.
- [ ] Suspender e voltar, ou trocar de usuário do Windows → pede o PIN.
- [ ] Matar os dois processos → no próximo logon, caso "fechado à força"; tirar da tomada sem bateria → "desligamento inesperado".
- [ ] 30 minutos bloqueado → encerrada por inatividade, com a saída no momento do bloqueio.
- [ ] Fechar a tela: ela volta, e nada aparece no painel.
- [ ] Usar outra janela por cima da tela por mais de 5 segundos: aparece o caso preto.
- [ ] Desligar à força: saída pelo último sinal, "sem aviso".
- [ ] Cancelar um desligamento: a trava e a sessão continuam.
- [ ] Um registro alterado à mão é acusado pelo `verificar-cadeia`.
- [ ] O `.exe` abre sem ser barrado pelo antivírus ou pelo SmartScreen.

## Fora desta versão

- **Coletor de eventos do Windows** (módulo 4): exige administrador; só se o ambiente permitir.
- **Empréstimo de equipamentos** (módulo 5): `MODULO_DISTRIBUICAO.md`.
- **Limpeza de fim de retenção** e **cobertura do segundo monitor**.
