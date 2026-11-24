# Instalação — guia para o TI e o adm

São duas partes: **hospedar o site** (uma vez) e **baixar o `.exe` em cada notebook**. Não há mais servidor na rede da escola.

> **Antes de qualquer dado real:** autorização por escrito da escola/TI para hospedar dados de alunos, em boa parte menores, e aviso aos alunos. Até lá, use só a demonstração (seção 9).

**Decidido (23/11/2026):** hospedagem num **VPS da escola/Núcleo** (nunca pessoal), com disco persistente e Caddy; repositório **privado**, com todo segredo fora dele; download do `.exe` pelo painel, com login. **Ainda falta:** o VPS e o domínio. O que depende disso está marcado com **[etapa 7]**. A instalação da seção 2 foi provada em máquinas descartáveis (Ubuntu 24.04 e Debian 12, em contêiner), com domínio e dados fictícios; **não num VPS real, nem com certificado público**.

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

Para um VPS **só do Bastião**, Ubuntu 24.04 ou Debian 12. Domínio, caminhos, porta e destinos de backup ficam num arquivo só, o `implantacao.conf`; nada disso está no código.

### 2.1 Preparar

```
sudo apt update
sudo apt install python3-venv caddy
sudo install -d -m 755 /etc/bastiao
sudo install -m 644 implantar/implantacao.conf.exemplo /etc/bastiao/implantacao.conf
sudo nano /etc/bastiao/implantacao.conf
```

Com backup por ssh, instale também `rsync` e `openssh-client`. **[etapa 7]** O domínio precisa apontar para o VPS, e o firewall deve abrir só 80, 443 e o acesso de administração; **nunca a porta interna** (8080, no padrão).

| Chave do `implantacao.conf` | Para quê | Padrão |
| --- | --- | --- |
| `DOMINIO` | Nome do site, sem `https://`. **Obrigatório** | (vazio) |
| `EMAIL_CERTIFICADO` | Quem recebe aviso de certificado a vencer | (vazio) |
| `CERTIFICADO` | `automatico` (público) ou `interno` (só teste) | `automatico` |
| `PORTA` | Porta interna, só em 127.0.0.1 | `8080` |
| `USUARIO` | Usuário do sistema que roda o serviço | `bastiao` |
| `PASTA_PROGRAMA` | Código (trocado a cada atualização) | `/opt/bastiao` |
| `PASTA_DADOS` | Banco e o `.exe` publicado | `/var/lib/bastiao` |
| `ARQUIVO_SERVIDOR_JSON` | Segredos; fora da pasta de dados | `/etc/bastiao/servidor.json` |
| `ARQUIVO_ANCORA` | Âncoras, numa pasta só delas ou dentro dos dados | `/var/lib/bastiao/ancoras/ancoras.jsonl` |
| `ARQUIVO_CADDY` | Onde escrever o Caddyfile | `/etc/caddy/Caddyfile` |
| `BACKUP_BANCO`, `BACKUP_ANCORA` | Dois destinos diferentes (seção 4) | (vazio: sem backup) |
| `BACKUP_HORA` | Hora de Brasília | `02:30` |
| `BACKUP_CHAVE_SSH` | Chave, para destino remoto | (vazio) |
| `BACKUP_MESMO_DISCO` | `sim` aceita pasta no mesmo disco dos dados | `nao` |

### 2.2 Instalar

Na pasta do programa:

```
python3 -m implantar conferir --conf /etc/bastiao/implantacao.conf
python3 -m implantar gerar --conf /etc/bastiao/implantacao.conf --saida /tmp/ver
sudo python3 -m implantar instalar --conf /etc/bastiao/implantacao.conf --substituir-caddyfile
```

`gerar` só escreve os arquivos numa pasta, para o TI ler antes. `instalar` cria o usuário e as pastas, gera o `servidor.json` (uma vez só), escreve o Caddyfile e os serviços, liga tudo e confere se responde. O `--substituir-caddyfile` é só para a primeira vez: o Caddyfile anterior fica guardado ao lado. Se o `implantacao.conf` mudar, rode `instalar` de novo.

O serviço roda sem privilégio: não altera o próprio código nem o `servidor.json`, só escreve nos dados e só conversa com a própria máquina.

**Daqui em diante, `python -m servidor` quer dizer `sudo /opt/bastiao/bastiao`**, que roda como o usuário do serviço e já sabe os caminhos (ex.: `sudo /opt/bastiao/bastiao criar-adm`). No desenvolvimento, sem instalar, é `python -m servidor` mesmo, com `config/servidor.json` (criado por `python -m servidor instalar`).

O `servidor.json` tem o **pepper dos PINs** e a chave dos logins, e calibra o PIN para esta máquina. Nunca é sobrescrito, porque isso invalidaria todos os PINs. **Faça já a cópia dele (seção 4).**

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

Depois de mudar o arquivo: `sudo systemctl restart bastiao`.

### 2.3 HTTPS

O Bastião escuta **só em 127.0.0.1** e recusa todo pedido que não tenha chegado por HTTPS. O **Caddy** fica na frente: obtém e renova o certificado sozinho (modelo em `implantar/textos/Caddyfile`).

Se o TI preferir **nginx**, o instalador não o configura; dentro do `server` com o certificado:

```
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Use `$remote_addr`, e não `$proxy_add_x_forwarded_for`.

### 2.4 Conferir

`https://<domínio>/painel/` abre o login; no próprio servidor, `curl http://127.0.0.1:8080/painel/login` responde "https_obrigatorio". O estado e o registro: `systemctl status bastiao` e `journalctl -u bastiao`.

**Ensaio numa máquina descartável** (instala, usa, faz backup, restaura): `implantar/teste/no_docker.sh`, ou o workflow *implantacao* no GitHub, à mão. Nunca rode o ensaio no VPS.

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

### 4.1 O `servidor.json`, separado do banco

- **Se ele se perder, nenhum PIN confere** e todos refazem o cadastro.
- **Se vazar junto com o banco,** quem tiver os dois consegue testar os PINs.

Copie-o **à mão** para **dois lugares fora do servidor**, nunca no mesmo destino do backup do banco. Só muda quando você o edita. O backup automático não o leva, de propósito.

### 4.2 Banco e âncora, todo dia

Preencha `BACKUP_BANCO` e `BACKUP_ANCORA` e rode `instalar` de novo. Cada destino é:

- **uma pasta de outro disco, já montado** (o usuário do serviço precisa poder escrever nela); ou
- **`usuario@maquina:/pasta`**, por rsync sobre ssh. A chave (`BACKUP_CHAVE_SSH`) precisa ser do usuário do serviço, e a máquina de destino precisa estar no `.ssh/known_hosts` dentro de `PASTA_DADOS`. Servidor desconhecido é recusado.

O destino do banco guarda **dados de alunos**: tem de ser protegido e autorizado pela escola. O programa não cifra a cópia.

```
sudo systemctl start bastiao-backup
journalctl -u bastiao-backup -n 10
systemctl list-timers bastiao-backup.timer
```

- A cada dia: grava a âncora, copia o banco com o site no ar (o mesmo que `python -m servidor copiar-banco`), confere a cadeia **na cópia**, envia e confere o que chegou.
- **Nunca sobrescreve nem apaga** uma cópia. **Guarde-as por mais de 1 mês** (a retenção mínima); apagar as antigas é decisão da escola. Acompanhe o espaço do destino.
- Disco de backup que não montou: o backup **falha**, em vez de gravar no disco errado.
- Cadeia quebrada: a cópia é feita (é a prova), a âncora não, e o backup termina com erro.
- **Ninguém é avisado de uma falha por e-mail:** olhe o registro toda semana.
- A âncora anota o último hash de cada cadeia, e vai datada para um destino separado. Sem ela, quem tivesse acesso total ao banco poderia reescrever o fim da cadeia. Para gravar uma na hora: `python -m servidor gravar-ancora`.

## 5. Conferir, restaurar e atualizar

```
python -m servidor verificar-cadeia --ancora /caminho/da/copia/ancoras.jsonl
```

**Restaurar numa máquina nova:** siga a seção 2 até antes do `instalar`. Devolva o `servidor.json` ao lugar dele, crie as pastas, ponha a cópia do banco em `PASTA_DADOS`, com o nome `bastiao.sqlite3`, e a da âncora em `ARQUIVO_ANCORA` (tudo do usuário do serviço; se ele não existir: `sudo useradd --system --user-group --shell /usr/sbin/nologin bastiao`). Rode `instalar` e depois o `verificar-cadeia`. Com banco e sem o `servidor.json`, o instalador se recusa a gerar outro.

**Atualizar:** faça o backup, baixe a versão nova numa pasta à parte e rode `instalar` de lá. Ele troca só o código; o site fica fora do ar por alguns segundos. Um banco de outra versão de esquema é recusado, e não alterado.

## 6. Antes do piloto: liberar o `.exe` no antivírus e no SmartScreen

> **Aviso ao TI — fazer ANTES do piloto.** O `.exe` **não tem assinatura digital** e se comporta de um jeito que antivírus costuma estranhar: dois processos que se reabrem, janela que cobre a tela e abertura automática no logon. É o funcionamento esperado da trava. Sem a liberação, ele pode ser bloqueado, posto em quarentena ou apagado.

1. **Confira os arquivos.** O painel mostra, em *Baixar o programa*, dois SHA-256: o do `Bastiao.zip` (o que se baixa) e o do `Bastiao.exe` que está dentro:

   ```
   certutil -hashfile Bastiao.zip SHA256
   certutil -hashfile Bastiao.exe SHA256
   ```

2. **Antivírus (Microsoft Defender ou outro):** libere **pelo hash do `Bastiao.exe`**. Se ele barrar também alguma `.dll` da pasta `_internal`, libere-a pelo hash dela. Evite liberar uma pasta inteira, que abriria caminho para outros programas. **Não desative o antivírus.**
3. **SmartScreen:** libere pela política da rede. Num notebook isolado: *Propriedades → Desbloquear* **no `.zip`, antes de extrair** (senão cada arquivo extraído fica marcado), e "Mais informações → Executar assim mesmo" na primeira abertura.
4. **AppLocker, WDAC ou Smart App Control,** se existirem: inclua a regra para o `.exe` e as `.dll` da pasta. O Smart App Control (Windows 11) pode não aceitar exceção por programa; confirme nos notebooks.
5. **Teste:** abra, feche a tela (ela deve voltar), reinicie o notebook e confira, um dia depois, se a pasta continua inteira.
6. **Repita a cada versão:** os hashes mudam.

Assinar o `.exe` com um certificado de código resolveria a maior parte disto; é decisão da escola/TI.

### 6.1 Gerar e publicar o programa (quem cuida do servidor)

O programa é uma **pasta** (o `Bastiao.exe` e a `_internal`), entregue num `.zip`; reabre bem mais rápido do que um `.exe` único. É gerado e testado num Windows do **GitHub Actions** (`.github/workflows/exe.yml`), a cada envio ao repositório.

1. No GitHub: *Actions → exe → a execução → Artifacts → Bastiao*. O GitHub entrega um `.zip` com dois arquivos dentro: o `Bastiao.zip` e o `Bastiao.zip.sha256`.
2. **[etapa 7]** Copie o `Bastiao.zip` (sem extrair) para o VPS, num lugar que o usuário do serviço possa ler (ex.: `/srv`), e publique:

   ```
   python -m servidor publicar-cliente /caminho/Bastiao.zip --versao 1.0.0
   ```

   O comando confere o pacote, põe-no para download no painel e registra a **versão: um hash da pasta inteira**. Um notebook com arquivo alterado, a mais ou a menos fica suspeito. As versões anteriores continuam reconhecidas até todos atualizarem.

O painel só entrega o arquivo se ele for exatamente o publicado: trocado no disco, é recusado.

## 7. Notebooks

1. Entre no painel, *Baixar o programa*. No `Bastiao.zip`: *Propriedades → Desbloquear*, e depois *Extrair tudo* numa pasta fixa, por exemplo `%LOCALAPPDATA%` (fica `%LOCALAPPDATA%\Bastiao\`). Não use Downloads nem abra de dentro do `.zip`: é desse lugar que ele abrirá em cada logon.
   - **Melhor, se o TI puder:** extrair como administrador em `C:\Program Files\Bastiao`, onde o aluno não altera nada. O programa continua rodando sem administrador.
   - A pasta fica inteira: não apague, não separe e não ponha nada nela.
2. Abra o `Bastiao.exe`. Na primeira vez, ele pede o **endereço do site** (`https://...`), o **número da máquina** e o **token**. O site confirma que o número é o daquele token.
3. Pronto: aparece a tela de login, e ele passa a abrir sozinho no logon **daquele usuário** do Windows. Havendo mais de um usuário, abra uma vez em cada.

No notebook fica só `C:\ProgramData\Bastiao\cliente.json`: endereço, número e token. Nenhum dado de aluno, fila ou log.

- **Sem internet** a tela não libera. Para ligar o Wi-Fi, Ctrl+Alt+Del costuma mostrar o ícone de rede (a confirmar no piloto).
- **Manutenção:** Ctrl+Shift+F12 na tela de login e a senha do adm, **com internet**. "Fechar o Bastião" encerra a trava até ser aberta de novo; use para atualizar: apague a pasta antiga e extraia a nova no mesmo lugar.
- **Token perdido ou notebook extraviado:** no painel, *Máquinas → Revogar*, depois *Reemitir*. Apague o `cliente.json` e configure de novo.

### 7.1 A trava: cortina, não porta

Sem administrador, o Bastião é um **impedimento forte e um registro, não uma tranca absoluta**. A lista completa está na especificação, em "Limites conhecidos". Os principais:

- **Matar os dois processos juntos** ("Finalizar árvore de processos") **passa sem registro até o próximo logon.** Nada aparece no painel. **A defesa nesse caso é a entrega física pela operadora**, só para as turmas autorizadas, com anotação de quem recebeu.
- **Só a tela principal é coberta:** segundo monitor e projetor ficam de fora, por ora. No piloto, prefira notebooks sem tela externa.
- **Os arquivos da pasta:** com a trava aberta, a vigia não deixa alterá-los nem apagá-los. Com os dois processos mortos, quem puder escrever na pasta pode apagá-la, e aí o programa não abre mais. `C:\Program Files` resolve.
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

- [ ] Antivírus e SmartScreen liberados; a pasta continua inteira no dia seguinte, e o painel não mostra o notebook como suspeito.
- [ ] A tela cobre tudo; a lista de turmas funciona com mouse e teclado.
- [ ] Fechar a tela: volta em instantes, e nada aparece no painel.
- [ ] 2 minutos parado: pede o PIN. 30 minutos: encerrada por inatividade.
- [ ] Reiniciar: abre sozinho no logon.
- [ ] Desligar e cancelar: a trava continua. Desligar: sessão encerrada como normal.
- [ ] Usar outra janela por cima por mais de 5 segundos: caso preto. Aviso do Windows que aparece e some: nada.
- [ ] Ctrl+Alt+Del permite ligar o Wi-Fi com a tela travada.
- [ ] Com um segundo usuário do Windows: lê a configuração e abre.
