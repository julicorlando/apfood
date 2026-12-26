""""Peça também": o que costuma sair junto, pelos pedidos dos últimos 90 dias.

Força da dupla A → B = confiança (dos pedidos com A, quantos levaram B) e só conta quando B sai mais junto de A
do que sai em geral (senão o mais vendido apareceria sempre). Quem não tem histórico usa os mais pedidos."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from itertools import permutations

from django.core.cache import cache
from django.utils import timezone

DIAS, MIN_JUNTOS, MAX_POR_PRODUTO, CACHE_S = 90, 3, 6, 3600


def calcular(pedidos: list[set[str]]) -> dict:
    """`pedidos`: conjunto de produtos de cada pedido. Função pura."""
    total = len(pedidos)
    sozinho = Counter(p for ped in pedidos for p in ped)
    juntos = Counter(par for ped in pedidos if 1 < len(ped) <= 30 for par in permutations(ped, 2))
    pares: dict[str, list] = {}
    for (a, b), n in juntos.items():
        confianca = n / sozinho[a]
        if n >= MIN_JUNTOS and confianca > sozinho[b] / total:
            pares.setdefault(a, []).append((b, round(confianca, 3)))
    return {"pares": {a: [list(x) for x in sorted(v, key=lambda x: (-x[1], x[0]))[:MAX_POR_PRODUTO]] for a, v in pares.items()},
            "populares": [p for p, _ in sorted(sozinho.items(), key=lambda x: (-x[1], x[0]))[:20]]}


def da_loja(loja) -> dict:
    from apps.pedidos.models import ItemPedido

    chave = f"sugestoes:{loja.id}"
    if (r := cache.get(chave)) is None:
        por: dict = {}
        desde = timezone.localdate() - timedelta(days=DIAS)
        for pid, prod in (ItemPedido.objects.filter(pedido__loja=loja, pedido__data_referencia__gte=desde, produto__isnull=False)
                          .exclude(pedido__status__in=["CANCELADO", "RECUSADO"]).values_list("pedido_id", "produto_id")):
            por.setdefault(pid, set()).add(str(prod))
        r = calcular(list(por.values()))
        cache.set(chave, r, CACHE_S)
    return r
