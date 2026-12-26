import secrets

from apfood_core.enums import (
    CanalVenda,
    FormaPagamento,
    Marketplace,
    OrigemContato,
    StatusPagamento,
    StatusPedido,
    StatusProducao,
    TipoAtendimento,
)
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import DaLoja, ModeloBase, choices, max_len


def gerar_token_rastreio() -> str:
    return secrets.token_urlsafe(12)


def gerar_codigo() -> str:
    """Código de 4 dígitos (retirada na loja / recebimento pelo cliente)."""
    import secrets

    return f"{secrets.randbelow(10000):04d}"


def hoje():
    return timezone.localdate()


class Pedido(DaLoja, ModeloBase):
    numero = models.PositiveIntegerField(
        null=True, blank=True, help_text="sequência diária atribuída pelo servidor"
    )
    data_referencia = models.DateField(default=hoje)
    codigo_local = models.CharField(
        max_length=20, blank=True, help_text="provisório quando criado offline no PDV"
    )
    canal = models.CharField(max_length=max_len(CanalVenda), choices=choices(CanalVenda))
    origem_contato = models.CharField(
        max_length=max_len(OrigemContato), choices=choices(OrigemContato), blank=True
    )
    tipo_atendimento = models.CharField(
        max_length=max_len(TipoAtendimento), choices=choices(TipoAtendimento)
    )
    status = models.CharField(
        max_length=max_len(StatusPedido), choices=choices(StatusPedido), default=StatusPedido.PENDENTE
    )
    token_rastreio = models.CharField(
        max_length=24, unique=True, default=gerar_token_rastreio, editable=False,
        help_text="link público de acompanhamento do cliente",
    )

    # Marketplace (iFood, 99Food...): id do pedido lá = idempotência da importação
    marketplace = models.CharField(max_length=max_len(Marketplace), choices=choices(Marketplace), blank=True)
    id_externo = models.CharField(max_length=80, blank=True)
    codigo_externo = models.CharField(max_length=20, blank=True, help_text="código curto exibido no app")

    # Salão: cada rodada de pedidos de uma mesa é um Pedido ligado à comanda
    comanda = models.ForeignKey(
        "salao.Comanda", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )

    # Identificação (balcão: nome/senha/mesa)
    cliente = models.ForeignKey(
        "clientes.Cliente", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )
    nome_cliente = models.CharField(max_length=120, blank=True)
    telefone_cliente = models.CharField(max_length=13, blank=True)
    mesa = models.CharField(max_length=10, blank=True)
    senha = models.CharField(max_length=10, blank=True)

    # Endereço de entrega (SNAPSHOT — não muda se o cadastro do cliente mudar)
    entrega_logradouro = models.CharField(max_length=160, blank=True)
    entrega_numero = models.CharField(max_length=20, blank=True)
    entrega_complemento = models.CharField(max_length=80, blank=True)
    entrega_bairro = models.CharField(max_length=80, blank=True)
    entrega_cidade = models.CharField(max_length=80, blank=True)
    entrega_cep = models.CharField(max_length=9, blank=True)
    entrega_referencia = models.CharField(max_length=160, blank=True)
    entrega_latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    entrega_longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    zona_entrega = models.ForeignKey(
        "clientes.ZonaEntrega", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )
    entregador = models.ForeignKey(
        "clientes.Entregador", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )
    # O entregador do app digita: o de retirada (a loja informa) ao pegar o pedido,
    # o de recebimento (o cliente informa) ao entregar.
    codigo_retirada = models.CharField(max_length=4, default=gerar_codigo, editable=False)
    codigo_entrega = models.CharField(max_length=4, default=gerar_codigo, editable=False)
    agendado_para = models.DateTimeField(null=True, blank=True, db_index=True, help_text="pedido agendado / encomenda")
    foto_entrega = models.ImageField(upload_to="entregas/%Y/%m/", blank=True,
                                     help_text="tirada pelo entregador quando o cliente não estava")
    acerto_entregador = models.ForeignKey("pedidos.AcertoEntregador", on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name="pedidos", editable=False)

    # Valores (centavos) — calculados por apfood_core.totais
    subtotal_centavos = models.PositiveIntegerField(default=0)
    taxa_entrega_centavos = models.PositiveIntegerField(default=0)
    desconto_centavos = models.PositiveIntegerField(default=0)
    acrescimo_centavos = models.PositiveIntegerField(default=0)
    total_centavos = models.PositiveIntegerField(default=0)
    troco_para_centavos = models.PositiveIntegerField(null=True, blank=True)
    cashback_usado_centavos = models.PositiveIntegerField(default=0, help_text="saldo do cliente usado como desconto")
    cashback_gerado_centavos = models.PositiveIntegerField(default=0, help_text="creditado ao cliente na conclusão")

    cupom = models.ForeignKey(
        "marketing.Cupom", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )
    cpf_nota = models.CharField("CPF/CNPJ na nota", max_length=14, blank=True)

    observacao = models.TextField(blank=True)
    motivo_cancelamento = models.CharField(max_length=255, blank=True)
    estoque_baixado = models.BooleanField(default=False, help_text="idempotência da baixa")

    # Vínculos operacionais
    turno = models.ForeignKey(
        "caixa.TurnoCaixa", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )
    atendente = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos_lancados"
    )
    dispositivo = models.ForeignKey(
        "lojas.Dispositivo", on_delete=models.SET_NULL, null=True, blank=True, related_name="pedidos"
    )

    # Linha do tempo (preenchida conforme apfood_core.pedido_status.CAMPO_TIMESTAMP)
    aceito_em = models.DateTimeField(null=True, blank=True)
    em_preparo_em = models.DateTimeField(null=True, blank=True)
    pronto_em = models.DateTimeField(null=True, blank=True)
    saiu_entrega_em = models.DateTimeField(null=True, blank=True)
    concluido_em = models.DateTimeField(null=True, blank=True)
    cancelado_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "pedidos"
        ordering = ["-criado_em"]
        indexes = [
            models.Index(fields=["loja", "status"]),
            models.Index(fields=["loja", "criado_em"]),
            models.Index(fields=["loja", "canal", "criado_em"]),
            models.Index(fields=["loja", "atualizado_em"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["loja", "data_referencia", "numero"],
                condition=Q(numero__isnull=False),
                name="pedido_numero_unico_dia",
            ),
            models.CheckConstraint(
                condition=~Q(tipo_atendimento=TipoAtendimento.ENTREGA) | ~Q(entrega_logradouro="")
                | Q(canal=CanalVenda.MARKETPLACE),  # entrega do marketplace pode vir sem endereço
                name="pedido_entrega_tem_endereco",
            ),
            models.UniqueConstraint(
                fields=["loja", "marketplace", "id_externo"],
                condition=~Q(id_externo=""),
                name="pedido_externo_unico",
            ),
        ]

    def __str__(self):
        return f"#{self.numero or self.codigo_local or str(self.id)[:8]}"


class ItemPedido(ModeloBase):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="itens")
    produto = models.ForeignKey(
        "cardapio.Produto", on_delete=models.SET_NULL, null=True, blank=True, related_name="itens_pedido"
    )
    nome_produto = models.CharField(max_length=120, help_text="snapshot")
    variacao = models.ForeignKey(
        "cardapio.ProdutoVariacao", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    nome_variacao = models.CharField(max_length=40, blank=True, help_text="snapshot")
    quantidade = models.PositiveIntegerField()
    peso_gramas = models.PositiveIntegerField(
        null=True, blank=True, help_text="venda por quilo: peso de cada unidade; o preço unitário já é o do peso")
    preco_unitario_centavos = models.PositiveIntegerField(help_text="snapshot")
    total_adicionais_centavos = models.PositiveIntegerField(default=0, help_text="por unidade")
    total_centavos = models.PositiveIntegerField(help_text="(unitário + adicionais) × quantidade")
    observacao = models.CharField(max_length=255, blank=True, help_text='"sem cebola"')
    promocao = models.CharField(max_length=80, blank=True, help_text="promoção aplicada (snapshot)")
    desconto_promocao_centavos = models.PositiveIntegerField(default=0, help_text="por unidade, já abatido do preço")

    # Produção (cozinha / KDS)
    setor = models.ForeignKey(
        "cardapio.SetorProducao", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    status_producao = models.CharField(
        max_length=max_len(StatusProducao), choices=choices(StatusProducao), default=StatusProducao.AGUARDANDO
    )
    producao_iniciada_em = models.DateTimeField(null=True, blank=True)
    pronto_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "itens_pedido"
        verbose_name = "item do pedido"
        verbose_name_plural = "itens do pedido"
        ordering = ["criado_em"]
        constraints = [
            models.CheckConstraint(condition=Q(quantidade__gt=0), name="item_quantidade_positiva")
        ]

    def __str__(self):
        return f"{self.quantidade}× {self.nome_produto}"


class ItemPedidoSabor(models.Model):
    """Sabores de um item fracionado (pizza 1/2 + 1/2). O preço do item vem
    de apfood_core.precos.preco_sabores com a regra da categoria."""

    item = models.ForeignKey(ItemPedido, on_delete=models.CASCADE, related_name="sabores")
    produto = models.ForeignKey(
        "cardapio.Produto", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    nome = models.CharField(max_length=120, help_text="snapshot")
    preco_unitario_centavos = models.PositiveIntegerField(help_text="preço do sabor no tamanho escolhido")

    class Meta:
        db_table = "itens_pedido_sabores"
        verbose_name = "sabor do item"
        verbose_name_plural = "sabores do item"


class ItemPedidoAdicional(models.Model):
    item = models.ForeignKey(ItemPedido, on_delete=models.CASCADE, related_name="adicionais")
    adicional = models.ForeignKey(
        "cardapio.Adicional", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    nome = models.CharField(max_length=80, help_text="snapshot")
    quantidade = models.PositiveSmallIntegerField(default=1)
    preco_unitario_centavos = models.PositiveIntegerField(help_text="snapshot")

    class Meta:
        db_table = "itens_pedido_adicionais"
        verbose_name = "adicional do item"
        verbose_name_plural = "adicionais do item"


class Pagamento(ModeloBase):
    """Vários pagamentos por pedido (parte Pix, parte dinheiro). No salão, o
    pagamento é da COMANDA (conta dividida = vários pagamentos)."""

    pedido = models.ForeignKey(
        Pedido, on_delete=models.CASCADE, null=True, blank=True, related_name="pagamentos"
    )
    comanda = models.ForeignKey(
        "salao.Comanda", on_delete=models.CASCADE, null=True, blank=True, related_name="pagamentos"
    )
    forma = models.CharField(max_length=max_len(FormaPagamento), choices=choices(FormaPagamento))
    status = models.CharField(
        max_length=max_len(StatusPagamento), choices=choices(StatusPagamento), default=StatusPagamento.PENDENTE
    )
    valor_centavos = models.PositiveIntegerField(help_text="valor abatido do pedido")
    valor_recebido_centavos = models.PositiveIntegerField(
        null=True, blank=True, help_text="dinheiro entregue pelo cliente"
    )
    troco_centavos = models.PositiveIntegerField(default=0)
    pago_online = models.BooleanField(default=False)
    referencia_externa = models.CharField(max_length=80, blank=True, help_text="txid Pix, NSU")
    bandeira = models.CharField(max_length=30, blank=True, help_text="Visa, Master, Elo...")
    dados_externos = models.JSONField(default=dict, blank=True, help_text="Pix: qr_code, ticket_url, expira_em")
    # Recebimento líquido (taxa da maquininha/gateway), base do fluxo de caixa
    taxa_centavos = models.PositiveIntegerField(default=0)
    previsao_recebimento = models.DateField(null=True, blank=True)
    # Turno em que o dinheiro efetivamente entrou (definido ao CONFIRMAR)
    turno = models.ForeignKey(
        "caixa.TurnoCaixa", on_delete=models.SET_NULL, null=True, blank=True, related_name="pagamentos"
    )
    recebido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    confirmado_em = models.DateTimeField(null=True, blank=True)
    # Cobrado pelo entregador no app (dinheiro fica PENDENTE até a loja receber o repasse)
    entregador = models.ForeignKey("clientes.Entregador", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="cobrancas")
    cobrado_em = models.DateTimeField(null=True, blank=True)
    repasse = models.ForeignKey("pedidos.RepasseEntregador", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="pagamentos")

    class Meta:
        db_table = "pagamentos"
        ordering = ["criado_em"]
        indexes = [models.Index(fields=["turno", "forma"])]
        constraints = [
            models.CheckConstraint(condition=Q(valor_centavos__gt=0), name="pagamento_valor_positivo"),
            models.CheckConstraint(
                condition=(Q(pedido__isnull=False) & Q(comanda__isnull=True))
                | (Q(pedido__isnull=True) & Q(comanda__isnull=False)),
                name="pagamento_de_pedido_ou_comanda",
            ),
            models.CheckConstraint(
                condition=~Q(status=StatusPagamento.CONFIRMADO) | Q(confirmado_em__isnull=False),
                name="pagamento_confirmado_tem_data",
            ),
        ]

    def __str__(self):
        return f"{self.get_forma_display()} {self.valor_centavos}"


class HistoricoStatusPedido(ModeloBase):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="historico")
    status_de = models.CharField(max_length=max_len(StatusPedido), choices=choices(StatusPedido), blank=True)
    status_para = models.CharField(max_length=max_len(StatusPedido), choices=choices(StatusPedido))
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    observacao = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "historico_status_pedido"
        ordering = ["criado_em"]
        indexes = [models.Index(fields=["pedido", "criado_em"])]


class Avaliacao(DaLoja, ModeloBase):
    """Avaliação opcional do cliente depois de receber o pedido (1 a 5 estrelas)."""

    pedido = models.OneToOneField(Pedido, on_delete=models.CASCADE, related_name="avaliacao")
    nota = models.PositiveSmallIntegerField()
    comentario = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "avaliacoes"
        ordering = ["-criado_em"]
        indexes = [models.Index(fields=["loja", "criado_em"], name="avaliacoes_loja_id_6c1b0e_idx")]


class ChamadaEntrega(DaLoja, ModeloBase):
    """"Chamar entregador": oferece o pedido a um entregador disponível por vez
    (o mais perto da loja primeiro), 30 s para cada, até 2 min no total."""

    PROCURANDO, ACEITA, SEM_RESPOSTA, CANCELADA = "PROCURANDO", "ACEITA", "SEM_RESPOSTA", "CANCELADA"
    STATUS = [(PROCURANDO, "Procurando"), (ACEITA, "Aceita"), (SEM_RESPOSTA, "Ninguém aceitou"), (CANCELADA, "Cancelada")]

    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="chamadas")
    status = models.CharField(max_length=20, choices=STATUS, default=PROCURANDO)
    expira_em = models.DateTimeField()
    entregador_atual = models.ForeignKey("clientes.Entregador", on_delete=models.SET_NULL, null=True, blank=True,
                                         related_name="+")
    oferta_ate = models.DateTimeField(null=True, blank=True)
    ofertados = models.JSONField(default=list, blank=True, help_text="ids na ordem em que receberam a oferta")
    recusados = models.JSONField(default=list, blank=True)
    juntos = models.JSONField(default=list, blank=True, help_text="outros pedidos levados na mesma viagem (ids)")
    aceita_por = models.ForeignKey("clientes.Entregador", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    aceita_em = models.DateTimeField(null=True, blank=True)
    criado_por = models.ForeignKey("contas.Usuario", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")

    class Meta:
        db_table = "chamadas_entrega"
        ordering = ["-criado_em"]
        indexes = [models.Index(fields=["status", "loja"], name="chamadas_en_status_9f3a21_idx")]


class AcertoEntregador(DaLoja, ModeloBase):
    """Pagamento da loja ao entregador pelas entregas de um período (o valor é combinado entre eles)."""

    entregador = models.ForeignKey("clientes.Entregador", on_delete=models.PROTECT, related_name="acertos")
    inicio = models.DateField()
    fim = models.DateField()
    entregas = models.PositiveIntegerField(default=0)
    ganhos_centavos = models.PositiveIntegerField(default=0, help_text="pela regra do cadastro (taxa ou valor fixo)")
    em_maos_centavos = models.PositiveIntegerField(default=0, help_text="dinheiro dos clientes que ficou com ele")
    pago_centavos = models.PositiveIntegerField(default=0)
    observacao = models.CharField(max_length=255, blank=True)
    usuario = models.ForeignKey("contas.Usuario", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    despesa = models.ForeignKey("financeiro.Despesa", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        db_table = "acertos_entregador"
        ordering = ["-criado_em"]


class RepasseEntregador(DaLoja, ModeloBase):
    """Dinheiro cobrado pelo entregador nas entregas e repassado à loja.
    O entregador informa quanto entregou; a loja informa quanto recebeu (os dois digitam)."""

    ENVIADO, CONFERIDO, DIVERGENTE = "ENVIADO", "CONFERIDO", "DIVERGENTE"
    STATUS = [(ENVIADO, "Aguardando a loja"), (CONFERIDO, "Recebido"), (DIVERGENTE, "Recebido com diferença")]

    entregador = models.ForeignKey("clientes.Entregador", on_delete=models.PROTECT, related_name="repasses")
    status = models.CharField(max_length=12, choices=STATUS, default=ENVIADO)
    esperado_centavos = models.PositiveIntegerField(default=0, help_text="soma do dinheiro cobrado nas entregas")
    informado_entregador_centavos = models.PositiveIntegerField(null=True, blank=True)
    informado_em = models.DateTimeField(null=True, blank=True)
    recebido_loja_centavos = models.PositiveIntegerField(null=True, blank=True)
    recebido_em = models.DateTimeField(null=True, blank=True)
    recebido_por = models.ForeignKey("contas.Usuario", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    turno = models.ForeignKey("caixa.TurnoCaixa", on_delete=models.SET_NULL, null=True, blank=True, related_name="repasses")
    observacao = models.CharField(max_length=255, blank=True)
    acerto = models.ForeignKey("pedidos.AcertoEntregador", on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="repasses", help_text="falta descontada neste acerto")

    class Meta:
        db_table = "repasses_entregador"
        ordering = ["-criado_em"]
        indexes = [models.Index(fields=["loja", "status"], name="repasses_loja_status_idx")]

    @property
    def diferenca_centavos(self) -> int:
        if self.recebido_loja_centavos is None:
            return 0
        return self.recebido_loja_centavos - self.esperado_centavos


def gerar_token_grupo() -> str:
    return secrets.token_urlsafe(16)


class PedidoGrupo(DaLoja, ModeloBase):
    """Pedido em grupo: um link em que cada pessoa escolhe o seu. Quem criou fecha e envia UM pedido;
    cada um paga a sua parte no Pix (ou todos pagam na entrega)."""

    ABERTO, ENVIADO, CANCELADO = "ABERTO", "ENVIADO", "CANCELADO"
    STATUS = [(ABERTO, "Escolhendo"), (ENVIADO, "Enviado"), (CANCELADO, "Cancelado")]

    token = models.CharField(max_length=32, unique=True, default=gerar_token_grupo, editable=False)
    status = models.CharField(max_length=10, choices=STATUS, default=ABERTO)
    expira_em = models.DateTimeField()
    pedido = models.OneToOneField(Pedido, on_delete=models.SET_NULL, null=True, blank=True, related_name="grupo")

    class Meta:
        db_table = "pedidos_grupo"
        ordering = ["-criado_em"]


class ParticipanteGrupo(ModeloBase):
    grupo = models.ForeignKey(PedidoGrupo, on_delete=models.CASCADE, related_name="participantes")
    nome = models.CharField(max_length=40)
    token = models.CharField(max_length=32, unique=True, default=gerar_token_grupo, editable=False,
                             help_text="identifica a pessoa no aparelho dela")
    dono = models.BooleanField(default=False)
    itens = models.JSONField(default=list, blank=True)
    pronto = models.BooleanField(default=False)
    total_centavos = models.PositiveIntegerField(default=0, help_text="itens + parte da entrega, ao enviar o pedido")
    pagamento = models.ForeignKey(Pagamento, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        db_table = "participantes_grupo"
        ordering = ["criado_em"]
