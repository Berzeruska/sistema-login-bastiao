# Manutenção — guia para quem vai cuidar do Bastião

Para quem herdar o sistema: como ele é montado, como mudar com segurança, como publicar uma versão nova e o que fazer nos problemas comuns. As regras de negócio estão em `ESPECIFICACAO.md`; a instalação do zero, em `INSTALACAO.md`.

## 1. As três peças

| Peça | Onde roda | Feita com | Pasta |
| --- | --- | --- | --- |
| **Site** (API + painel) | Hospedagem (hoje, PythonAnywhere) | Python 3.11+, Flask, SQLite | `servidor/` |
| **Programa dos notebooks** | Cada notebook Windows, sem administrador | Python, só biblioteca padrão (Tkinter, ctypes, winreg, sqlite3), empacotado com PyInstaller | `cliente/` |
| **Empacotamento e testes no Windows** | GitHub Actions | PyInstaller + teste de fumaça | `empacotar/`, `.github/workflows/` |

`implantar/` é a alternativa de hospedagem num VPS próprio (Caddy + waitress + backup); não é usada hoje.

## 2. Mapa do código

**Site (`servidor/`)**

| Arquivo | O que faz |
| --- | --- |
| `regras.py` | **Todas as regras de negócio.** API e painel só chamam funções daqui. Comece por aqui. |
| `api.py` | Rotas JSON: `/api/notebook/*` (o programa dos notebooks, com token da máquina) e `/api/professor/*`. |
| `painel.py` + `templates/painel/` | Painel web (Jinja, sem JavaScript, CSRF em todo formulário). |
| `banco.py` | Tabelas (`ESQUEMA`), versão do esquema e a migração 8 → 9. |
| `cadeia.py` | Cadeia de hash (sessões, ocorrências, eventos, navegação, auditoria) e a âncora. |
| `seguranca.py` | Hash de PIN (pepper + PBKDF2), senhas e tokens. |
| `limites.py` | Limite de tentativas por máquina, aluno e IP. |
| `cli.py` | Comandos de terminal (`python -m servidor --help`). |
| `wsgi.py` | Entrada usada pelo PythonAnywhere. |
| `pacote.py` | Confere o `Bastiao.zip` antes de publicar e calcula o hash da versão. |

**Programa dos notebooks (`cliente/`)**

| Arquivo | O que faz |
| --- | --- |
| `principal.py` | Ponto de entrada: decide se este processo é a **vigia** ou a **tela**. |
| `vigia.py` | Dois processos que se reabrem um ao outro (a trava que volta sozinha). |
| `nucleo.py` | **O cérebro**, sem interface: login, sessão, 5 min / 50 min, sinais, senha mestra, envio ao site. |
| `tela.py` | A janela Tkinter (só desenha e repassa ao núcleo). |
| `trava.py` | Como a janela cobre a tela (sempre por cima, áreas de trabalho virtuais). |
| `burla.py` | Quando marcar BURLA DO LOGIN (só a conta). |
| `navegacao.py` | Lê o histórico do Edge/Chrome/Firefox e entrega as visitas novas. |
| `pendentes.py` | Eventos da máquina guardados sem internet; marca "rodando" (fechado à força). |
| `plataforma.py` / `plataforma_windows.py` | Tudo que é só do Windows, atrás de uma interface com versão falsa para os testes. |
| `rede.py` | HTTPS com timeout; só aceita resposta do próprio Bastião. |
| `configuracao.py` | `cliente.json` e o endereço do site embutido (`SITE_DO_PROGRAMA`). |
| `senha_mestra.py` | Confere a senha mestra pela impressão, sem rede. |

**Testes (`tests/`):** um arquivo por etapa ou lote de ajustes. `conftest.py` proíbe abrir janelas (Tkinter); o cliente é testado contra um site de verdade rodando em segundo plano (`site_de_teste.py`), com relógio falso.

## 3. Ambiente de desenvolvimento (Linux)

```bash
cd projeto
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q             # ~1 min; todos têm de passar
```

- **Ver o painel com dados fictícios:** `.venv/bin/python -m servidor --banco demo/demo.sqlite3 --config demo/servidor.json rodar --porta 8080` e abra `http://127.0.0.1:8080/painel/` (`demo/servidor.json` está em modo local; usuários e senhas da demo estão em `servidor/demo.py`).
- **Ver o programa dos notebooks sem travar nada:** `python -m cliente --dev` (janela comum, sem trava e sem vigilância). Fora do Windows a trava nunca liga sem `--dev`.
- Variáveis úteis: `BASTIAO_SITE` (troca o site embutido no cliente), `BASTIAO_CLIENTE_CONFIG` (outro `cliente.json`), `BASTIAO_CONFIG` e `BASTIAO_BANCO` (usadas pelo `wsgi.py`).

## 4. Como mudar algo com segurança

1. **Ache a regra** em `docs/ESPECIFICACAO.md` e o código em `servidor/regras.py` ou `cliente/nucleo.py`.
2. **Escreva ou ajuste o teste** em `tests/` antes ou junto com a mudança.
3. **Mudou uma regra? Mude a especificação junto.** `tests/test_online_etapa6.py` confere os números citados nos documentos (5 min, 50 min, 30 s...).
4. Rode `pytest -q`. Tudo verde.
5. Anote a decisão no fim do `CLAUDE.md` ("Registro de decisões"), com a data.
6. Commit e push para `master`. O Actions testa, gera e testa o `.exe` (seção 5).

**Cuidados que não podem ser esquecidos:**

- **Chaves na cadeia não mudam.** Os tipos gravados (`uso_sem_sessao`, `apagar_pin`, `fechado_a_forca`...) entram no hash. Para mudar o nome que aparece no painel, troque só o rótulo (`ROTULOS_OCORRENCIA` em `painel.py`).
- **Nada apaga registro.** Um teste cobra justificativa para qualquer `DELETE` novo.
- **Mudar uma tabela = subir `VERSAO_ESQUEMA`** em `banco.py` e escrever a migração ali (veja a 8 → 9, que só acrescenta uma tabela). Sem migração, o site recusa o banco antigo e não sobe. Teste a migração com uma cópia do banco real antes de publicar.
- **Nunca ponha segredo no repositório** (ele é público): `servidor.json`, banco, backups, tokens.
- **No notebook não fica dado de aluno.** Só `cliente.json`, os eventos da máquina e o marcador da navegação.

## 5. Publicar uma versão nova

**Site:**

1. Push para `master` (com os testes passando).
2. No PythonAnywhere, aba *Consoles* → **Bash** (o console dentro do site):
   ```
   cd ~/sistema-login-bastiao && git pull && touch /var/www/USUARIO_pythonanywhere_com_wsgi.py
   ```
   (`USUARIO` = nome da conta.) O `touch` reinicia o site; o botão *Reload* da aba *Web* às vezes não basta. Se o esquema do banco mudou, a migração roda nesse reinício: **baixe uma cópia do banco antes** (aba *Files*).
3. Confira o painel e, na aba *Web*, o *Error log*.

**Programa dos notebooks:**

1. Depois do push, o GitHub Actions (workflow **exe**) roda: testes no Linux → gera `Bastiao.zip` num Windows → **teste de fumaça** no Windows (`empacotar/fumaca_windows.py`: trava, vigia, arquivos presos, início automático, histórico do navegador, fechado à força...).
2. Com tudo verde, baixe o artefato **Bastiao** da execução (aba *Actions* do GitHub, ou `gh run download <id> -n Bastiao`). Vem com o `Bastiao.zip.sha256`.
3. No painel, como adm: **Baixar o programa → Publicar** e escolha o `Bastiao.zip`. O site confere o pacote e passa a reconhecer a versão nova (hash da pasta inteira).
4. Passe o **SHA-256 do `Bastiao.exe`** (aparece na página) ao TI, para liberar no antivírus/SmartScreen.
5. Nos notebooks: feche o programa antigo (senha mestra da máquina, ou *Máquinas → desligar o bloqueio*), descompacte o novo **por cima, na mesma pasta**, e abra o `Bastiao.exe` uma vez. As versões publicadas antes continuam reconhecidas (não viram suspeita); a versão de cada notebook aparece em *Máquinas*.

**Publique primeiro o site, depois o programa:** o programa novo pode usar uma rota nova do site. O contrário é seguro: o programa antigo continua funcionando com o site novo.

## 6. Onde ficam as coisas

| O quê | Onde |
| --- | --- |
| Banco (SQLite) | No PythonAnywhere: `~/bastiao/dados/bastiao.sqlite3` |
| `servidor.json` (pepper, chave secreta) | `~/bastiao/config/servidor.json` **e duas cópias fora do servidor** (sem ele, nenhum PIN confere e as senhas mestras mudam) |
| Âncora da cadeia | `~/bastiao/ancoras/ancoras.jsonl` |
| Backups diários | `~/bastiao/backup` (tarefa diária `backup.sh`; baixar toda semana) |
| Configuração do notebook | `C:\ProgramData\Bastiao\cliente.json` |
| Eventos sem internet e marcador da navegação | `%LOCALAPPDATA%\Bastiao` (de cada conta do Windows) |
| Início automático | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, valor `BastiaoCliente` (por conta do Windows) |

## 7. Problemas comuns

| Sintoma | Causa provável | O que fazer |
| --- | --- | --- |
| Site fora do ar | Plano gratuito vencido (3 meses) | Aba *Web* → **"Run until 3 months from today"**. Pôr na agenda. |
| Site não sobe depois do `git pull` | Erro no código ou banco de esquema diferente | *Error log* na aba *Web*. Banco recusado = falta migração. |
| Notebook diz "sem conexão" | Internet, ou site fora | Abrir o site num navegador. Sem internet, o notebook continua travado (de propósito). |
| Notebook pede o número de novo | Token trocado (outro notebook foi configurado com o mesmo número) | Digitar o número certo. Fica na auditoria. |
| Programa não trava no login do Windows | Nunca foi aberto nessa conta, ou a pasta mudou/sumiu | Abrir o `Bastiao.exe` uma vez nessa conta. Instalar em pasta fixa (`C:\Program Files\Bastiao`). |
| Precisa fechar o programa num notebook | Manutenção | Senha mestra da máquina (painel *Máquinas*) no campo do PIN. Fecha até o próximo logon. |
| Aluno esqueceu o PIN | — | *Excluir PIN*; no próximo acesso ele cria outro. |
| Faixa vermelha (BURLA) | Tela contornada ou programa fechado à força | Ir à sala, checar o notebook e marcar *Verificado*. |
| "Navegação" vazia | Notebook com programa antigo, sem internet, ou sites abertos antes da 1ª abertura do programa novo | Conferir a versão em *Máquinas*; esperar 1–2 min com internet. |
| Cadeia quebrada | Alguém mexeu no banco | `python -m servidor verificar-cadeia --ancora <âncora>` mostra onde. Guardar a cópia como prova. |

## 8. Contas e acessos que precisam ser repassados

- Conta do **PythonAnywhere** (a escola deve ser a dona).
- Repositório no **GitHub** (acesso de escrita para quem mantém).
- Senha do **adm** do painel (usuário fixo `adm`; trocar com `python -m servidor trocar-senha-adm` no console do site).
- As duas cópias do **`servidor.json`**.

Nenhuma dessas informações vai para este repositório.
