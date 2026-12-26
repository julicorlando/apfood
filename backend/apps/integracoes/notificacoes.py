"""Avisos ao cliente por WhatsApp a cada etapa do pedido (se a loja tiver a
integração WHATSAPP ativa e o pedido tiver telefone)."""

from django.conf import settings
from django.utils import timezone

from apps.integracoes.tarefas import enfileirar, executor

MENSAGENS = {
    "RECEBIDO": "✅ *{loja}*: recebemos seu pedido *#{numero}*!{agendado} Acompanhe: {link}",
    "EM_PREPARO": "👨‍🍳 Seu pedido *#{numero}* está sendo preparado.",
    "PRONTO": "🍔 Seu pedido *#{numero}* está pronto{retirada}.",
    "SAIU_PARA_ENTREGA": "🛵 Seu pedido *#{numero}* saiu para entrega! Acompanhe o entregador: {link}{codigo}",
    "CONCLUIDO": "🙏 Obrigado por pedir na *{loja}*! Bom apetite.\n⭐ Se puder, conte como foi (é rapidinho): {link}",
    "CANCELADO": "❌ Seu pedido *#{numero}* foi cancelado. {motivo}",
    "RECUSADO": "❌ Não conseguimos aceitar seu pedido *#{numero}*. {motivo}",
}
CANAIS = {"ONLINE", "DELIVERY"}


def mensagem(pedido) -> str | None:
    modelo = MENSAGENS.get(pedido.status)
    if not modelo:
        return None
    link = settings.APFOOD["URL_PUBLICA"].rstrip("/") + f"/pedido/{pedido.token_rastreio}/"
    texto = modelo.format(
        loja=pedido.loja.nome, numero=pedido.numero, link=link, motivo=pedido.motivo_cancelamento,
        retirada=" para retirada" if pedido.tipo_atendimento == "RETIRADA" else "",
        agendado=f" 📅 Agendado para {timezone.localtime(pedido.agendado_para):%d/%m às %H:%M}."
        if pedido.agendado_para else "",
        codigo=f"\n🔑 Código de recebimento: *{pedido.codigo_entrega}* — informe ao entregador ao receber."
        if pedido.entregador_id else "",
    ).strip()
    if pedido.status == "CONCLUIDO" and pedido.loja.google_avaliacao_url:
        texto += f"\n📍 E ajude outras pessoas avaliando no Google: {pedido.loja.google_avaliacao_url}"
    return texto


def notificar_status(pedido) -> None:
    from apps.integracoes.models import Integracao

    if pedido.canal not in CANAIS or len(pedido.telefone_cliente) < 10:
        return
    if pedido.status == "PRONTO" and pedido.tipo_atendimento == "ENTREGA":
        return  # cliente de entrega recebe "saiu para entrega"
    integ = Integracao.ativa(pedido.loja, "WHATSAPP", "whatsapp")
    if integ is None or not (texto := mensagem(pedido)):
        return
    enfileirar("whatsapp.enviar", {"integracao_id": str(integ.id), "telefone": pedido.telefone_cliente,
                                   "mensagem": texto}, chave=f"wa-{pedido.id}-{pedido.status}")


@executor("whatsapp.enviar")
def enviar(integracao_id: str, telefone: str, mensagem: str):
    from apps.integracoes import whatsapp
    from apps.integracoes.models import Integracao

    integ = Integracao.objects.select_related("loja").get(pk=integracao_id)
    if integ.provedor != whatsapp.PROVEDOR:
        return  # integração antiga (Z-API removida): não envia
    whatsapp.enviar(integ, telefone, mensagem)
