import re

from apfood_core.enums import FormaPagamento, TipoZonaEntrega
from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import DaLoja, ModeloBase, ModeloSincronizavel, choices, max_len


def so_digitos(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")


class Cliente(DaLoja, ModeloSincronizavel):
    nome = models.CharField(max_length=120)
    telefone = models.CharField(max_length=13, help_text="só dígitos com DDD: 11987654321")
    email = models.EmailField(blank=True)
    cpf = models.CharField("CPF (nota fiscal)", max_length=11, blank=True)
    data_nascimento = models.DateField(null=True, blank=True)
    observacoes = models.TextField(blank=True)
    # LGPD
    aceita_marketing = models.BooleanField(default=False)
    saldo_cashback_centavos = models.PositiveIntegerField(default=0, editable=False)
    selos = models.PositiveSmallIntegerField(default=0, editable=False, help_text="cartão fidelidade")
    codigo_indicacao = models.CharField(max_length=20, blank=True, editable=False)
    indicado_por = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="indicados",
                                     editable=False)
    reconquista_enviada_em = models.DateField(null=True, blank=True, editable=False)
    aniversario_enviado_em = models.DateField(null=True, blank=True, editable=False)
    # Fiado (quem libera e define o limite é o gerente: apps.clientes.fiado)
    fiado_liberado = models.BooleanField(default=False, editable=False)
    fiado_limite_centavos = models.PositiveIntegerField(default=0, editable=False)
    fiado_token = models.CharField(max_length=32, unique=True, null=True, blank=True, editable=False,
                                   help_text="link do extrato do cliente")
    fiado_cobrado_em = models.DateField(null=True, blank=True, editable=False)
    consentimento_em = models.DateTimeField(null=True, blank=True)
    anonimizado_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "clientes"
        ordering = ["nome"]
        indexes = [models.Index(fields=["loja", "atualizado_em"])]
        constraints = [
            # busca por telefone no delivery (auto-preenchimento do endereço)
            models.UniqueConstraint(fields=["loja", "telefone"], name="cliente_telefone_unico"),
        ]

    def __str__(self):
        return f"{self.nome} ({self.telefone})"

    def save(self, *args, **kwargs):
        self.telefone = so_digitos(self.telefone)
        super().save(*args, **kwargs)


class EnderecoCliente(ModeloSincronizavel):
    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name="enderecos")
    apelido = models.CharField(max_length=30, blank=True, help_text='"Casa", "Trabalho"')
    logradouro = models.CharField(max_length=160)
    numero = models.CharField(max_length=20)
    complemento = models.CharField(max_length=80, blank=True)
    bairro = models.CharField(max_length=80)
    cidade = models.CharField(max_length=80)
    uf = models.CharField(max_length=2, blank=True)
    cep = models.CharField(max_length=9, blank=True)
    referencia = models.CharField(max_length=160, blank=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True)
    principal = models.BooleanField(default=False)

    class Meta:
        db_table = "enderecos_cliente"
        verbose_name = "endereço"
        ordering = ["-principal", "-atualizado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["cliente"],
                condition=Q(principal=True, excluido_em__isnull=True),
                name="um_endereco_principal",
            ),
        ]

    def __str__(self):
        return f"{self.logradouro}, {self.numero} — {self.bairro}"


class ZonaEntrega(DaLoja, ModeloSincronizavel):
    """Taxa por BAIRRO (match pelo nome normalizado) ou por faixa de RAIO_KM a
    partir das coordenadas da loja (a menor faixa que contém a distância)."""

    tipo = models.CharField(max_length=max_len(TipoZonaEntrega), choices=choices(TipoZonaEntrega))
    nome = models.CharField(max_length=80, help_text="nome do bairro ou rótulo da faixa")
    raio_max_km = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    taxa_centavos = models.PositiveIntegerField()
    tempo_estimado_min = models.PositiveSmallIntegerField(null=True, blank=True)
    ativa = models.BooleanField(default=True)

    class Meta:
        db_table = "zonas_entrega"
        verbose_name = "zona de entrega"
        verbose_name_plural = "zonas de entrega"
        ordering = ["tipo", "raio_max_km", "nome"]
        indexes = [models.Index(fields=["loja", "tipo", "ativa"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(tipo=TipoZonaEntrega.BAIRRO) | Q(raio_max_km__gt=0),
                name="zona_raio_exige_km",
            ),
        ]

    def __str__(self):
        return self.nome


class Entregador(DaLoja, ModeloSincronizavel):
    nome = models.CharField(max_length=80)
    telefone = models.CharField(max_length=13, blank=True)
    ativo = models.BooleanField(default=True)
    token_acesso = models.CharField(
        max_length=64, blank=True, db_index=True, editable=False,
        help_text="link do celular do entregador (/entrega/<token>/); gerar outro invalida o anterior",
    )
    # Última posição enviada pelo celular do entregador (rastreio para o cliente)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, editable=False)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, null=True, blank=True, editable=False)
    localizacao_em = models.DateTimeField(null=True, blank=True, editable=False)
    # App ApFood Entregador: entra com telefone + PIN (4 a 6 dígitos)
    pin_hash = models.CharField(max_length=128, blank=True, editable=False)
    pin_trocado = models.BooleanField(default=False, editable=False, help_text="o entregador já trocou o PIN inicial")
    online = models.BooleanField(default=False, editable=False, help_text="disponível no app")
    online_em = models.DateTimeField(null=True, blank=True, editable=False)
    # Só para a projeção de ganhos no app: o pagamento é combinado entre loja e entregador
    REMUNERACAO = [("TAXA", "Recebe a taxa de entrega"), ("FIXO", "Valor fixo por entrega"), ("NENHUM", "Não mostrar")]
    remuneracao = models.CharField(max_length=10, choices=REMUNERACAO, default="TAXA")
    valor_por_entrega_centavos = models.PositiveIntegerField(default=0)

    def definir_pin(self, pin: str, *, trocado: bool) -> None:
        from django.contrib.auth.hashers import make_password

        self.pin_hash = make_password(pin)
        self.pin_trocado = trocado

    def confere_pin(self, pin: str) -> bool:
        from django.contrib.auth.hashers import check_password

        return bool(self.pin_hash) and check_password(pin, self.pin_hash)

    def ganho(self, pedido) -> int:
        if self.remuneracao == "FIXO":
            return self.valor_por_entrega_centavos
        if self.remuneracao == "TAXA":
            return pedido.taxa_entrega_centavos
        return 0

    def gerar_link(self) -> str:
        import secrets

        self.token_acesso = secrets.token_urlsafe(24)
        self.save(update_fields=["token_acesso", "atualizado_em"])
        return self.token_acesso

    class Meta:
        db_table = "entregadores"
        verbose_name_plural = "entregadores"
        ordering = ["nome"]
        indexes = [models.Index(fields=["loja", "atualizado_em"])]

    def __str__(self):
        return self.nome


class LancamentoFiado(DaLoja, ModeloBase):
    """Caderneta do cliente. Valor sempre POSITIVO: COMPRA aumenta a dívida; RECEBIMENTO e ABATIMENTO diminuem.
    O saldo e o que está vencido são calculados dos lançamentos CONFIRMADOS (os mais antigos são pagos primeiro)."""

    COMPRA, RECEBIMENTO, ABATIMENTO = "COMPRA", "RECEBIMENTO", "ABATIMENTO"
    TIPOS = [(COMPRA, "Compra"), (RECEBIMENTO, "Pagamento"), (ABATIMENTO, "Abatimento")]
    PENDENTE, CONFIRMADO, CANCELADO = "PENDENTE", "CONFIRMADO", "CANCELADO"
    STATUS = [(PENDENTE, "Aguardando o Pix"), (CONFIRMADO, "Confirmado"), (CANCELADO, "Cancelado")]

    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name="fiado")
    tipo = models.CharField(max_length=12, choices=TIPOS)
    status = models.CharField(max_length=10, choices=STATUS, default=CONFIRMADO)
    valor_centavos = models.PositiveIntegerField()
    vencimento = models.DateField(null=True, blank=True, help_text="só nas compras")
    pagamento = models.OneToOneField("pedidos.Pagamento", on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="lancamento_fiado", help_text="a venda paga no fiado")
    forma = models.CharField(max_length=max_len(FormaPagamento), choices=choices(FormaPagamento), blank=True)
    turno = models.ForeignKey("caixa.TurnoCaixa", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    observacao = models.CharField(max_length=255, blank=True)
    referencia_externa = models.CharField(max_length=80, blank=True, db_index=True)
    dados_externos = models.JSONField(default=dict, blank=True)
    confirmado_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "lancamentos_fiado"
        ordering = ["criado_em"]
        indexes = [models.Index(fields=["loja", "cliente", "status"], name="fiado_loja_cliente_idx")]
        constraints = [models.CheckConstraint(condition=Q(valor_centavos__gt=0), name="fiado_valor_positivo")]
