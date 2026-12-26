from apfood_core.entrega import Zona, distancia_km, encontrar_zona
from apfood_core.enums import TipoZonaEntrega
from django.db import transaction

from apps.core.excecoes import ErroNegocio

from .models import Cliente, EnderecoCliente, ZonaEntrega, so_digitos


def calcular_taxa_entrega(loja, *, bairro: str | None = None, latitude=None, longitude=None,
                          endereco: dict | None = None):
    """Devolve (ZonaEntrega, distancia_km | None) ou lança ErroNegocio se fora da área.

    Ordem: bairro cadastrado → raio pelas coordenadas recebidas → raio pelas
    coordenadas obtidas GEOCODIFICANDO o `endereco` (integração MAPAS). Quando
    geocodifica, grava latitude/longitude no próprio dict `endereco` (vão para o pedido).
    """
    zonas_db = list(ZonaEntrega.objects.ativos().filter(loja=loja, ativa=True))
    zonas = [
        Zona(str(z.id), TipoZonaEntrega(z.tipo), z.nome, z.taxa_centavos, z.raio_max_km, z.tempo_estimado_min)
        for z in zonas_db
    ]
    distancia = None
    loja_tem_coord = loja.latitude is not None and loja.longitude is not None
    if latitude is None and longitude is None and endereco and loja_tem_coord and \
            encontrar_zona(zonas, bairro=bairro) is None and any(z.tipo == TipoZonaEntrega.RAIO_KM for z in zonas):
        from apps.integracoes.provedores.mapas import geocodificar

        if coords := geocodificar(loja, endereco):
            latitude, longitude = coords
            endereco["latitude"], endereco["longitude"] = round(coords[0], 7), round(coords[1], 7)
    if latitude is not None and longitude is not None and loja_tem_coord:
        distancia = distancia_km(float(loja.latitude), float(loja.longitude), float(latitude), float(longitude))
    achada = encontrar_zona(zonas, bairro=bairro, distancia=distancia)
    if achada is None:
        raise ErroNegocio("endereço fora da área de entrega")
    return next(z for z in zonas_db if str(z.id) == achada.id), distancia


def buscar_por_telefone(loja, telefone: str):
    """Busca exata; com 8+ dígitos também tenta pelo final (cliente sem DDD)."""
    digitos = so_digitos(telefone)
    qs = Cliente.objects.ativos().filter(loja=loja)
    exato = qs.filter(telefone=digitos).first()
    if exato or len(digitos) < 8:
        return [exato] if exato else []
    return list(qs.filter(telefone__endswith=digitos[-8:])[:10])


@transaction.atomic
def salvar_cliente_do_pedido(loja, *, nome: str, telefone: str, endereco: dict | None = None):
    """Cria/atualiza o cliente pelo telefone e guarda o endereço usado, para o
    próximo pedido por telefone já vir preenchido."""
    digitos = so_digitos(telefone)
    if len(digitos) < 10:
        return None
    cliente, _ = Cliente.objects.get_or_create(loja=loja, telefone=digitos, defaults={"nome": nome or "Cliente"})
    # quem tem fiado é cadastro conferido pela loja: um pedido com o mesmo telefone não troca o nome
    if nome and cliente.nome != nome and not cliente.fiado_token:
        cliente.nome = nome
        cliente.save(update_fields=["nome", "atualizado_em"])
    if endereco and endereco.get("logradouro"):
        chave = {k: endereco.get(k, "") or "" for k in ("logradouro", "numero", "bairro")}
        existente = cliente.enderecos.ativos().filter(**chave).first()
        if existente is None:
            tem_principal = cliente.enderecos.ativos().filter(principal=True).exists()
            EnderecoCliente.objects.create(
                cliente=cliente, principal=not tem_principal,
                cidade=endereco.get("cidade") or loja.cidade or "",
                **chave,
                **{k: endereco.get(k) or "" for k in ("complemento", "cep", "referencia")},
                latitude=endereco.get("latitude"), longitude=endereco.get("longitude"),
            )
    return cliente


def exigir_sem_divida(cliente) -> None:
    from apfood_core.dinheiro import formatar

    from .fiado import situacao

    if (saldo := situacao(cliente)["saldo_centavos"]) > 0:
        raise ErroNegocio(f"{cliente.nome} tem {formatar(saldo)} de fiado em aberto: receba ou abata antes")


@transaction.atomic
def anonimizar(cliente: Cliente) -> Cliente:
    """LGPD: apaga os dados pessoais do cliente e dos pedidos dele.

    Mantém os pedidos (números, valores) para relatórios e os documentos
    fiscais, que a lei obriga a guardar. Não tem volta.
    """
    import uuid

    from django.utils import timezone

    from apps.pedidos.models import Pedido

    if cliente.anonimizado_em:
        return cliente
    exigir_sem_divida(cliente)
    agora = timezone.now()
    cliente.nome = "Cliente anonimizado"
    # telefone é único por loja: usa um número impossível (começa com 00)
    cliente.telefone = "00" + str(uuid.uuid4().int)[:11]
    cliente.email = ""
    cliente.cpf = ""
    cliente.data_nascimento = None
    cliente.observacoes = ""
    cliente.aceita_marketing = False
    cliente.consentimento_em = None
    cliente.saldo_cashback_centavos = 0
    cliente.fiado_liberado, cliente.fiado_limite_centavos, cliente.fiado_token = False, 0, None
    cliente.anonimizado_em = agora
    cliente.save()
    for e in cliente.enderecos.all():
        e.logradouro = e.numero = e.bairro = e.cidade = "-"
        e.apelido = e.complemento = e.uf = e.cep = e.referencia = ""
        e.latitude = e.longitude = None
        e.principal = False
        e.excluido_em = agora
        e.save()
    Pedido.objects.filter(cliente=cliente).update(
        nome_cliente="", telefone_cliente="",
        entrega_logradouro="-", entrega_numero="", entrega_complemento="", entrega_bairro="",
        entrega_cep="", entrega_referencia="", entrega_latitude=None, entrega_longitude=None,
        atualizado_em=agora,
    )
    return cliente
