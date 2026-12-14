# Sistema Login Bastião

Registro de quem usa cada notebook compartilhado da escola (Windows). Em cada notebook roda um programa, sem administrador, que trava a tela até o aluno se identificar (turma, e-mail escolar e PIN de 4 dígitos). O site guarda entrada, saída, sinais a cada minuto, ocorrências e os sites abertos no navegador, ligados ao login. Professores, operador e adm consultam tudo num painel web.

## Por onde começar

| Quero... | Leia |
| --- | --- |
| Entender o sistema em 5 minutos | [`docs/ARQUITETURA_ONLINE.md`](docs/ARQUITETURA_ONLINE.md) |
| Saber cada regra (o que faz, o que não faz, limites) | [`docs/ESPECIFICACAO.md`](docs/ESPECIFICACAO.md) |
| Instalar o site e os notebooks | [`docs/INSTALACAO.md`](docs/INSTALACAO.md) |
| **Manter e mudar o programa** (código, testes, publicar versão, problemas comuns) | [`docs/MANUTENCAO.md`](docs/MANUTENCAO.md) |
| Ver as decisões tomadas e por quê | [`CLAUDE.md`](CLAUDE.md), "Registro de decisões" |

## Em uma tela

```
notebook (Windows)                          site (Flask + SQLite)              pessoas
┌───────────────────────────┐   HTTPS      ┌──────────────────────────┐      ┌──────────────┐
│ Bastiao.exe               │ ───────────▶ │ /api/notebook/...        │      │ painel web   │
│  vigia  ⇄  tela (trava)   │  token da    │ regras + cadeia de hash  │ ◀──▶ │ adm/professor│
│  lê histórico do navegador│  máquina     │ /painel/...              │      │ /operador    │
└───────────────────────────┘              └──────────────────────────┘      └──────────────┘
```

## Comandos rápidos

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # uma vez
.venv/bin/python -m pytest -q                                        # todos os testes (~1 min)
.venv/bin/python -m servidor --help                                  # comandos do site
```

O `.exe` dos notebooks é gerado pelo GitHub Actions a cada push (workflow `exe`). Detalhes em [`docs/MANUTENCAO.md`](docs/MANUTENCAO.md).

**Nada de segredo neste repositório:** o `servidor.json` (pepper e chave secreta), o banco e os backups ficam só no servidor e nas cópias da escola.
