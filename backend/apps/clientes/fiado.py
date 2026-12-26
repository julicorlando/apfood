"""Fiado (caderneta digital).

• O gerente libera o cliente e define o limite; a loja define o prazo.
• Vender no fiado é um pagamento de forma FIADO: a venda fica quitada, nada entra no caixa e nasce uma
  COMPRA na caderneta, com vencimento.
• Quando o cliente paga (balcão ou Pix pelo link do extrato), o RECEBIMENTO entra no caixa aberto ou online.
• O saldo é sempre calculado dos lançamentos confirmados; os pagamentos quitam as compras mais antigas primeiro.
• Cobrança por WhatsApp só para o próprio cliente: no vencimento e, em atraso, no máximo a cada 7 dias.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from apfood_core.dinheiro import formatar
from apfood_core.enums import FormaPagamento
from apfood_core.enums import TipoMovimentacaoCaixa as TMC
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.excecoes import ErroNegocio
from apps.realtime import eventos

from .models import Cliente, LancamentoFiado

L = LancamentoFiado
INTERVALO_COBRANCA_DIAS = 7
FORMAS_RECEBIMENTO = {FormaPagamento.DINHEIRO, FormaPagamento.PIX, FormaPagamento.CARTAO_CREDITO,
                      FormaPagamento.CARTAO_DEBITO, FormaPagamento.OUTRO}


# ----------------------------------------------------------------------------- saldo
def _situacao(lancamentos, hoje) -> dict:
    """`lancamentos`: confirmados, do mais antigo para o mais novo."""
    compras = [x for x in lancamentos if x.tipo == L.COMPRA]
    credito = sum(x.valor_centavos for x in lancamentos if x.tipo != L.COMPRA)
    saldo = sum(x.valor_centavos for x in compras) - credito
    abertas = []
    for c in sorted(compras, key=lambda x: (x.vencimento or hoje, x.criado_em)):
        abate = min(credito, c.valor_centavos)
        credito -= abate
        if resta := c.valor_centavos - abate:
            abertas.append((c, resta))
    vencidas = [(c, r) for c, r in abertas if c.vencimento and c.vencimento < hoje]
    datas = [c.vencimento for c, _ in abertas if c.vencimento]
    return {"saldo_centavos": saldo, "vencido_centavos": sum(r for _, r in vencidas),
            "vencimento": min(datas) if datas else None, "abertas": {c.id: r for c, r in abertas}}


def situacao(cliente, hoje=None) -> dict:
    qs = L.objects.filter(cliente=cliente, status=L.CONFIRMADO).order_by("criado_em")
    return _situacao(list(qs), hoje or timezone.localdate())


def situacoes(loja, clientes, hoje=None) -> dict:
    """{cliente_id: situação} com uma consulta só."""
    hoje = hoje or timezone.localdate()
    por: dict = {}
    for x in L.objects.filter(loja=loja, cliente__in=clientes, status=L.CONFIRMADO).order_by("criado_em"):
        por.setdefault(x.cliente_id, []).append(x)
    return {c.id: _situacao(por.get(c.id, []), hoje) for c in clientes}


def listar(loja, *, busca: str = "", so_devendo: bool = False) -> list[dict]:
    qs = Cliente.objects.ativos().filter(loja=loja, anonimizado_em__isnull=True)
    if busca:
        dig = "".join(c for c in busca if c.isdigit())
        qs = qs.filter(Q(nome__icontains=busca) | (Q(telefone__contains=dig) if dig else Q(pk=None)))[:30]
    else:
        qs = qs.filter(Q(fiado_liberado=True) | Q(fiado__isnull=False)).distinct()
    clientes = list(qs)
    sit = situacoes(loja, clientes)
    out = [resumo(c, sit[c.id]) for c in clientes]
    if so_devendo:
        out = [x for x in out if x["saldo_centavos"] > 0]
    return sorted(out, key=lambda x: (-x["vencido_centavos"], -x["saldo_centavos"], x["nome"]))


def resumo(cliente, s=None) -> dict:
    s = s or situacao(cliente)
    return {"id": str(cliente.id), "nome": cliente.nome, "telefone": cliente.telefone,
            "liberado": cliente.fiado_liberado, "limite_centavos": cliente.fiado_limite_centavos,
            "saldo_centavos": s["saldo_centavos"], "vencido_centavos": s["vencido_centavos"],
            "vencimento": s["vencimento"],
            "disponivel_centavos": max(0, cliente.fiado_limite_centavos - s["saldo_centavos"]) if cliente.fiado_liberado else 0,
            "cobrado_em": cliente.fiado_cobrado_em}


def extrato(cliente) -> dict:
    s = situacao(cliente)
    linhas = []
    for x in (L.objects.filter(cliente=cliente).exclude(status=L.CANCELADO).exclude(tipo=L.RECEBIMENTO, status=L.PENDENTE)
              .select_related("pagamento__pedido", "pagamento__comanda__mesa", "usuario").order_by("-criado_em")[:200]):
        origem = ""
        if x.pagamento_id and x.pagamento.pedido_id:
            origem = f"Pedido #{x.pagamento.pedido.numero}"
        elif x.pagamento_id and x.pagamento.comanda_id:
            c = x.pagamento.comanda
            origem = f"Conta {c.mesa.nome if c.mesa_id else c.numero}".strip()
        linhas.append({"id": str(x.id), "tipo": x.tipo, "tipo_rotulo": x.get_tipo_display(), "valor_centavos": x.valor_centavos,
                       "em": x.confirmado_em or x.criado_em, "vencimento": x.vencimento, "forma": x.forma, "origem": origem,
                       "observacao": x.observacao, "por": str(x.usuario) if x.usuario_id else "",
                       "aberto_centavos": s["abertas"].get(x.id, 0) if x.tipo == L.COMPRA else 0})
    return {**resumo(cliente, s), "lancamentos": linhas}


# ----------------------------------------------------------------------------- cadastro
@transaction.atomic
def configurar(cliente, usuario, *, liberado: bool, limite_centavos: int) -> Cliente:
    if not usuario.eh_gerente:
        raise ErroNegocio("liberar fiado exige gerente")
    if limite_centavos < 0:
        raise ErroNegocio("limite inválido", "limite_centavos")
    if liberado and not limite_centavos:
        raise ErroNegocio("defina o limite do cliente", "limite_centavos")
    c = Cliente.objects.select_for_update().get(pk=cliente.pk)
    if c.anonimizado_em:
        raise ErroNegocio("cliente anonimizado")
    c.fiado_liberado, c.fiado_limite_centavos = liberado, limite_centavos
    if not c.fiado_token:
        c.fiado_token = secrets.token_urlsafe(18)
    c.save(update_fields=["fiado_liberado", "fiado_limite_centavos", "fiado_token", "atualizado_em"])
    return c


def link(cliente) -> str:
    return settings.APFOOD["URL_PUBLICA"].rstrip("/") + f"/fiado/{cliente.fiado_token}/" if cliente.fiado_token else ""


# ----------------------------------------------------------------------------- venda
def validar_compra(cliente, loja, valor_centavos: int) -> Cliente:
    """Trava o cliente e confere se ele pode comprar `valor` no fiado."""
    if not loja.fiado_ativo:
        raise ErroNegocio("o fiado está desligado nesta loja (Dados da loja)")
    if cliente is None:
        raise ErroNegocio("escolha o cliente para vender no fiado", "cliente_id")
    c = Cliente.objects.select_for_update().get(pk=cliente.pk)
    if c.loja_id != loja.id or c.excluido_em or c.anonimizado_em:
        raise ErroNegocio("cliente não encontrado", "cliente_id")
    if not c.fiado_liberado:
        raise ErroNegocio(f"{c.nome} não está liberado para fiado: peça ao gerente")
    s = situacao(c)
    if loja.fiado_bloquear_atraso and s["vencido_centavos"] > 0:
        raise ErroNegocio(f"{c.nome} tem {formatar(s['vencido_centavos'])} vencidos: receba antes de vender de novo no fiado")
    livre = c.fiado_limite_centavos - s["saldo_centavos"]
    if valor_centavos > livre:
        raise ErroNegocio(f"passa do limite de {c.nome}: disponível {formatar(max(0, livre))}")
    return c


def lancar_compra(cliente, pagamento, loja, usuario) -> L:
    return L.objects.create(loja=loja, cliente=cliente, tipo=L.COMPRA, valor_centavos=pagamento.valor_centavos,
                            vencimento=timezone.localdate() + timedelta(days=loja.fiado_prazo_dias),
                            pagamento=pagamento, usuario=usuario, confirmado_em=timezone.now())


def cancelar_compra(pagamento) -> None:
    """Pedido cancelado: a compra sai da caderneta (o que já foi pago vira crédito do cliente)."""
    L.objects.filter(pagamento=pagamento, tipo=L.COMPRA).update(status=L.CANCELADO, atualizado_em=timezone.now())


# ----------------------------------------------------------------------------- recebimento
def _valor_recebimento(cliente, valor) -> int:
    saldo = situacao(cliente)["saldo_centavos"]
    if saldo <= 0:
        raise ErroNegocio(f"{cliente.nome} não deve nada")
    if valor is None:
        return saldo
    if not 0 < valor <= saldo:
        raise ErroNegocio(f"o valor vai de R$ 0,01 até {formatar(saldo)}", "valor_centavos")
    return valor


@transaction.atomic
def receber(cliente, usuario, *, valor_centavos: int, forma: FormaPagamento, observacao: str = "", id=None) -> L:
    """Cliente pagou na loja: entra no caixa aberto de quem recebeu."""
    from apps.caixa import services as caixa
    from apps.caixa.models import MovimentacaoCaixa

    c = Cliente.objects.select_for_update().get(pk=cliente.pk)
    if id and (existente := L.objects.filter(pk=id).first()):
        if existente.cliente_id != c.id:
            raise ErroNegocio("id já usado")
        return existente
    if forma not in FORMAS_RECEBIMENTO:
        raise ErroNegocio("forma de pagamento inválida", "forma")
    valor = _valor_recebimento(c, valor_centavos)
    turno = caixa.exigir_turno(usuario, c.loja)
    x = L.objects.create(**({"id": id} if id else {}), loja=c.loja, cliente=c, tipo=L.RECEBIMENTO, valor_centavos=valor,
                         forma=forma, turno=turno, usuario=usuario, observacao=observacao[:255], confirmado_em=timezone.now())
    MovimentacaoCaixa.objects.create(loja=c.loja, turno=turno, usuario=usuario, tipo=TMC.RECEBIMENTO_FIADO,
                                     forma_pagamento=forma, valor_centavos=valor, motivo=f"Fiado de {c.nome}"[:255])
    return x


@transaction.atomic
def abater(cliente, usuario, *, valor_centavos: int, motivo: str) -> L:
    """Perdão ou correção da dívida, sem entrar dinheiro (só gerente)."""
    if not usuario.eh_gerente:
        raise ErroNegocio("abater a dívida exige gerente")
    if not motivo.strip():
        raise ErroNegocio("informe o motivo", "motivo")
    c = Cliente.objects.select_for_update().get(pk=cliente.pk)
    return L.objects.create(loja=c.loja, cliente=c, tipo=L.ABATIMENTO, valor_centavos=_valor_recebimento(c, valor_centavos),
                            usuario=usuario, observacao=motivo.strip()[:255], confirmado_em=timezone.now())


@transaction.atomic
def gerar_pix(cliente, *, valor_centavos: int | None = None) -> L:
    """QR Code Pix da dívida (Mercado Pago da loja). Fica PENDENTE até o webhook confirmar."""
    from apps.integracoes.models import Integracao
    from apps.integracoes.provedores.base import ErroProvedor
    from apps.integracoes.provedores.mercadopago import MercadoPago

    c = Cliente.objects.select_for_update().select_related("loja").get(pk=cliente.pk)
    valor = _valor_recebimento(c, valor_centavos)
    # o mesmo valor pedido de novo em menos de 20 minutos: devolve o mesmo QR Code
    recente = L.objects.filter(cliente=c, tipo=L.RECEBIMENTO, status=L.PENDENTE, valor_centavos=valor,
                               criado_em__gte=timezone.now() - timedelta(minutes=20)).order_by("-criado_em").first()
    if recente and recente.dados_externos.get("qr_code"):
        return recente
    integ = Integracao.ativa(c.loja, "PAGAMENTO", "mercadopago")
    if integ is None:
        raise ErroNegocio("Pix automático não configurado nesta loja")
    x = L.objects.create(loja=c.loja, cliente=c, tipo=L.RECEBIMENTO, status=L.PENDENTE, valor_centavos=valor,
                         forma=FormaPagamento.PIX)
    url = settings.APFOOD["URL_PUBLICA"].rstrip("/") + f"/api/webhooks/mercadopago/{c.loja_id}/"
    try:
        cob = MercadoPago(integ.obter_credenciais()["access_token"]).criar_pix(
            valor_centavos=valor, descricao=f"{c.loja.nome} — conta do cliente", email="", referencia=str(x.id),
            notification_url=url if url.startswith("https://") else "")
    except (ErroProvedor, KeyError) as exc:
        integ.registrar_erro(str(exc))
        raise ErroNegocio(f"falha ao gerar o Pix: {exc}") from exc
    x.referencia_externa = cob["id"]
    x.dados_externos = {k: cob[k] for k in ("qr_code", "qr_code_base64", "ticket_url")}
    x.save(update_fields=["referencia_externa", "dados_externos", "atualizado_em"])
    return x


@transaction.atomic
def confirmar_pix(lancamento, *, valor_centavos: int) -> L:
    """Webhook do gateway: idempotente. Pago a mais do que devia vira crédito do cliente."""
    x = L.objects.select_for_update().select_related("cliente").get(pk=lancamento.pk)
    if x.status == L.CONFIRMADO:
        return x
    if valor_centavos < x.valor_centavos:
        raise ErroNegocio("valor pago menor que o cobrado")
    x.status, x.confirmado_em = L.CONFIRMADO, timezone.now()
    x.save(update_fields=["status", "confirmado_em", "atualizado_em"])
    eventos.publicar(eventos.grupo_pdv(x.loja_id), "fiado.recebido", {"cliente": x.cliente.nome, "valor_centavos": x.valor_centavos})
    return x


# ----------------------------------------------------------------------------- cobrança
def mensagem(cliente, s, hoje) -> str:
    nome = cliente.nome.split(" ")[0] if cliente.nome else ""
    if s["vencido_centavos"]:
        corpo = f"passando para lembrar da sua conta: {formatar(s['vencido_centavos'])} já venceram"
        if s["saldo_centavos"] > s["vencido_centavos"]:
            corpo += f" (total em aberto {formatar(s['saldo_centavos'])})"
    elif s["vencimento"] == hoje:
        corpo = f"sua conta de {formatar(s['saldo_centavos'])} vence hoje"
    else:
        corpo = f"sua conta em aberto é de {formatar(s['saldo_centavos'])}"
        if s["vencimento"]:
            corpo += f", com vencimento em {s['vencimento']:%d/%m}"
    return (f"Oi{', ' + nome if nome else ''}! Aqui é da *{cliente.loja.nome}*: {corpo}.\n"
            f"Veja o extrato e pague por aqui: {link(cliente)}\nSe já pagou, pode desconsiderar. Obrigado!")


def cobrar(cliente, *, manual: bool = True) -> None:
    from apps.integracoes.models import Integracao
    from apps.integracoes.tarefas import enfileirar

    hoje = timezone.localdate()
    s = situacao(cliente, hoje)
    if s["saldo_centavos"] <= 0:
        raise ErroNegocio(f"{cliente.nome} não deve nada")
    if len(cliente.telefone) < 10:
        raise ErroNegocio("cliente sem celular cadastrado")
    integ = Integracao.ativa(cliente.loja, "WHATSAPP", "whatsapp")
    if integ is None:
        raise ErroNegocio("conecte o WhatsApp da loja em Configurações → WhatsApp")
    if manual and cliente.fiado_cobrado_em == hoje:
        raise ErroNegocio("este cliente já recebeu um lembrete hoje")
    if not cliente.fiado_token:
        cliente.fiado_token = secrets.token_urlsafe(18)
    cliente.fiado_cobrado_em = hoje
    cliente.save(update_fields=["fiado_token", "fiado_cobrado_em", "atualizado_em"])
    enfileirar("whatsapp.enviar", {"integracao_id": str(integ.id), "telefone": cliente.telefone,
                                   "mensagem": mensagem(cliente, s, hoje)}, chave=f"fiado-{cliente.id}-{hoje}")


def rodar(loja, agora=None) -> int:
    """Lembrete automático (rotinas_diarias, 10h às 20h): no dia do vencimento e, em atraso, a cada 7 dias."""
    agora = timezone.localtime(agora or timezone.now())
    if not (loja.fiado_ativo and loja.fiado_cobranca_automatica and 10 <= agora.hour < 20):
        return 0
    hoje, n = agora.date(), 0
    clientes = list(Cliente.objects.ativos().select_related("loja")
                    .filter(loja=loja, anonimizado_em__isnull=True, fiado__isnull=False).distinct())
    for c in clientes:
        s = situacao(c, hoje)
        if s["saldo_centavos"] <= 0 or not s["vencimento"] or s["vencimento"] > hoje:
            continue
        if c.fiado_cobrado_em and (hoje - c.fiado_cobrado_em).days < INTERVALO_COBRANCA_DIAS:
            continue
        try:
            cobrar(c, manual=False)
            n += 1
        except ErroNegocio:
            continue  # sem telefone ou WhatsApp desconectado
    return n
