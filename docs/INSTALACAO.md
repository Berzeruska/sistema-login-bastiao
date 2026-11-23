# Instalação — guia para o TI e o adm

São duas partes: **hospedar o site** (uma vez) e **baixar o `.exe` em cada notebook**. Não há mais servidor na rede da escola.

> **Antes de qualquer dado real:** autorização por escrito da escola/TI para hospedar dados de alunos, em boa parte menores, e aviso aos alunos. Até lá, use só a demonstração (seção 9).

**Decidido (23/11/2026):** hospedagem num **VPS da escola/Núcleo** (nunca pessoal), com disco persistente e Caddy; repositório **privado**, com todo segredo fora dele; download do `.exe` pelo painel, com login. **Ainda falta:** o VPS e a primeira geração do `.exe` no GitHub. O que depende disso está marcado com **[etapa 7]**.

## 1. O que é preciso

| Item | Requisito |
| --- | --- |
| Hospedagem | VPS da escola/Núcleo, Linux com Python 3.11 ou superior, **disco persistente** (o banco é um arquivo SQLite) e 1 GB livre |
| Endereço | Um nome (domínio) com **HTTPS** |
| Processo | **Um só.** O limite de tentativas fica na memória dele; dois processos dobrariam o limite |
| Notebooks | Windows, com internet. Não precisa de administrador para usar, mas o TI precisa **liberar o `.exe`** (seção 6) |
| Lista de alunos | CSV com as colunas `nome`, `email` e `turma` |

Hospedagem que apaga o disco a cada atualização não serve: o banco se perderia.

## 2. Hospedar o site

Para um VPS Ubuntu ou Debian, com Caddy. **[etapa 7]** Ainda não executado num VPS real.

### 2.1 Programa

```
sudo apt update
sudo apt install python3 python3-venv
sudo adduser --system --group --home /opt/bastiao bastiao
sudo cp -r <pasta do programa>/. /opt/bastiao/
sudo chown -R bastiao:bastiao /opt/bastiao
cd /opt/bastiao
sudo -u bastiao python3 -m venv .venv
sudo -u bastiao .venv/bin/pip install -r requirements.txt
```

Daqui em diante, `python` quer dizer `sudo -u bastiao .venv/bin/python`, rodado dentro de `/opt/bastiao`.

### 2.2 Configuração (uma vez só)

```
python -m servidor instalar
```

Cria o `config/servidor.json`, com o **pepper dos PINs** e a chave dos logins, e calibra o PIN para esta máquina. Não sobrescreve um arquivo existente, porque isso invalidaria todos os PINs. **Faça já a cópia dele (seção 4).**

| Campo do `servidor.json` | Para quê | Padrão |
| --- | --- | --- |
| `modo_local` | `true` = HTTP, só nesta máquina (demonstração). **Em produção, `false`** | `false` |
| `proxy_confiavel` | IP do proxy que cuida do HTTPS. Use `"*"` só se ninguém mais alcançar a porta do Bastião | `127.0.0.1` |
| `proxies` | Quantos proxies em sequência | 1 |
| `dominios_email` | Domínios aceitos no e-mail do aluno (exatos) | `["escola.pr.gov.br"]` |
| `vigia` | BURLA DO LOGIN: `segundos` de uso contínuo (3 a 60) e `tolerancia` ao abrir (5 a 120) | 5 e 10 |
| `limites` | Tentativas `[pedidos, segundos]`: `maquina`, `aluno`, `painel_ip`, `token_invalido_ip` | 30, 20, 60 e 120 por minuto |
| `turnos` | Turnos do filtro de sessões | manhã, tarde e noite |
| `arquivo_ancora` | Onde gravar as âncoras (caminho absoluto) | `ancoras/ancoras.jsonl` |

Depois de mudar o arquivo, reinicie o serviço.

### 2.3 HTTPS

O Bastião escuta **só em `127.0.0.1:8080`** e recusa todo pedido que não tenha chegado por HTTPS. Quem cuida do certificado é um proxy na frente dele.

**Caddy** (obtém e renova o certificado sozinho), em `/etc/caddy/Caddyfile`:

```
bastiao.exemplo {
    reverse_proxy 127.0.0.1:8080
}
```

**nginx:** dentro do `server` com o certificado:

```
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Use `$remote_addr`, e não `$proxy_add_x_forwarded_for`. No firewall, abra só 80, 443 e o acesso de administração; **nunca a 8080**.

### 2.4 Serviço

`/etc/systemd/system/bastiao.service`:

```
[Unit]
Description=Sistema Login Bastiao
After=network-online.target
Wants=network-online.target

[Service]
User=bastiao
WorkingDirectory=/opt/bastiao
ExecStart=/opt/bastiao/.venv/bin/python -m servidor rodar
UMask=0077
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload
sudo systemctl enable --now bastiao
```

Confira: `https://bastiao.exemplo/painel/` abre o login; `http://127.0.0.1:8080/painel/`, direto no servidor, responde "https_obrigatorio".

## 3. Cadastros

```
python -m servidor criar-adm
```

O resto é feito no painel, pelo adm (usuário `adm`):

1. **Professores e operadores:** nome, usuário, senha inicial (mínimo 10) e papel. Cada um troca a senha no primeiro acesso.
2. **Turmas e alunos:** *Importar alunos* (CSV) ou um a um, em *Turmas e PINs*. Confira na prévia as turmas que serão criadas.
3. **Máquinas:** nome **e número** (o que está escrito atrás do notebook). O **token** aparece uma única vez; sem número no painel, o notebook não é configurado.
4. **Programa dos notebooks:** seção 6.

Os mesmos cadastros por comando: `python -m servidor criar-professor` (com `--papel operador`), `python -m servidor importar-alunos`, `python -m servidor registrar-maquina`.

## 4. Backup

### 4.1 O `config/servidor.json`, separado do banco

- **Se ele se perder, nenhum PIN confere** e todos refazem o cadastro.
- **Se vazar junto com o banco,** quem tiver os dois consegue testar os PINs.

Copie-o para **dois lugares fora do servidor**, nunca no mesmo destino do backup do banco. Só muda quando você o edita.

### 4.2 Banco e âncora, todo dia

```
#!/bin/sh
# /opt/bastiao/backup_diario.sh
set -e
cd /opt/bastiao
PY=/opt/bastiao/.venv/bin/python
$PY -m servidor gravar-ancora
$PY -m servidor copiar-banco --destino /mnt/backup/bastiao/banco/
```

Agende no cron da conta `bastiao`. Depois, leve para **fora do servidor**: a cópia do banco, para um destino protegido (são dados de alunos); e o `ancoras/ancoras.jsonl`, para **outro** destino.

- `copiar-banco` é seguro com o site no ar e nunca sobrescreve uma cópia anterior.
- **Guarde as cópias por mais de 1 mês** (a retenção mínima). Nenhum comando do Bastião apaga registro; apagar cópias antigas é decisão da escola.
- A âncora anota o último hash de cada cadeia. Sem ela, quem tivesse acesso total ao banco poderia reescrever o fim da cadeia.

## 5. Conferir e restaurar

```
python -m servidor verificar-cadeia --ancora /caminho/da/copia/ancoras.jsonl
```

**Restaurar:** reinstale o programa, **não** rode o `instalar`; devolva o `config/servidor.json`, ponha a cópia do banco em `dados/bastiao.sqlite3` (dono `bastiao`) e rode o `verificar-cadeia`.

**Atualizar:** faça o backup, pare o serviço, troque o programa (preservando `config/`, `dados/` e `ancoras/`) e ligue. Um banco de outra versão de esquema é recusado, e não alterado.

## 6. Antes do piloto: liberar o `.exe` no antivírus e no SmartScreen

> **Aviso ao TI — fazer ANTES do piloto.** O `.exe` **não tem assinatura digital** e se comporta de um jeito que antivírus costuma estranhar: dois processos que se reabrem, janela que cobre a tela e abertura automática no logon. É o funcionamento esperado da trava. Sem a liberação, ele pode ser bloqueado, posto em quarentena ou apagado.

1. **Confira o arquivo.** O SHA-256 do `.exe` tem de ser igual ao mostrado no painel, em *Baixar o programa*:

   ```
   certutil -hashfile Bastiao.exe SHA256
   ```

2. **Antivírus (Microsoft Defender ou outro):** libere **por esse hash**. Evite liberar uma pasta inteira, que abriria caminho para outros programas. **Não desative o antivírus.**
3. **SmartScreen:** libere pela política da rede. Num notebook isolado: *Propriedades → Desbloquear* no arquivo, e "Mais informações → Executar assim mesmo" na primeira abertura.
4. **AppLocker, WDAC ou Smart App Control,** se existirem: inclua a regra para o mesmo hash. O Smart App Control (Windows 11) pode não aceitar exceção por programa; confirme nos notebooks.
5. **Teste:** abra, feche a tela (ela deve voltar), reinicie o notebook e confira, um dia depois, se o arquivo continua lá.
6. **Repita a cada versão:** o hash muda.

Assinar o `.exe` com um certificado de código resolveria a maior parte disto; é decisão da escola/TI.

### 6.1 Gerar e publicar o `.exe` (quem cuida do servidor)

O `.exe` é gerado e testado num Windows do **GitHub Actions** (`.github/workflows/exe.yml`), a cada envio ao repositório. **[etapa 7]** Só funciona depois do primeiro push.

1. No GitHub: *Actions → exe → a execução → Artifacts → Bastiao*. Baixe e descompacte; o `Bastiao.exe.sha256` vem junto.
2. Copie o `.exe` para o VPS e publique:

   ```
   python -m servidor publicar-cliente /caminho/Bastiao.exe --versao 1.0.0
   ```

   O comando põe o arquivo para download no painel e registra o hash como versão oficial; um notebook com outro hash fica suspeito. As versões anteriores continuam reconhecidas até todos atualizarem.

O painel só entrega o arquivo se ele for exatamente o publicado: trocado no disco, é recusado.

## 7. Notebooks

1. Entre no painel, *Baixar o programa*, e ponha numa pasta fixa, por exemplo `%LOCALAPPDATA%\Bastiao\`. Não use Downloads: é desse lugar que ele abrirá em cada logon.
2. Abra. Na primeira vez, ele pede o **endereço do site** (`https://...`), o **número da máquina** e o **token**. O site confirma que o número é o daquele token.
3. Pronto: aparece a tela de login, e ele passa a abrir sozinho no logon **daquele usuário** do Windows. Havendo mais de um usuário, abra uma vez em cada.

No notebook fica só `C:\ProgramData\Bastiao\cliente.json`: endereço, número e token. Nenhum dado de aluno, fila ou log.

- **Sem internet** a tela não libera. Para ligar o Wi-Fi, Ctrl+Alt+Del costuma mostrar o ícone de rede (a confirmar no piloto).
- **Manutenção:** Ctrl+Shift+F12 na tela de login e a senha do adm, **com internet**. "Fechar o Bastião" encerra a trava até ser aberta de novo; use para atualizar o `.exe`.
- **Token perdido ou notebook extraviado:** no painel, *Máquinas → Revogar*, depois *Reemitir*. Apague o `cliente.json` e configure de novo.

### 7.1 A trava: cortina, não porta

Sem administrador, o Bastião é um **impedimento forte e um registro, não uma tranca absoluta**. A lista completa está na especificação, em "Limites conhecidos". Os principais:

- **Matar os dois processos juntos** ("Finalizar árvore de processos") **passa sem registro até o próximo logon.** Nada aparece no painel. **A defesa nesse caso é a entrega física pela operadora**, só para as turmas autorizadas, com anotação de quem recebeu.
- **Só a tela principal é coberta:** segundo monitor e projetor ficam de fora, por ora. No piloto, prefira notebooks sem tela externa.
- A inicialização automática pode ser desativada pelo usuário do Windows.
- Fechar a tela, sozinho, não aparece no painel: relançar é normal e nunca é burla.

**O que o TI pode fazer para reforçar** (recomendado, não exigido): contas de aluno como **usuário padrão**; Gerenciador de Tarefas bloqueado por política; **quiosque** (Shell Launcher) onde a edição do Windows permitir.

**BURLA DO LOGIN** aparece quando a máquina é usada por cima da tela por mais de 5 segundos contínuos. A instrução do painel é: "BURLA DO LOGIN — verifique a sala, investigue quem burlou e cheque o notebook."

**Modo `--dev`:** janela comum, sem trava, para ver a tela no desenvolvimento. Nunca nos notebooks dos alunos. Fora do Windows a trava não liga.

## 8. Dia a dia no painel

| Situação | Quem | Onde |
| --- | --- | --- |
| Turma nova criando PIN | Professor ou operador | *Turmas e PINs → Liberar cadastro de PIN* (30 min) |
| Aluno esqueceu o PIN | Professor ou operador | *Excluir PIN* → *Liberar novo PIN* (só aquele aluno). O adm só exclui |
| Faixa amarela | Professor ou operador | Falar com o aluno; se preciso, excluir o PIN |
| Faixa vermelha (BURLA) | Qualquer um | Ir à sala, checar o notebook e marcar **Verificado** |
| Aluno mudou de turma ou saiu | Adm | *Editar* ou *Desativar* |
| Professor saiu | Adm | *Professores e operadores → Desativar* |

| Comando | Para quê |
| --- | --- |
| `python -m servidor trocar-senha-adm` | Trocar a senha do adm |
| `python -m servidor revogar-maquina --nome NB-ESC-07` | Invalidar um token |
| `python -m servidor reemitir-token --nome NB-ESC-07` | Token novo para máquina revogada |
| `python -m servidor alterar-numero-fisico --maquina NB-ESC-07 --numero 07` | Corrigir o número |
| `python -m servidor listar-pin-compartilhado` | Indícios de PIN compartilhado |
| `python -m servidor registrar-versao-cliente --hash <sha256>` | Reconhecer uma versão sem publicá-la |
| `python -m servidor medir-pin` | Tempo de uma conferência de PIN |

## 9. Demonstração (dados fictícios)

```
python -m servidor --banco demo/demo.sqlite3 --config demo/servidor.json semear-demo
python -m servidor --banco demo/demo.sqlite3 --config demo/servidor.json rodar
```

Abra `http://127.0.0.1:8080/painel/` na mesma máquina. O comando mostra as senhas. Ele se recusa a rodar no banco real ou num banco com dados; para refazer, apague a pasta `demo/`.

## 10. Conferir no piloto (nada disto foi testado num Windows real)

- [ ] Antivírus e SmartScreen liberados; o `.exe` continua lá no dia seguinte.
- [ ] A tela cobre tudo; a lista de turmas funciona com mouse e teclado.
- [ ] Fechar a tela: volta em instantes, e nada aparece no painel.
- [ ] 2 minutos parado: pede o PIN. 30 minutos: encerrada por inatividade.
- [ ] Reiniciar: abre sozinho no logon.
- [ ] Desligar e cancelar: a trava continua. Desligar: sessão encerrada como normal.
- [ ] Usar outra janela por cima por mais de 5 segundos: caso preto. Aviso do Windows que aparece e some: nada.
- [ ] Ctrl+Alt+Del permite ligar o Wi-Fi com a tela travada.
- [ ] Com um segundo usuário do Windows: lê a configuração e abre.
