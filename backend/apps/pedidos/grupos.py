"""Pedido em grupo: cada pessoa monta o seu no próprio celular; quem criou fecha e a loja recebe UM pedido.

Cada um só altera a própria parte (token do participante, guardado no aparelho). O telefone e o endereço de
quem criou nunca aparecem para os outros. A entrega é dividida igualmente entre quem pediu."""

from __future__ import annotations

from datetime import timedelta

from apfood_core.enums import CanalVenda
from django.db import transaction
from django.utils import timezone

from apps.core.excecoes import ErroNegocio

from . import services as ps
from .models import Pagamento, ParticipanteGrupo, PedidoGrupo

G = PedidoGrupo
HORAS, MAX_PESSOAS, MAX_ITENS = 6, 30, 30


def _nome(nome: str) -> str:
    n = " ".join(str(nome or "").split())[:40]
    if not n:
        raise ErroNegocio("informe seu nome", "nome")
    return n


def _aberto(grupo) -> G:
    g = G.objects.select_for_update().select_related("loja").get(pk=grupo.pk)
    if g.status == G.ENVIADO:
        raise ErroNegocio("o pedido do grupo já foi enviado")
    if g.status == G.CANCELADO or g.expira_em <= timezone.now():
        raise ErroNegocio("este pedido em grupo foi encerrado")
    return g


def participante(grupo, token) -> ParticipanteGrupo:
    p = grupo.participantes.filter(token=str(token or "-")).first()
    if p is None:
        raise ErroNegocio("entre no grupo primeiro")
    return p


def _dono(grupo, token) -> ParticipanteGrupo:
    p = participante(grupo, token)
    if not p.dono:
        raise ErroNegocio("só quem criou o grupo pode fazer isso")
    return p


@transaction.atomic
def criar(loja, nome) -> tuple[G, ParticipanteGrupo]:
    if not loja.pedido_em_grupo:
        raise ErroNegocio("esta loja não aceita pedido em grupo")
    g = G.objects.create(loja=loja, expira_em=timezone.now() + timedelta(hours=HORAS))
    return g, ParticipanteGrupo.objects.create(grupo=g, nome=_nome(nome), dono=True)


@transaction.atomic
def entrar(grupo, nome) -> ParticipanteGrupo:
    g = _aberto(grupo)
    n = _nome(nome)
    if g.participantes.count() >= MAX_PESSOAS:
        raise ErroNegocio(f"o grupo já tem {MAX_PESSOAS} pessoas")
    if g.participantes.filter(nome__iexact=n).exists():
        raise ErroNegocio(f"já tem alguém com o nome {n}: acrescente o sobrenome", "nome")
    return ParticipanteGrupo.objects.create(grupo=g, nome=n)


def _precificar(loja, itens: list[dict]):
    """(ItemIn, totais por item) com os preços e regras do servidor."""
    from apps.api.publico import conferir_horarios
    from apps.api.views import pedido_in

    conferir_horarios(loja, itens, timezone.now())
    dados = pedido_in({"canal": CanalVenda.ONLINE, "tipo_atendimento": "RETIRADA", "itens": itens}, loja)
    linhas, _ = ps._montar_itens(loja, dados)
    return dados.itens, [x["total"] for x in linhas]


@transaction.atomic
def salvar_itens(grupo, token, itens: list[dict], pronto: bool) -> ParticipanteGrupo:
    g = _aberto(grupo)
    p = participante(g, token)
    if len(itens) > MAX_ITENS:
        raise ErroNegocio(f"até {MAX_ITENS} itens por pessoa")
    p.total_centavos = sum(_precificar(g.loja, itens)[1]) if itens else 0
    p.itens = [{**i, "produto_id": str(i["produto_id"]), "variacao_id": str(i["variacao_id"]) if i.get("variacao_id") else None,
                "sabores": [str(s) for s in i.get("sabores", [])],
                "adicionais": [{"adicional_id": str(a["adicional_id"]), "quantidade": a["quantidade"]} for a in i.get("adicionais", [])]}
               for i in itens]
    p.pronto = bool(pronto and itens)
    p.save()
    return p


@transaction.atomic
def remover(grupo, token_dono, participante_id) -> None:
    g = _aberto(grupo)
    _dono(g, token_dono)
    g.participantes.filter(pk=participante_id, dono=False).delete()


@transaction.atomic
def cancelar(grupo, token_dono) -> None:
    g = _aberto(grupo)
    _dono(g, token_dono)
    g.status = G.CANCELADO
    g.save(update_fields=["status", "atualizado_em"])


def dividir(total: int, partes: int) -> list[int]:
    """Divide sem perder centavo (os primeiros ficam com o centavo a mais)."""
    base, resto = divmod(total, partes)
    return [base + (1 if i < resto else 0) for i in range(partes)]


@transaction.atomic
def fechar(grupo, token_dono, dados: dict):
    """Junta tudo em UM pedido online. `dados`: nome, telefone, tipo de atendimento, endereço, observação."""
    from apps.api.views import pedido_in

    g = _aberto(grupo)
    _dono(g, token_dono)
    pessoas = [p for p in g.participantes.all() if p.itens]
    if not pessoas:
        raise ErroNegocio("ninguém escolheu nada ainda")
    itens, subtotais = [], []
    for p in pessoas:
        try:
            _, totais = _precificar(g.loja, p.itens)
        except ErroNegocio as exc:
            raise ErroNegocio(f"{p.nome}: {exc.mensagem}") from exc
        subtotais.append(sum(totais))
        itens += [{**i, "observacao": (f"Para {p.nome}" + (f": {i['observacao']}" if i.get("observacao") else ""))[:255]}
                  for i in p.itens]
    entrada = pedido_in({**dados, "canal": CanalVenda.ONLINE, "itens": itens}, g.loja)
    entrada.observacao = f"[Pedido em grupo: {len(pessoas)} pessoas] {entrada.observacao}".strip()
    pedido = ps.criar_pedido(g.loja, entrada)
    entrega = dividir(pedido.total_centavos - sum(subtotais), len(pessoas))
    for p, sub, taxa in zip(pessoas, subtotais, entrega, strict=True):
        p.total_centavos = sub + taxa
        p.save(update_fields=["total_centavos", "atualizado_em"])
    g.participantes.exclude(pk__in=[p.pk for p in pessoas]).update(total_centavos=0)
    g.status, g.pedido = G.ENVIADO, pedido
    g.save(update_fields=["status", "pedido", "atualizado_em"])
    return pedido


@transaction.atomic
def pagar_parte(grupo, token) -> Pagamento:
    """Pix da parte de uma pessoa."""
    g = G.objects.select_for_update().get(pk=grupo.pk)
    p = participante(g, token)
    if g.status != G.ENVIADO or g.pedido is None:
        raise ErroNegocio("espere quem criou o grupo enviar o pedido")
    if g.pedido.status in ("CANCELADO", "RECUSADO"):
        raise ErroNegocio("o pedido foi cancelado")
    if not p.total_centavos:
        raise ErroNegocio("você não tem itens neste pedido")
    if p.pagamento_id and p.pagamento.status == "CONFIRMADO":
        raise ErroNegocio("sua parte já está paga")
    if p.pagamento_id and p.pagamento.dados_externos.get("qr_code"):
        return p.pagamento
    if ps.falta_pagar(g.pedido) <= 0:
        raise ErroNegocio("o pedido já está pago")
    pg = ps.cobrar_pix(pedido=g.pedido, valor_centavos=min(p.total_centavos, ps.falta_pagar(g.pedido)), pagador=p.nome,
                       parte_de_grupo=True)
    p.pagamento = pg
    p.save(update_fields=["pagamento", "atualizado_em"])
    return pg


def estado(grupo, token=None) -> dict:
    """O que o celular de cada um mostra. Não traz telefone nem endereço."""
    g = grupo
    eu = g.participantes.filter(token=str(token)).first() if token else None
    pessoas = list(g.participantes.select_related("pagamento"))
    encerrado = g.status == G.CANCELADO or (g.status == G.ABERTO and g.expira_em <= timezone.now())
    ped = g.pedido
    return {
        "token": g.token, "status": "ENCERRADO" if encerrado else g.status, "expira_em": g.expira_em,
        "pessoas": [{"id": str(p.id) if eu and eu.dono else None, "nome": p.nome, "dono": p.dono, "pronto": p.pronto,
                     "eu": bool(eu and p.pk == eu.pk), "qtd_itens": sum(i.get("quantidade", 1) for i in p.itens),
                     "total_centavos": p.total_centavos,
                     "pago": bool(p.pagamento_id and p.pagamento.status == "CONFIRMADO")} for p in pessoas],
        "subtotal_centavos": sum(p.total_centavos for p in pessoas),
        "eu": {"nome": eu.nome, "dono": eu.dono, "itens": eu.itens, "pronto": eu.pronto, "total_centavos": eu.total_centavos} if eu else None,
        "pedido": {"numero": ped.numero, "status": ped.status, "total_centavos": ped.total_centavos,
                   "acompanhar": f"/pedido/{ped.token_rastreio}/" if eu and eu.dono else None,
                   "pago": ps.falta_pagar(ped) <= 0} if ped else None,
    }
