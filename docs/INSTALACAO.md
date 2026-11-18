# Instalação do servidor — guia para o TI

Este guia cobre o **servidor** (o PC fixo da escola). O cliente dos notebooks vem no módulo 2 e terá o seu próprio guia.

Os exemplos usam `C:\Bastiao` (Windows) e `/opt/bastiao` (Linux). Troque pelo caminho escolhido. Os comandos rodam **dentro dessa pasta**.

## 1. O que é preciso

- PC ligado durante as aulas, com Windows ou Linux, **IP fixo** na rede interna e 1 GB livre.
- Python 3.11 ou superior. No Windows, marque "Add python.exe to PATH" no instalador.
- A porta do sistema liberada no firewall, só para a rede interna (sugestão: TCP 8080).
- O CSV com a lista de alunos (colunas `nome` e `sala`) e o nome e o usuário de cada professor.

## 2. Instalação

### 2.1 Copiar o programa e instalar as dependências

Windows (Prompt de Comando):

```
cd C:\Bastiao
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Linux:

```
cd /opt/bastiao
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Nos passos seguintes, `python` quer dizer `.venv\Scripts\python` (Windows) ou `.venv/bin/python` (Linux).

### 2.2 Gerar a configuração (uma vez só)

```
python -m servidor instalar
```

O comando:

- cria `config/servidor.json` com o **pepper dos PINs** e a chave que assina os logins dos professores;
- mede o PC e escolhe quantas iterações o PIN usa (alvo: até ~100 ms por conferência);
- grava o caminho **absoluto** do arquivo de âncoras (padrão: `<pasta do programa>\ancoras\ancoras.jsonl`). Para usar outro lugar: `python -m servidor instalar --arquivo-ancora D:\Ancoras\ancoras.jsonl`.

Ele não sobrescreve um `servidor.json` que já existe, porque isso invalidaria todos os PINs.

> **Faça agora a cópia do `config/servidor.json`** (ver seção 3).

### 2.3 Criar o adm, os professores e as máquinas

```
python -m servidor criar-adm
python -m servidor criar-professor --usuario prof.maria --nome "Maria Souza"
python -m servidor importar-alunos lista_alunos.csv
python -m servidor registrar-maquina --nome NB-ESC-07 --numero-fisico 07
```

- A senha do adm precisa ter pelo menos 12 caracteres; a dos professores, pelo menos 8.
- `importar-alunos` aceita vírgula ou ponto e vírgula. Pode ser rodado de novo com a lista atualizada: só acrescenta quem é novo e avisa sobre possíveis duplicados.
- `registrar-maquina` mostra o **token** do notebook **uma única vez**. Anote-o para configurar o cliente. Se ele se perder ou vazar: `python -m servidor revogar-maquina --nome NB-ESC-07` e depois `python -m servidor reemitir-token --nome NB-ESC-07`.

### 2.4 Pôr o servidor no ar

```
python -m servidor rodar --host 0.0.0.0 --porta 8080
```

Para ele subir sozinho quando o PC liga:

- **Windows:** Agendador de Tarefas → Criar Tarefa → Disparador "Ao iniciar o sistema" → Ação: programa `C:\Bastiao\.venv\Scripts\python.exe`, argumentos `-m servidor rodar --host 0.0.0.0 --porta 8080`, "Iniciar em" `C:\Bastiao`. Marque "Executar estando o usuário conectado ou não".
- **Linux:** um serviço do systemd (`/etc/systemd/system/bastiao.service`):

  ```
  [Unit]
  Description=Sistema Login Bastiao
  After=network-online.target

  [Service]
  WorkingDirectory=/opt/bastiao
  ExecStart=/opt/bastiao/.venv/bin/python -m servidor rodar --host 0.0.0.0 --porta 8080
  Restart=on-failure
  User=bastiao

  [Install]
  WantedBy=multi-user.target
  ```

  Ative com `systemctl enable --now bastiao`.

Nos primeiros 3 minutos depois de ligar, o servidor não encerra sessões por falta de sinal. Isso dá tempo aos notebooks de se reconectarem depois de uma queda.

## 3. Backup do `config/servidor.json` — SEPARADO do banco

O `config/servidor.json` guarda o **pepper**, o segredo que entra no cálculo de todos os PINs.

- **Se ele se perder, nenhum PIN confere.** Todos os alunos precisam refazer o cadastro com o professor.
- **Se ele vazar junto com o banco,** quem tiver os dois consegue testar os PINs (só existem 10 mil combinações).

Por isso:

1. Logo depois do `instalar`, copie o arquivo para **dois lugares fora do servidor**. Por exemplo, um pendrive guardado na secretaria e o cofre de senhas do TI.
2. **Não** coloque esse arquivo na mesma pasta ou no mesmo destino do backup diário do banco. A proteção do pepper depende de os dois estarem separados.
3. O arquivo não muda depois da instalação. Basta copiá-lo uma vez (e de novo se o servidor for reinstalado).
4. Deixe a pasta `config` legível só pela conta que roda o servidor. No Linux o `instalar` já cria o arquivo com permissão 600. No Windows, ajuste as permissões da pasta.

## 4. Backup diário do banco e âncora da cadeia

Os registros são encadeados por hash: alterar ou apagar uma linha quebra a cadeia, e o `verificar-cadeia` acusa. Quem tem acesso total ao banco, porém, poderia reescrever o fim da cadeia inteira. A **âncora** fecha essa brecha. Ela anota o último hash de cada cadeia num arquivo que fica **fora do servidor**. Se depois algo anotado sumir ou mudar, a verificação acusa.

Todo dia, nesta ordem:

1. **Gravar a âncora:** `python -m servidor gravar-ancora`. Ele se recusa a gravar se a cadeia já estiver quebrada; nesse caso, rode `python -m servidor verificar-cadeia` e veja onde.
2. **Copiar o banco** de forma segura. O banco está em uso, então use a cópia do próprio SQLite, não copie o arquivo direto.
3. **Copiar o arquivo de âncoras para fora do servidor**, de preferência para um destino **diferente** do backup do banco (outra pasta de rede, outro PC do TI). Assim, quem mexer num não mexe no outro.

### Windows: `C:\Bastiao\backup_diario.bat`

```
@echo off
cd /d C:\Bastiao
set PY=C:\Bastiao\.venv\Scripts\python.exe

%PY% -m servidor gravar-ancora || exit /b 1

%PY% -c "import sqlite3,sys,datetime; d=sys.argv[2]+'\\bastiao-'+datetime.date.today().isoformat()+'.sqlite3'; o=sqlite3.connect(d); sqlite3.connect(sys.argv[1]).backup(o); o.close()" dados\bastiao.sqlite3 \\SERVIDOR-BACKUP\bastiao\banco

copy /Y C:\Bastiao\ancoras\ancoras.jsonl \\OUTRO-PC-TI\bastiao-ancoras\
```

Agende no Agendador de Tarefas: diário, num horário em que o PC esteja ligado (por exemplo, 12h30 ou o fim do último turno).

### Linux: `/opt/bastiao/backup_diario.sh`

```
#!/bin/sh
set -e
cd /opt/bastiao
PY=/opt/bastiao/.venv/bin/python

$PY -m servidor gravar-ancora

$PY -c "import sqlite3,sys,datetime; d=sys.argv[2]+'/bastiao-'+datetime.date.today().isoformat()+'.sqlite3'; o=sqlite3.connect(d); sqlite3.connect(sys.argv[1]).backup(o); o.close()" dados/bastiao.sqlite3 /mnt/backup/bastiao/banco

scp ancoras/ancoras.jsonl ti@outro-pc:/srv/bastiao-ancoras/
```

Agende no cron (`crontab -e` da conta do servidor): `30 12 * * 1-5 /opt/bastiao/backup_diario.sh`.

Troque `\\SERVIDOR-BACKUP\...`, `\\OUTRO-PC-TI\...`, `/mnt/backup/...` e `ti@outro-pc` pelos destinos reais da escola.

## 5. Verificação

Para conferir a integridade a qualquer momento:

```
python -m servidor verificar-cadeia
```

A saída diz se a cadeia está íntegra e com qual âncora foi comparada. Se houver problema, ela lista cada registro (tabela e número) e o que aconteceu. O primeiro de cada tabela é onde a cadeia quebrou. Para conferir com a cópia externa das âncoras: `python -m servidor verificar-cadeia --ancora \\OUTRO-PC-TI\bastiao-ancoras\ancoras.jsonl`.

## 6. Tarefas do dia a dia

| Situação | Comando |
| --- | --- |
| Trocar a senha do adm | `python -m servidor trocar-senha-adm` |
| Notebook perdido, roubado ou com token vazado | `python -m servidor revogar-maquina --nome NB-ESC-07` |
| Devolver o notebook ao uso, com token novo | `python -m servidor reemitir-token --nome NB-ESC-07` |
| Corrigir o número escrito atrás do notebook | `python -m servidor alterar-numero-fisico --maquina NB-ESC-07 --numero 07` |
| Ver indícios de PIN compartilhado | `python -m servidor listar-pin-compartilhado` |
| Conferir quanto demora um PIN neste PC | `python -m servidor medir-pin` |

Senhas erradas: 5 seguidas bloqueiam aquele professor (ou o adm) por 15 minutos. O bloqueio passa sozinho, e toda tentativa fica na auditoria.

## 7. Restaurar depois de um problema

1. Reinstale o programa (seção 2.1). **Não** rode o `instalar`: copie de volta o `config/servidor.json` guardado (seção 3).
2. Copie o backup mais recente do banco para `dados/bastiao.sqlite3`.
3. Rode `python -m servidor verificar-cadeia --ancora <cópia externa das âncoras>`. Registros feitos depois da última âncora não aparecem no backup, e isso é esperado. Problema na cadeia não é.
