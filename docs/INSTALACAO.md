# Instalação do servidor — guia para o TI

## O modelo: servidor e painel na máquina da operadora, só rede interna

- O **servidor** (que recebe os registros dos notebooks) e o **painel do adm** rodam juntos na **máquina da operadora**, o PC com Linux Mint na sala dos PCs.
- Tudo fica **só na rede interna** da escola. Nada é exposto à internet, por três barreiras: o firewall só abre a porta para a rede local; o PC fica atrás do roteador da escola, sem redirecionamento de porta; e o próprio programa recusa qualquer pedido que não venha de um endereço de rede interna (10.x, 172.16–31.x, 192.168.x).
- Os notebooks e quem abre o painel precisam estar na mesma rede da escola.

## Instalação rápida: o instalador (recomendado)

Baixou, instalou: o servidor fica esperando os notebooks na rede.

1. Copie a pasta do programa para a máquina da operadora (pendrive ou download do repositório) e abra um terminal dentro dela.
2. Rode:

   ```
   sudo ./instalador/instalar-servidor.sh
   ```

3. Quando ele pedir, escolha a **senha do adm** (mínimo 12 caracteres).
4. No fim, ele mostra o **endereço e a porta** que os notebooks devem usar, por exemplo `http://192.168.1.23:8080`, e o endereço do painel (`.../painel/`).

O instalador:

- instala o que falta (Python 3.11 ou mais novo, venv, ufw) e baixa as bibliotecas do programa (precisa de internet **só durante a instalação**, para baixar; o servidor nunca fica aberto para a internet);
- cria a conta de sistema `bastiao` e copia o programa para `/opt/bastiao`;
- cria a configuração (`config/servidor.json`, com o pepper dos PINs) e o banco, e cria o adm;
- cria o serviço `bastiao`, que roda com **waitress** e **inicia junto com o sistema**;
- liga o firewall e abre a porta (padrão 8080) **só para a rede local**. Ele se recusa a abrir a porta para uma faixa que não seja de rede interna.

Pode rodar de novo (para atualizar o programa): ele **não apaga** a configuração, o banco nem as âncoras. Outra porta: `sudo BASTIAO_PORTA=9090 ./instalador/instalar-servidor.sh`. Para ver o que ele faria sem mudar nada: `BASTIAO_SIMULAR=1 ./instalador/instalar-servidor.sh`.

Depois de instalar:

- **Faça já a cópia do `/opt/bastiao/config/servidor.json`** para um pendrive guardado (seção 3).
- Para ver se está no ar: `systemctl status bastiao`. Para ver o endereço de novo: `cd /opt/bastiao && sudo -u bastiao .venv/bin/python -m servidor mostrar-endereco`.
- Dê **IP fixo** a esta máquina (no roteador, ou em *Configurações de rede*): se o IP mudar, os notebooks deixam de achar o servidor.
- Em *Gerenciamento de energia*, deixe "Suspender quando inativo" em **Nunca** (ver 2.5).
- Cadastre professores, alunos e máquinas pelo painel (seção 2.7) ou pelos comandos da seção 2.4.

As seções 2.1 a 2.6 abaixo descrevem, passo a passo, o que o instalador faz. Use-as só se precisar instalar à mão.

## 1. O que é preciso

- A máquina da operadora (Linux Mint) ligada durante as aulas, com **IP fixo** na rede interna e 1 GB livre.
- Python 3.11 ou superior (ver 2.1).
- A porta do sistema liberada no firewall, só para a rede interna (sugestão: TCP 8080).
- O CSV com a lista de alunos (colunas `nome` e `sala`) e o nome e o usuário de cada professor.

## 2. Instalação no Linux Mint

### 2.1 Python

Descubra a versão do Mint em *Menu → Informações do sistema* (ou `cat /etc/linuxmint/info`).

- **Mint 22.x** (base Ubuntu 24.04) já vem com Python 3.12. Instale só o que falta:

  ```
  sudo apt update
  sudo apt install python3-venv python3-pip
  ```

- **Mint 21.x** (base Ubuntu 22.04) vem com Python 3.10, que **não serve**. Instale o 3.11 ao lado (o do sistema continua lá):

  ```
  sudo apt update
  sudo apt install python3.11 python3.11-venv
  ```

  Nos passos abaixo, use `python3.11` no lugar de `python3`.

### 2.2 Usuário e pasta do sistema

O servidor roda numa conta própria, sem login e sem senha, e não na conta de quem usa o PC:

```
sudo adduser --system --group --home /opt/bastiao bastiao
sudo cp -r <pasta do programa>/. /opt/bastiao/
sudo chown -R bastiao:bastiao /opt/bastiao
cd /opt/bastiao
sudo -u bastiao python3 -m venv .venv
sudo -u bastiao .venv/bin/pip install -r requirements.txt
```

Nos passos seguintes, `python` quer dizer `sudo -u bastiao .venv/bin/python`, rodado dentro de `/opt/bastiao`.

### 2.3 Gerar a configuração (uma vez só)

```
python -m servidor instalar
```

O comando:

- cria `config/servidor.json` com o **pepper dos PINs** e a chave que assina os logins dos professores;
- mede o PC e escolhe quantas iterações o PIN usa (alvo: até ~100 ms por conferência);
- grava o caminho **absoluto** do arquivo de âncoras (padrão: `/opt/bastiao/ancoras/ancoras.jsonl`). Para usar outro lugar: `python -m servidor instalar --arquivo-ancora /srv/ancoras/ancoras.jsonl`.

Ele não sobrescreve um `servidor.json` que já existe, porque isso invalidaria todos os PINs.

> **Faça agora a cópia do `config/servidor.json`** (ver seção 3).

### 2.4 Criar o adm, os professores, os alunos e as máquinas

```
python -m servidor criar-adm
python -m servidor criar-professor --usuario prof.maria --nome "Maria Souza"
python -m servidor importar-alunos lista_alunos.csv
python -m servidor registrar-maquina --nome NB-ESC-07 --numero-fisico 07
python -m servidor registrar-versao-cliente --pasta cliente --descricao "piloto"
```

- A senha do adm precisa ter pelo menos 12 caracteres; a dos professores, pelo menos 8.
- **A lista de alunos é só a das turmas de Desenvolvimento de Sistemas (DS)**, as únicas que usam os notebooks. Quem não está na lista recebe "acesso não autorizado", e a recusa fica registrada no painel (Ocorrências → Acessos não autorizados). Para incluir outra turma depois, basta importá-la.
- `importar-alunos` aceita vírgula ou ponto e vírgula. Pode ser rodado de novo com a lista atualizada: só acrescenta quem é novo e avisa sobre possíveis duplicados.
- `registrar-maquina` mostra o **token** do notebook **uma única vez**. Anote-o para configurar o cliente (seção 7). Se ele se perder ou vazar: `python -m servidor revogar-maquina --nome NB-ESC-07` e depois `python -m servidor reemitir-token --nome NB-ESC-07`.
- `registrar-versao-cliente` registra a "impressão digital" (hash) da versão oficial do cliente. Um notebook que se apresentar com outro hash, ou sem nenhum, fica marcado como suspeito. Repita o comando a cada versão nova do cliente. Quando o cliente virar um `.exe` (módulo 6), use `--hash` com o valor publicado junto do instalador.

### 2.5 Firewall e IP fixo

- **IP fixo:** *Menu → Configurações de rede → (sua conexão) → engrenagem → IPv4 → Manual*. Informe o IP combinado, a máscara, o gateway e o DNS da escola.
- **Firewall:** o Mint usa o `ufw` (a tela *Configuração do firewall* é o mesmo programa). Libere a porta só para a rede da escola; troque a faixa pela real:

  ```
  sudo ufw allow from 192.168.1.0/24 to any port 8080 proto tcp
  sudo ufw enable
  sudo ufw status
  ```

- **Energia:** em *Menu → Gerenciamento de energia*, deixe "Suspender quando inativo" em **Nunca**. Com o servidor suspenso ou desligado, **ninguém entra** nos notebooks: não há login provisório, e a tela mostra "Sem conexão com o servidor — chame o responsável". Quem já estava numa sessão continua.

### 2.6 Pôr o servidor no ar

Teste rodando à mão:

```
python -m servidor rodar --host 0.0.0.0 --porta 8080
```

Para ele subir sozinho quando o PC liga, crie o serviço do systemd em `/etc/systemd/system/bastiao.service`:

```
[Unit]
Description=Sistema Login Bastiao
After=network-online.target
Wants=network-online.target

[Service]
User=bastiao
WorkingDirectory=/opt/bastiao
ExecStart=/opt/bastiao/.venv/bin/python -m servidor rodar --host 0.0.0.0 --porta 8080
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload
sudo systemctl enable --now bastiao
systemctl status bastiao
```

O painel é servido por este mesmo programa, na mesma porta: veja a seção 2.7.

Nos primeiros 3 minutos depois de ligar, o servidor não encerra sessões por falta de sinal. Isso dá tempo aos notebooks de se reconectarem e esvaziarem a fila.

### 2.7 Painel

No navegador de qualquer computador da rede da escola: **`http://IP-DA-MAQUINA-DA-OPERADORA:8080/painel/`** (na própria máquina da operadora, `http://127.0.0.1:8080/painel/`).

- **Adm:** usuário `adm` e a senha do adm.
- **Professores:** o usuário criado pelo adm e a senha inicial. No primeiro acesso, o painel exige trocar a senha antes de qualquer outra coisa; assim o adm não conhece a senha definitiva.
- O login dura 8 horas. Desativar um professor, ou trocar a senha, derruba as sessões abertas dele na hora.
- **BURLA DO LOGIN:** a máquina usada por cima da tela de verificação. Aparece numa faixa vermelha no alto de todas as páginas, com a instrução "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook.", e num quadro próprio no topo de *Ocorrências*. Em cada caso, depois de verificar, clique em **Verificado**: quem marcou e quando ficam na auditoria, e o caso sai da faixa (que conta só os não verificados). Veja a seção 7.1.
- **Apagar PIN:** em *Turmas e PINs*, um aluno por vez. O painel pergunta "Apagar o PIN de Fulano, 2º DS?" antes de apagar; não pede senha.
- **Turnos do filtro de sessões:** ficam no `config/servidor.json`, campo `turnos`. O padrão é manhã 07:00–12:10, tarde 12:10–18:00, noite 18:00–23:00 (hora de Brasília). Para mudar, edite o arquivo e reinicie o serviço (`sudo systemctl restart bastiao`).

Para conhecer o painel antes de ter dados reais, use um banco de **demonstração**, com dados fictícios e separado do real:

```
python -m servidor --banco demo/demo.sqlite3 --config demo/servidor.json semear-demo
python -m servidor --banco demo/demo.sqlite3 --config demo/servidor.json rodar
```

O comando mostra as senhas de demonstração. Ele se recusa a rodar no banco real e em qualquer banco que já tenha dados, e o painel mostra a faixa "BANCO DE DEMONSTRAÇÃO". Para refazer, apague a pasta `demo/`.

## 3. Backup do `config/servidor.json` — SEPARADO do banco

O `config/servidor.json` guarda o **pepper**, o segredo que entra no cálculo de todos os PINs.

- **Se ele se perder, nenhum PIN confere.** Todos os alunos precisam refazer o cadastro com o professor.
- **Se ele vazar junto com o banco,** quem tiver os dois consegue testar os PINs (só existem 10 mil combinações).

Por isso:

1. Logo depois do `instalar`, copie o arquivo para **dois lugares fora do servidor**. Por exemplo, um pendrive guardado na secretaria e o cofre de senhas do TI.
2. **Não** coloque esse arquivo na mesma pasta ou no mesmo destino do backup diário do banco. A proteção do pepper depende de os dois estarem separados.
3. O arquivo não muda depois da instalação. Basta copiá-lo uma vez (e de novo se o servidor for reinstalado).
4. A pasta `config` deve ser legível só pela conta `bastiao`. O `instalar` já cria o arquivo com permissão 600. Confira com `ls -l /opt/bastiao/config`.

## 4. Backup diário do banco e âncora da cadeia

Os registros são encadeados por hash: alterar ou apagar uma linha quebra a cadeia, e o `verificar-cadeia` acusa. Quem tem acesso total ao banco, porém, poderia reescrever o fim da cadeia inteira. A **âncora** fecha essa brecha. Ela anota o último hash de cada cadeia num arquivo que fica **fora do servidor**. Se depois algo anotado sumir ou mudar, a verificação acusa.

Todo dia, nesta ordem:

1. **Gravar a âncora:** `python -m servidor gravar-ancora`. Ele se recusa a gravar se a cadeia já estiver quebrada; nesse caso, rode `python -m servidor verificar-cadeia` e veja onde.
2. **Copiar o banco:** `python -m servidor copiar-banco --destino <pasta>`. A cópia usa o backup do próprio SQLite: é segura com o servidor no ar, é conferida ao final e nunca sobrescreve uma cópia anterior (o nome leva data e hora).
3. **Copiar o arquivo de âncoras para fora do servidor**, de preferência para um destino **diferente** do backup do banco (outro PC do TI, outra pasta de rede). Assim, quem mexer num não mexe no outro.

Script `/opt/bastiao/backup_diario.sh`:

```
#!/bin/sh
set -e
cd /opt/bastiao
PY=/opt/bastiao/.venv/bin/python

$PY -m servidor gravar-ancora
$PY -m servidor copiar-banco --destino /mnt/backup/bastiao/banco
scp ancoras/ancoras.jsonl ti@outro-pc:/srv/bastiao-ancoras/
```

```
sudo chown bastiao:bastiao /opt/bastiao/backup_diario.sh
sudo chmod 750 /opt/bastiao/backup_diario.sh
sudo crontab -u bastiao -e
```

Linha do cron (dias de aula, 12h30; escolha um horário em que o PC esteja ligado):

```
30 12 * * 1-5 /opt/bastiao/backup_diario.sh >> /opt/bastiao/backup.log 2>&1
```

Troque `/mnt/backup/...` e `ti@outro-pc` pelos destinos reais da escola. Para o `scp` funcionar sem senha, crie uma chave SSH para a conta `bastiao` e autorize-a no outro PC.

## 5. Verificação

Para conferir a integridade a qualquer momento:

```
python -m servidor verificar-cadeia
```

A saída diz se a cadeia está íntegra e com qual âncora foi comparada. Se houver problema, ela lista cada registro (tabela e número) e o que aconteceu. O primeiro de cada tabela é onde a cadeia quebrou. Para conferir com a cópia externa das âncoras: `python -m servidor verificar-cadeia --ancora /caminho/da/copia/ancoras.jsonl`.

## 6. Tarefas do dia a dia

| Situação | Comando |
| --- | --- |
| Trocar a senha do adm | `python -m servidor trocar-senha-adm` |
| Notebook perdido, roubado ou com token vazado | `python -m servidor revogar-maquina --nome NB-ESC-07` |
| Devolver o notebook ao uso, com token novo | `python -m servidor reemitir-token --nome NB-ESC-07` |
| Corrigir o número escrito atrás do notebook | `python -m servidor alterar-numero-fisico --maquina NB-ESC-07 --numero 07` |
| Registrar uma versão nova do cliente | `python -m servidor registrar-versao-cliente --pasta cliente` |
| Ver indícios de PIN compartilhado | `python -m servidor listar-pin-compartilhado` |
| Fazer uma cópia do banco agora | `python -m servidor copiar-banco --destino /mnt/backup/bastiao/banco` |
| Conferir quanto demora um PIN neste PC | `python -m servidor medir-pin` |

Senhas erradas: 5 seguidas bloqueiam aquele professor (ou o adm) por 15 minutos. O bloqueio passa sozinho, e toda tentativa fica na auditoria. PIN de aluno: a partir do 5º erro seguido, cada tentativa só é aceita 30 segundos depois da anterior; o professor pode zerar a contagem.

## 7. Notebooks (até o instalador do módulo 6)

Enquanto o `.exe` não existe, cada notebook de teste é configurado uma vez, com o token gerado no passo 2.4:

```
python -m cliente configurar --servidor http://IP-DA-MAQUINA-DA-OPERADORA:8080 --maquina NB-ESC-07 --token TOKEN-DA-MAQUINA
python -m cliente
```

A configuração fica em `C:\ProgramData\Bastiao\cliente.json` (Windows). Sem ela, o cliente abre explicando este passo.

### 7.1 A trava: a tela é cortina, não porta

A tela de identificação abre em tela cheia, fica sempre por cima, não tem botão de fechar (o X e o Alt+F4 não fazem nada) e volta para a frente sozinha se for tirada de lá. Sem um PIN conferido no servidor, o notebook não é usável **pelo caminho normal**.

Mas a tela sozinha é **cortina, não porta**: um programa não consegue se proteger de quem tem permissão de administrador no Windows (Gerenciador de Tarefas, encerrar processo, outra conta). **A trava só é completa com a configuração do TI:**

1. **Usuário padrão restrito** nos notebooks: a conta de uso diário dos alunos **não** é administradora. Sem isso, qualquer aluno encerra o cliente.
2. **Quiosque, onde for possível:** o Shell Launcher (troca a área de trabalho pelo cliente) só existe no Windows Enterprise, Education e IoT Enterprise. Nas máquinas Pro, o TI define a alternativa (políticas de grupo que bloqueiam o Gerenciador de Tarefas e a troca de usuário, por exemplo).
3. O cliente inicia sozinho no logon dessa conta.

O que a cortina não impede, ela denuncia. Vira **BURLA DO LOGIN** (severidade alta, em vermelho no topo do painel) quando a máquina é usada por cima da tela de verificação, e o cliente, ainda rodando, percebe:

- a tela de verificação empurrada para trás com a máquina em uso;
- a tela de verificação minimizada ou escondida com a máquina em uso.

**Não** é burla: bateria acabando, falta de energia, desligamento normal, a tela do Windows bloqueada (Win+L), a máquina parada. "Cliente encerrado sem aviso" aparece como ocorrência comum (não vermelha), porque sozinho não diferencia sabotagem de bateria ou energia.

Instrução no painel: "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook." No próximo contato com o servidor, o próprio notebook mostra o aviso na tela de login, até o próximo login conferido.

**Ainda não flagrado:** Ctrl+Alt+Del → encerrar o cliente → usar a área de trabalho. Com o cliente morto, ninguém avisa. Isso só é flagrado com segurança no módulo 4, cruzando o logon do Windows ativo sem sessão do Bastião. Até lá, a defesa é o usuário padrão restrito (item 1), que não deixa o aluno encerrar o cliente.

**Modo `--dev`** (`python -m cliente --dev`, só para inspecionar a tela): janela comum, que fecha, sem tela cheia e sem ficar por cima; não gera burla. Nunca use nos notebooks dos alunos.

## 8. Restaurar depois de um problema

1. Reinstale o programa (seção 2). **Não** rode o `instalar`: copie de volta o `config/servidor.json` guardado (seção 3).
2. Copie o backup mais recente do banco para `/opt/bastiao/dados/bastiao.sqlite3` e acerte o dono (`sudo chown bastiao:bastiao ...`).
3. Rode `python -m servidor verificar-cadeia --ancora <cópia externa das âncoras>`. Registros feitos depois da última âncora não aparecem no backup, e isso é esperado. Problema na cadeia não é.

## 9. Se o servidor for Windows

O programa é o mesmo. As diferenças:

- Python: instalador do python.org, marcando "Add python.exe to PATH". Pasta: `C:\Bastiao`; `python` quer dizer `.venv\Scripts\python`.
- Início automático: Agendador de Tarefas → Criar Tarefa → Disparador "Ao iniciar o sistema" → programa `C:\Bastiao\.venv\Scripts\python.exe`, argumentos `-m servidor rodar --host 0.0.0.0 --porta 8080`, "Iniciar em" `C:\Bastiao`.
- Backup diário: um `.bat` agendado com os mesmos três passos da seção 4 (`gravar-ancora`, `copiar-banco --destino \\SERVIDOR-BACKUP\bastiao\banco`, `copy` do arquivo de âncoras para outro PC).
- Permissões da pasta `config`: ajuste para que só a conta que roda o servidor leia.
