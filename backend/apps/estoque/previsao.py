"""Previsão de produção: quanto deve vender no dia escolhido e quanto de insumo separar.

Olha o MESMO dia da semana nas últimas 8 semanas (só os dias em que a loja vendeu), com mais peso para as
semanas recentes. Com menos de 2 dias iguais, usa a média dos últimos 28 dias e avisa que o histórico é pouco.
Não conhece feriado, evento ou chuva: é um ponto de partida para quem cuida da cozinha."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

SEMANAS, DECAIMENTO, MIN_DIAS = 8, 0.85, 2


def media_ponderada(valores: list[float]) -> float:
    """`valores` do mais recente para o mais antigo. Função pura."""
    if not valores:
        return 0.0
    pesos = [DECAIMENTO ** i for i in range(len(valores))]
    return sum(v * p for v, p in zip(valores, pesos, strict=True)) / sum(pesos)


def _cima(v: float) -> int:
    return math.ceil(round(v, 6))


def calcular(loja, dia: date, margem_percentual: int = 10) -> dict:
    from apps.cardapio.models import Produto
    from apps.estoque.models import MovimentacaoEstoque
    from apps.pedidos.models import ItemPedido, Pedido

    hoje = timezone.localdate()
    ultimo = min(dia, hoje) - timedelta(days=1)  # o dia de hoje ainda não acabou
    inicio = ultimo - timedelta(days=7 * SEMANAS)
    base = (Pedido.objects.filter(loja=loja, data_referencia__range=(inicio, ultimo))
            .exclude(status__in=["CANCELADO", "RECUSADO"]))
    abertos = sorted(set(base.values_list("data_referencia", flat=True)), reverse=True)
    dias = [d for d in abertos if d.weekday() == dia.weekday()][:SEMANAS]
    pouco = len(dias) < MIN_DIAS
    if pouco:
        dias = [d for d in abertos if d > ultimo - timedelta(days=28)]
    out = {"data": dia, "dias_usados": dias, "pouco_historico": pouco, "margem_percentual": margem_percentual,
           "produtos": [], "insumos": [], "pedidos_previstos": 0}
    if not dias:
        return out

    por_dia = defaultdict(int)
    for d in base.filter(data_referencia__in=dias).values_list("data_referencia", flat=True):
        por_dia[d] += 1
    out["pedidos_previstos"] = round(media_ponderada([por_dia[d] for d in dias]))
    margem = 1 + margem_percentual / 100

    vendas: dict = defaultdict(lambda: defaultdict(float))
    for it in (ItemPedido.objects.filter(pedido__in=base, pedido__data_referencia__in=dias, produto__isnull=False)
               .values_list("produto_id", "pedido__data_referencia", "quantidade", "peso_gramas")):
        pid, d, qtd, peso = it
        vendas[pid][d] += qtd * (peso / 1000 if peso else 1)
    produtos = Produto.objects.select_related("categoria").in_bulk(list(vendas))
    for pid, q in vendas.items():
        p = produtos[pid]
        if p.excluido_em or not p.ativo:
            continue
        serie = [q.get(d, 0.0) for d in dias]
        media = media_ponderada(serie)
        kg = p.vendido_por_peso
        preparar = round(media * margem, 1) if kg else _cima(media * margem)
        previsto = round(media, 1) if kg else round(media)
        if not preparar:
            continue
        out["produtos"].append({"id": str(pid), "nome": p.nome, "categoria": p.categoria.nome if p.categoria_id else "",
                                "unidade": "KG" if kg else "UN", "previsto": previsto, "preparar": preparar,
                                "minimo": round(min(serie), 1), "maximo": round(max(serie), 1)})
    out["produtos"].sort(key=lambda x: (-x["previsto"], x["nome"]))

    # insumos: pelo que REALMENTE saiu do estoque nesses dias (já conta tamanho, adicional e combo)
    consumo: dict = defaultdict(lambda: defaultdict(Decimal))
    for m in (MovimentacaoEstoque.objects.filter(loja=loja, produto__tipo="INSUMO", tipo__in=["SAIDA_VENDA", "ESTORNO_VENDA"],
                                                 pedido__data_referencia__in=dias)
              .values("produto_id", "pedido__data_referencia").annotate(t=Sum("quantidade")).order_by()):
        consumo[m["produto_id"]][m["pedido__data_referencia"]] -= m["t"]
    insumos = Produto.objects.in_bulk(list(consumo))
    for pid, q in consumo.items():
        p = insumos[pid]
        if p.excluido_em or not p.ativo:
            continue
        media = media_ponderada([float(q.get(d, 0)) for d in dias])
        precisa = _cima(media * margem) if p.unidade in ("UN", "CX") else round(media * margem, 3)
        if precisa <= 0:
            continue
        tem = float(p.estoque_atual)
        out["insumos"].append({"id": str(pid), "nome": p.nome, "unidade": p.unidade, "precisa": precisa, "tem": tem,
                               "falta": round(max(0.0, precisa - max(tem, 0)), 3)})
    out["insumos"].sort(key=lambda x: (-(x["falta"] > 0), x["nome"]))
    return out
