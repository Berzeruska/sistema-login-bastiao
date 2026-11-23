# Módulo 5 — Quadro de distribuição de equipamentos

**Estado:** modelo revisado com as respostas de 18/11/2026 e as decisões de 20/11/2026 (quem opera e o que marca). Restam as perguntas do fim; não implementar antes do módulo 4.

## Quem opera e o que marca (decidido em 20/11/2026)

- **Quem opera é uma pessoa leiga**, na sala dos PCs (PC central). Não é o TI nem o professor.
- Ao emprestar, ela marca só três coisas: **quantos notebooks, para qual sala, com qual professor**. Ela **não** marca números de notebook.
- **O empréstimo é só contagem** (quantos / sala / professor). A ligação entre um aluno e um notebook específico, em caso de dano, vem do **login**: a sessão grava o token da máquina, ou seja, qual notebook o aluno usou. Não vem do empréstimo.
- **A tela do empréstimo tem de ser à prova de leigo:** pouquíssimos campos, sem número de patrimônio, sem lista de notebooks para escolher. Botões grandes, uma decisão por vez, e o que for possível já vem sugerido (a sala e o professor da aula atual, pela grade).

**Referências:** fotos guardadas **fora do repositório** (trazem nomes de pessoas): `../referencias-fora-do-git/` (horários aSc, folhas de reserva, calendário, bloco de notas do PC central). Uma foto mais nítida do horário pode vir depois.

## Escopo

| Equipamento | Login (módulos 1–4) | Controle de empréstimo (este módulo) |
| --- | --- | --- |
| Notebook Windows | Sim | Sim |
| Chromebook | Não | Sim |
| Tablet | Não | Sim |
| PCs Linux do laboratório | Não | Não |

Fora deste módulo: planilha colorida (exportar ou imprimir em cores não entra no sistema).

## O que existe hoje

| Material | O que é |
| --- | --- |
| Horário das turmas (aSc TimeTables, colorido) | A grade de aulas da semana: turma × aula → disciplina + professor. A cor indica a disciplina |
| Anotações à mão nos horários | Mudanças de professor ou de turma (substituições). O sistema precisa permitir essas alterações |
| Folha "Laboratório de Informática" e folha "Tablet" | Reservas: o professor escreve o nome na célula dia × aula × turma |
| Bloco de notas "EQUIPAMENTO" no PC central (Linux Mint) | Distribuição do dia: turma + quantidade + tipo + professor + "ok" na devolução |

### Exemplos do bloco de notas

```
1 SISTEMA - 10 not Exemplar             → 1º DS: 10 notebooks, prof. Exemplar
2:F.D - 01 verde Modela               → 2º FD: 1 "verde" (PENDENTE), prof. Modela
1 B- médio- 05 not 04 chrome ficticio → 1º B: 5 notebooks + 4 Chromebooks
2 A- médio 05 tablet Amostra ok       → 2º A: 5 tablets, prof. Amostra, devolvidos
3 C médio 22 TABLET Teste            → 3º C: 22 tablets, prof. Teste
19/11/26 NOTEBOOKE E TABLET ...      → planejamento do dia seguinte
```

## Dados de referência

**Turmas do dia** (o número de sala é a confirmar; veja as perguntas):

| Turma (aSc) | Código curto | Número escrito sobre a coluna |
| --- | --- | --- |
| 1ªA - E.M. | 1A | 3 |
| 2ªA - E.M. | 2A | 1 |
| 1ªB - E.M. | 1B | 9 |
| 2ªB - E.M. | 2B | 10 |
| 3ªA - E.M. | 3A | 8 |
| 1ªA - F.D. | 1FD | 7 |
| 2ªA - F.D. | 2FD | 5 |
| 3ªA - F.D. | 3FD | 13 |
| 1ªA - D. Sistema | 1DS | 6 |
| 2ªA - D. Sistema | 2DS | 2 |
| 3ªA - D. Sistema | 3DS | 4 |

Turmas da noite citadas: 1º C, 2º C, 3º C, 2º D, 3º B (lista completa a confirmar).

**Horários das aulas (manhã):** 1ª 07:00–07:50 · 2ª 07:50–08:40 · 3ª 08:40–09:30 · intervalo 09:30–09:40 · 4ª 09:40–10:30 · 5ª 10:30–11:20 · 6ª 11:20–12:10. Noite: 5 aulas, horários a confirmar.

**Tipos de equipamento:** notebook, Chromebook, tablet. "Verde": pendente.

## Modelo

### Entidades

- **turma:** código, nome no aSc, curso (EM, FD, DS), turno, sala.
- **professor:** o mesmo cadastro do módulo 1.
- **aula:** turno, número, início, fim.
- **grade:** turma × dia da semana × aula → disciplina, professor.
- **substituicao:** data, turma, aula, professor ou turma no lugar do original, motivo. É a versão digital das anotações à mão; vale só para aquela data e não apaga a grade.
- **tipo_equipamento:** notebook, chromebook, tablet.
- **emprestimo:** data, aula(s), turma, professor, tipo, quantidade, entregue às, devolvido às, conferido por, observação. **Só contagem:** nenhum número de notebook nem de patrimônio, nem para os notebooks Windows.

### Regras

- Alterar a grade ou lançar uma substituição exige login de professor ou adm, e fica na auditoria.
- O número físico de cada notebook só é alterado pelo adm (decidido no `CLAUDE.md`). Será preenchido manualmente na implantação.

### A tela: quadro do dia

Uma linha por empréstimo, lida da esquerda para a direita, ligada por setas:

```
[ 1DS · sala 6 ] → [ 1ª–2ª aula · Prof. Exemplar ] → [ 10 notebooks ]               → [ ✓ devolvido 08:41 ]
[ 1B  · sala 9 ] → [ 3ª aula · Prof. Fictício ]  → [ 5 notebooks + 4 Chromebooks ] → [ ⏳ em uso ]
[ 3C  · noite  ] → [ Prof. Teste ]             → [ 22 tablets ]                 → [ ⚠ faltou 1 ]
```

- Filtro por data (hoje, amanhã) e por turno.
- Cor do último bloco = estado: **planejado** (cinza), **em uso** (amarelo), **devolvido e conferido** (verde), **com problema** (vermelho).
- Totais no topo: quantos de cada tipo estão fora agora e quantos sobram.
- Lançar um empréstimo em três passos: turma → professor (sugerido pela grade, já com as substituições do dia) → tipo e quantidade. Nada além disso é obrigatório (tela à prova de leigo).

### Ligação com o login

- Notebooks emprestados a uma turma: se um aluno de outra turma logar num deles, o painel marca a divergência.
- Em caso de dano: o empréstimo diz turma e professor; nos notebooks Windows, o login (o token da máquina na sessão) diz qual notebook cada aluno usou. Nos Chromebooks e tablets, que não têm login, a responsabilidade chega até turma e professor.

### Fases

1. Quadro do dia: lançamento de empréstimo, devolução e conferência.
2. Grade editável e substituições, com sugestão do professor.
3. Reservas digitais do laboratório e dos tablets, se a escola quiser (a confirmar).
4. Ligação com as sessões do login.

## Perguntas em aberto

1. **PENDENTE:** o que é "verde" (em "2:F.D - 01 verde Modela")?
2. Os números escritos à mão sobre as colunas do horário (3, 1, 9, 10...) são as salas das turmas?
3. Quantos equipamentos de cada tipo a escola tem no total?
4. As reservas do laboratório e dos tablets entram no sistema? Se sim, valem por semana fixa ou por data?
5. A noite entra no quadro? Quais são as turmas e os horários da noite?
6. A grade é digitada no sistema, ou o aSc da escola exporta um arquivo que dê para importar?
7. ~~Quem lança e confere os empréstimos?~~ Respondida em 20/11/2026: uma pessoa leiga, na sala dos PCs (ver "Quem opera e o que marca").
