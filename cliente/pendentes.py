"""O pouco que o notebook guarda no disco enquanto está sem internet.

Desde 14/12/2026 (decisão do adm), o notebook guarda num lugar SÓ DELE alguns
eventos da MÁQUINA, para não se perderem sem internet:
- "fechado_a_forca" / "desligamento_inesperado" (o Bastião não terminou direito);
- "senha_mestra_usada" (o adm desativou o notebook com a senha mestra).

Cada item tem SÓ o tipo, a hora e o que diz respeito à máquina (nada de nome,
e-mail, turma ou PIN de aluno). Sai do disco quando o site confirma que
recebeu. Teto: 7 dias e 200 itens; passou disso, o mais antigo sai.

Cada item é UM arquivo (pendentes/<id>.json): a vigia e a tela, que são dois
processos, nunca escrevem no mesmo arquivo. Fica na pasta do usuário do
Windows (%LOCALAPPDATA%\\Bastiao), porque o arquivo que um usuário cria em
C:\\ProgramData o outro não consegue apagar.

A MARCA "rodando" (rodando.json) é da vigia: criada quando ela começa e
apagada quando ela termina direito (saída autorizada ou Windows desligando). Se
a vigia começar e a marca ainda estiver lá, o Bastião anterior não terminou
direito (ver `avaliar_encerramento_anterior`).

Limite honesto: quem tem acesso à pasta pode apagar os arquivos. É cortina,
não porta.
"""

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

TETO_DE_ITENS = 200
TETO_DE_IDADE = timedelta(days=7)

# Tipos de item (as chaves vão para a cadeia do site: não mudam).
FECHADO_A_FORCA = "fechado_a_forca"
DESLIGAMENTO_INESPERADO = "desligamento_inesperado"
SENHA_MESTRA_USADA = "senha_mestra_usada"


def pasta_padrao(caminho_config: str | Path) -> Path:
    """No Windows, a pasta do usuário; fora dele (testes), ao lado da configuração."""
    if os.name == "nt" and not os.environ.get("BASTIAO_CLIENTE_CONFIG"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Bastiao"
    return Path(caminho_config).resolve().parent


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _gravar(caminho: Path, dados: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_name(f".{caminho.name}.{uuid.uuid4().hex}.tmp")
    temporario.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    os.replace(temporario, caminho)  # nunca fica pela metade


def _ler(caminho: Path) -> dict | None:
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return dados if isinstance(dados, dict) else None


class Pendentes:
    """`pasta` None = só na memória (testes que não querem disco)."""

    def __init__(self, pasta: str | Path | None, relogio=_agora):
        self.pasta = Path(pasta) if pasta is not None else None
        self.relogio = relogio
        self._memoria: dict[str, dict] = {}
        self._marca: dict | None = None

    # ------------------------------------------------------------------ itens

    def _pasta_itens(self) -> Path:
        return self.pasta / "pendentes"

    def adicionar(self, tipo: str, hora: datetime, detalhes: dict | None = None) -> dict:
        item = {"id": uuid.uuid4().hex, "tipo": tipo, "hora": hora.isoformat(timespec="seconds"),
                "detalhes": detalhes or {}}
        if self.pasta is None:
            self._memoria[item["id"]] = item
        else:
            try:
                _gravar(self._pasta_itens() / f"{item['id']}.json", item)
            except OSError:
                self._memoria[item["id"]] = item  # sem disco: ao menos sobe nesta execução
        self._aparar()
        return item

    def itens(self) -> list[dict]:
        """Do mais antigo para o mais novo."""
        lidos = list(self._memoria.values())
        if self.pasta is not None and self._pasta_itens().is_dir():
            for arquivo in self._pasta_itens().glob("*.json"):
                item = _ler(arquivo)
                if item and isinstance(item.get("id"), str) and arquivo.stem == item["id"]:
                    lidos.append(item)
        return sorted(lidos, key=lambda i: (str(i.get("hora")), i["id"]))

    def remover(self, item_id: str) -> None:
        self._memoria.pop(item_id, None)
        if self.pasta is not None:
            try:
                (self._pasta_itens() / f"{item_id}.json").unlink(missing_ok=True)
            except OSError:
                pass

    def _aparar(self) -> None:
        """Teto: 7 dias e 200 itens."""
        itens = self.itens()
        limite = self.relogio() - TETO_DE_IDADE
        for item in itens:
            try:
                velho = datetime.fromisoformat(item["hora"]) < limite
            except (TypeError, ValueError):
                velho = True
            if velho:
                self.remover(item["id"])
        itens = self.itens()
        for item in itens[:max(0, len(itens) - TETO_DE_ITENS)]:
            self.remover(item["id"])

    def __len__(self) -> int:
        return len(self.itens())

    # ---------------------------------------------------------- marca rodando

    def _arquivo_marca(self) -> Path:
        return self.pasta / "rodando.json"

    def marca(self) -> dict | None:
        if self.pasta is None:
            return self._marca
        return _ler(self._arquivo_marca())

    def marcar_rodando(self) -> None:
        marca = {"desde": self.relogio().isoformat(timespec="seconds")}
        if self.pasta is None:
            self._marca = marca
            return
        try:
            _gravar(self._arquivo_marca(), marca)
        except OSError:
            pass

    def limpar_rodando(self) -> None:
        self._marca = None
        if self.pasta is not None:
            try:
                self._arquivo_marca().unlink(missing_ok=True)
            except OSError:
                pass


def avaliar_encerramento_anterior(marca: dict | None, hora_do_boot: datetime | None,
                                  desligamento_inesperado_desde) -> str | None:
    """O Bastião anterior terminou direito? Devolve o tipo da ocorrência, ou None.

    - Sem marca: terminou direito.
    - O Windows NÃO reiniciou desde que a vigia começou: os processos morreram
      com o computador ligado = FECHADO À FORÇA (BURLA DO LOGIN). Falta de luz
      e bateria acabando sempre reiniciam o Windows, então não caem aqui.
    - O Windows reiniciou: os eventos 41/6008 do Windows dizem se foi um
      desligamento inesperado (luz, bateria, botão segurado). Se não houver
      evento, foi um desligamento normal com o Bastião já morto = FECHADO À FORÇA.
      Se o Windows não deixar ler os eventos, NUNCA acusa: "desligamento
      inesperado" (decisão do adm, 14/12/2026: nada de alarme falso).
    """
    if not marca:
        return None
    try:
        desde = datetime.fromisoformat(str(marca.get("desde")))
    except ValueError:
        return DESLIGAMENTO_INESPERADO  # marca ilegível: não acusa ninguém
    if desde.tzinfo is None:
        desde = desde.replace(tzinfo=timezone.utc)
    # Folga de 2 min: a hora do boot vem de uma conta (agora - tempo ligado).
    if hora_do_boot is not None and hora_do_boot < desde - timedelta(minutes=2):
        return FECHADO_A_FORCA
    inesperado = desligamento_inesperado_desde(desde)
    if inesperado is None or inesperado:
        return DESLIGAMENTO_INESPERADO
    return FECHADO_A_FORCA
