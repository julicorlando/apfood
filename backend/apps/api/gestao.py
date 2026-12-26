"""Gestão pela web: lojas, empresas, usuários, integrações, fiscal e planos.

Mesmas regras do admin do Django (apfood_core.permissoes):
  • MASTER vê e altera tudo; cadastra empresas, planos e faturas;
  • ADMIN gerencia a própria empresa: lojas (até o limite), usuários, integrações;
  • GERENTE gerencia operadores das lojas dele e abre/fecha a loja para pedidos;
  • OPERADOR só lê a própria loja.
"""

from apfood_core import permissoes
from apfood_core.enums import FormaPagamento, PapelUsuario
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.contas.models import Usuario
from apps.core.api import EhAdmin, EhGerente, EscopoLojaMixin, UsuarioLiberado, loja_da_requisicao
from apps.fiscal.models import ConfiguracaoFiscal
from apps.integracoes.models import Integracao
from apps.lojas.models import Empresa, Loja
from apps.marketing.models import Campanha
from apps.plataforma.cadastro import RESERVADOS as SLUGS_RESERVADOS
from apps.plataforma.models import Fatura, Plano

LEITURA = ("GET", "HEAD", "OPTIONS")


class AdminLeMasterAltera(EhAdmin):
    """ADMIN consulta; só o MASTER cria/altera."""

    message = "Somente o MASTER pode alterar."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return request.method in LEITURA or request.user.eh_master


def _erros_django(exc: DjangoValidationError):
    return ValidationError(exc.message_dict if hasattr(exc, "message_dict") else {"detail": exc.messages})


# =============================================================================
# Lojas
# =============================================================================
class LojaGestaoSerializer(serializers.ModelSerializer):
    empresa_nome = serializers.CharField(source="empresa.nome", read_only=True)

    class Meta:
        model = Loja
        fields = "__all__"
        read_only_fields = ["id", "criado_em", "atualizado_em"]
        extra_kwargs = {"empresa": {"required": False}}

    def validate_slug(self, v):
        if v in SLUGS_RESERVADOS:
            raise serializers.ValidationError("endereço reservado pelo sistema, escolha outro")
        return v

    def validate_google_avaliacao_url(self, v):
        from urllib.parse import urlsplit

        if not v:
            return ""
        u = urlsplit(v)
        host = (u.hostname or "").lower()
        google = (host in ("g.page", "goo.gl", "maps.app.goo.gl") or host == "google.com" or host.endswith(".google.com")
                  or host.endswith(".google.com.br") or host == "google.com.br")
        if u.scheme != "https" or not google:
            raise serializers.ValidationError("cole o link do Google (Perfil da Empresa → Pedir avaliações)")
        return v

    def validate_cor_primaria(self, v):
        if v and (len(v) != 7 or not v.startswith("#")):
            raise serializers.ValidationError("use o formato #RRGGBB")
        return v

    def validate_horarios(self, v):
        if v in (None, ""):
            return {}
        if not isinstance(v, (dict, list)):
            raise serializers.ValidationError("formato de horários inválido")
        return v


class LojaViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                  mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Todos leem as lojas que podem ver; ADMIN altera e cria (até o limite do plano)."""

    serializer_class = LojaGestaoSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]  # logo

    def get_permissions(self):
        if self.request.method in LEITURA or self.action in ("pedidos_online", "totem"):
            return [UsuarioLiberado()]
        return [EhAdmin()]

    def get_queryset(self):
        return self.request.user.lojas_visiveis().select_related("empresa").order_by("nome")

    def perform_create(self, serializer):
        u = self.request.user
        if u.eh_master:
            empresa = serializer.validated_data.get("empresa")
            if empresa is None:
                raise ValidationError({"empresa": ["informe a empresa"]})
        else:
            empresa = u.empresa
        if not permissoes.pode_criar_loja(u.acesso(), str(empresa.id), empresa.lojas.count(),
                                          empresa.limite_lojas_efetivo):
            raise PermissionDenied("limite de lojas do plano atingido")
        serializer.save(empresa=empresa)

    def perform_update(self, serializer):
        if not self.request.user.eh_master:
            serializer.validated_data.pop("empresa", None)  # ninguém muda a loja de empresa
        serializer.save()

    @action(detail=True, methods=["get", "post", "delete"], url_path="totem")
    def totem(self, request, pk=None):
        """Totem de autoatendimento: GET mostra o link; POST gera outro (o anterior para); DELETE desliga. Gerente+."""
        import secrets

        if request.method != "GET" and not request.user.eh_gerente:
            raise PermissionDenied("requer gerente")
        loja = self.get_object()
        if not request.user.pode_acessar_loja(loja):
            raise PermissionDenied("loja fora do seu acesso")
        if request.method == "POST":
            loja.token_totem = secrets.token_urlsafe(18)
            loja.save(update_fields=["token_totem", "atualizado_em"])
        elif request.method == "DELETE":
            loja.token_totem = ""
            loja.save(update_fields=["token_totem", "atualizado_em"])
        url = request.build_absolute_uri(f"/{loja.slug}/totem/{loja.token_totem}/") if loja.token_totem else None
        return Response({"url": url})

    @action(detail=True, methods=["post"], url_path="pedidos-online")
    def pedidos_online(self, request, pk=None):
        """Gerente+ abre/fecha a loja para pedidos online: {"aberta": true}."""
        if not request.user.eh_gerente:
            raise PermissionDenied("requer gerente")
        loja = self.get_object()
        if not request.user.pode_acessar_loja(loja):  # MASTER não opera loja de cliente
            raise PermissionDenied("loja fora do seu acesso")
        loja.aberta_para_pedidos = bool(request.data.get("aberta"))
        loja.save(update_fields=["aberta_para_pedidos", "atualizado_em"])
        return Response(self.get_serializer(loja).data)


# =============================================================================
# Empresas
# =============================================================================
CAMPOS_DO_MASTER = ["ativa", "motivo_bloqueio", "plano", "status_assinatura", "trial_ate", "dia_vencimento",
                    "limite_lojas", "limite_usuarios", "observacoes"]


class EmpresaSerializer(serializers.ModelSerializer):
    qtd_lojas = serializers.IntegerField(source="lojas.count", read_only=True)
    plano_nome = serializers.CharField(source="plano.nome", read_only=True, default=None)

    class Meta:
        model = Empresa
        fields = "__all__"
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def get_fields(self):
        campos = super().get_fields()
        request = self.context.get("request")
        if request is not None and not request.user.eh_master:
            for nome in CAMPOS_DO_MASTER:
                if nome in campos:
                    campos[nome].read_only = True
        return campos


class EmpresaViewSet(viewsets.ModelViewSet):
    """MASTER cadastra e bloqueia; ADMIN vê e edita os dados da própria empresa."""

    serializer_class = EmpresaSerializer
    permission_classes = [EhAdmin]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_queryset(self):
        u = self.request.user
        qs = Empresa.objects.select_related("plano").order_by("nome")
        return qs if u.eh_master else qs.filter(pk=u.empresa_id)

    def create(self, request, *args, **kwargs):
        if not permissoes.pode_cadastrar_empresa(request.user.acesso()):
            raise PermissionDenied("somente o MASTER cadastra empresas")
        return super().create(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def demonstracao(self, request, pk=None):
        """MASTER: preenche a primeira loja da empresa com dados de demonstração
        (cardápio, estoque, mesas, clientes, promoções e um mês de pedidos). Roda na fila."""
        from apps.integracoes.tarefas import enfileirar

        if not request.user.eh_master:
            raise PermissionDenied("somente o MASTER")
        empresa = self.get_object()
        loja = empresa.lojas.order_by("criado_em").first()
        if loja is None:
            raise ValidationError({"detail": "a empresa não tem loja"})
        mais = bool(request.data.get("mais"))
        dias = max(1, min(int(request.data.get("dias") or (60 if mais else 30)), 180))
        enfileirar("plataforma.demonstracao", {"loja_id": str(loja.id), "dias": dias, "mais": mais},
                   chave=f"demo-{loja.id}-{'mais' if mais else 'base'}")
        return Response({"loja": loja.nome, "status": "em andamento"}, status=status.HTTP_202_ACCEPTED)

    @action(detail=False, methods=["post"])
    def onboarding(self, request):
        """MASTER cria empresa + primeira loja + usuário ADMIN de uma vez.
        {"empresa": {...}, "loja": {"nome", "slug"}, "admin": {"username", "password", "first_name", "email"}}"""
        if not permissoes.pode_cadastrar_empresa(request.user.acesso()):
            raise PermissionDenied("somente o MASTER cadastra empresas")
        d = request.data
        se = EmpresaSerializer(data=d.get("empresa") or {}, context={"request": request})
        sl = LojaGestaoSerializer(data=d.get("loja") or {})
        su = UsuarioGestaoSerializer(data={**(d.get("admin") or {}), "papel": PapelUsuario.ADMIN},
                                     context={"request": request, "onboarding": True})
        erros = {}
        for nome, ser in (("empresa", se), ("loja", sl), ("admin", su)):
            if not ser.is_valid():
                erros[nome] = ser.errors
        if erros:
            raise ValidationError(erros)
        with transaction.atomic():
            empresa = se.save()
            sl.save(empresa=empresa)
            su.save(empresa=empresa)
        return Response(EmpresaSerializer(empresa, context={"request": request}).data, status=status.HTTP_201_CREATED)


# =============================================================================
# Usuários
# =============================================================================
class UsuarioGestaoSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, allow_blank=True, min_length=6,
                                     style={"input_type": "password"})
    pin = serializers.CharField(write_only=True, required=False, allow_blank=True)
    tem_pin = serializers.SerializerMethodField()
    nome = serializers.CharField(source="__str__", read_only=True)
    empresa_nome = serializers.CharField(source="empresa.nome", read_only=True, default=None)

    class Meta:
        model = Usuario
        fields = ["id", "username", "nome", "first_name", "last_name", "email", "papel", "empresa", "empresa_nome",
                  "lojas", "is_active", "last_login", "date_joined", "password", "pin", "tem_pin"]
        read_only_fields = ["id", "last_login", "date_joined"]
        extra_kwargs = {"empresa": {"required": False, "allow_null": True}, "lojas": {"required": False}}

    def get_tem_pin(self, u):
        return bool(u.pin_hash)

    def validate_pin(self, v):
        if v and not (v.isdigit() and 4 <= len(v) <= 6):
            raise serializers.ValidationError("PIN deve ter de 4 a 6 dígitos")
        return v

    def validate(self, attrs):
        request = self.context["request"]
        eu = request.user
        alvo = self.instance
        if alvo is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": ["informe a senha"]})
        if self.context.get("onboarding"):
            return attrs  # empresa definida na view, papel ADMIN fixo
        papel = PapelUsuario(attrs.get("papel", alvo.papel if alvo else PapelUsuario.OPERADOR))
        if eu.eh_master:
            empresa = attrs.get("empresa", alvo.empresa if alvo else None)
        else:
            empresa = eu.empresa
            attrs.pop("empresa", None)
        if alvo is not None and alvo.pk == eu.pk:
            # ninguém se promove nem se desativa sozinho
            for campo in ("papel", "lojas", "is_active", "empresa"):
                attrs.pop(campo, None)
            return attrs
        empresa_id = str(empresa.id) if empresa else None
        if not permissoes.pode_gerenciar_usuario(eu.acesso(), papel, empresa_id):
            raise PermissionDenied("sem permissão para gerenciar este perfil")
        if alvo is not None and not permissoes.pode_gerenciar_usuario(
                eu.acesso(), PapelUsuario(alvo.papel), str(alvo.empresa_id) if alvo.empresa_id else None):
            raise PermissionDenied("sem permissão para alterar este usuário")
        try:
            permissoes.validar_vinculo(papel, empresa_id)
        except ValueError as exc:
            raise serializers.ValidationError({"empresa": [str(exc)]}) from exc
        lojas = attrs.get("lojas")
        if lojas:
            if any(str(l.empresa_id) != empresa_id for l in lojas):
                raise serializers.ValidationError({"lojas": ["loja de outra empresa"]})
            permitidas = set(eu.lojas_visiveis().values_list("id", flat=True))
            if any(l.id not in permitidas for l in lojas):
                raise serializers.ValidationError({"lojas": ["loja fora do seu acesso"]})
        if alvo is None and empresa is not None and not eu.eh_master:
            limite = empresa.limite_usuarios_efetivo
            if limite is not None and empresa.usuarios.filter(is_active=True).count() >= limite:
                raise PermissionDenied("limite de usuários do plano atingido")
        attrs["empresa"] = empresa
        return attrs

    def _aplicar(self, u, senha, pin):
        if senha:
            u.set_password(senha)
        if pin:
            u.definir_pin(pin)
        try:
            u.full_clean(exclude=["password"])
        except DjangoValidationError as exc:
            raise _erros_django(exc) from exc

    def create(self, dados):
        senha, pin, lojas = dados.pop("password", ""), dados.pop("pin", ""), dados.pop("lojas", None)
        u = Usuario(**dados)
        self._aplicar(u, senha, pin)
        u.save()
        if lojas is not None:
            u.lojas.set(lojas)
        return u

    def update(self, u, dados):
        senha, pin, lojas = dados.pop("password", ""), dados.pop("pin", ""), dados.pop("lojas", None)
        for k, v in dados.items():
            setattr(u, k, v)
        self._aplicar(u, senha, pin)
        u.save()
        if lojas is not None:
            u.lojas.set(lojas)
        return u


class UsuarioViewSet(viewsets.ModelViewSet):
    """Gerente+ gerencia quem está abaixo dele; excluir = desativar."""

    serializer_class = UsuarioGestaoSerializer
    permission_classes = [EhGerente]

    def get_queryset(self):
        u = self.request.user
        qs = Usuario.objects.select_related("empresa").prefetch_related("lojas").order_by("first_name", "username")
        if u.eh_master:
            if empresa := self.request.query_params.get("empresa"):
                qs = qs.filter(empresa_id=empresa)
            return qs
        visiveis = qs.filter(empresa_id=u.empresa_id, papel__in=permissoes.GERENCIA[PapelUsuario(u.papel)])
        return visiveis | qs.filter(pk=u.pk)

    def perform_destroy(self, instance):
        if instance.pk == self.request.user.pk:
            raise PermissionDenied("você não pode desativar a si mesmo")
        instance.is_active = False
        instance.save(update_fields=["is_active", "atualizado_em"])


# =============================================================================
# Integrações (credenciais cifradas, nunca devolvidas)
# =============================================================================
class IntegracaoSerializer(serializers.ModelSerializer):
    credenciais = serializers.DictField(write_only=True, required=False,
                                        help_text="segredos; ficam cifrados. Vazio = manter os atuais")
    tem_credenciais = serializers.SerializerMethodField()

    class Meta:
        model = Integracao
        exclude = ["loja", "credenciais_cifradas"]
        read_only_fields = ["id", "criado_em", "atualizado_em", "ultimo_sucesso_em", "ultimo_erro"]

    def get_tem_credenciais(self, obj):
        return bool(obj.credenciais_cifradas)

    def _salvar(self, obj, credenciais):
        if credenciais:
            obj.definir_credenciais({k: v for k, v in credenciais.items() if v not in (None, "")})
            obj.save(update_fields=["credenciais_cifradas", "atualizado_em"])
        return obj

    def create(self, dados):
        cred = dados.pop("credenciais", None)
        return self._salvar(super().create(dados), cred)

    def update(self, obj, dados):
        cred = dados.pop("credenciais", None)
        return self._salvar(super().update(obj, dados), cred)


class IntegracaoViewSet(EscopoLojaMixin, viewsets.ModelViewSet):
    queryset = Integracao.objects.all()
    serializer_class = IntegracaoSerializer
    permission_classes = [EhAdmin]
    filterset_fields = ["tipo", "ativo"]

    def perform_create(self, serializer):
        loja = self.get_loja()
        d = serializer.validated_data
        if Integracao.objects.filter(loja=loja, tipo=d["tipo"], provedor=d["provedor"]).exists():
            raise ValidationError({"provedor": ["já existe essa integração nesta loja"]})
        serializer.save(loja=loja)


# =============================================================================
# Configuração fiscal (uma por loja)
# =============================================================================
class ConfiguracaoFiscalSerializer(serializers.ModelSerializer):
    ibs_cbs_pendencias = serializers.SerializerMethodField()

    def get_ibs_cbs_pendencias(self, cfg):
        """O que falta hoje e o que vai faltar no primeiro dia obrigatório do Simples."""
        from django.utils import timezone

        from apps.fiscal import ibscbs

        dia = timezone.localdate()
        if cfg.regime_tributario != "NORMAL":
            dia = max(dia, ibscbs.OBRIGATORIO_SIMPLES)
        return ibscbs.pendencias(cfg, dia)

    class Meta:
        model = ConfiguracaoFiscal
        exclude = ["loja"]
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def validate_modelo_padrao(self, v):
        if v == "SAT":
            raise serializers.ValidationError("CF-e SAT está vedado em SP desde 01/01/2026 — use NFC-e.")
        return v


class ConfiguracaoFiscalView(APIView):
    permission_classes = [EhAdmin]

    def get(self, request):
        loja = loja_da_requisicao(request)
        cfg = ConfiguracaoFiscal.objects.filter(loja=loja).first() or ConfiguracaoFiscal(loja=loja)
        dados = ConfiguracaoFiscalSerializer(cfg).data
        if cfg._state.adding:
            dados["id"] = None
        return Response(dados)

    def put(self, request):
        loja = loja_da_requisicao(request)
        cfg = ConfiguracaoFiscal.objects.filter(loja=loja).first()
        ser = ConfiguracaoFiscalSerializer(cfg, data=request.data, partial=cfg is not None)
        ser.is_valid(raise_exception=True)
        ser.save(loja=loja)
        return Response(ser.data)


# =============================================================================
# Plataforma: planos e faturas
# =============================================================================
class PlanoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Plano
        fields = "__all__"
        read_only_fields = ["id", "criado_em", "atualizado_em"]


class PlanoViewSet(viewsets.ModelViewSet):
    """ADMIN consulta; só o MASTER altera."""

    serializer_class = PlanoSerializer
    permission_classes = [AdminLeMasterAltera]
    queryset = Plano.objects.all()

    def perform_destroy(self, instance):
        instance.ativo = False
        instance.save(update_fields=["ativo", "atualizado_em"])


class FaturaSerializer(serializers.ModelSerializer):
    empresa_nome = serializers.CharField(source="empresa.nome", read_only=True)

    class Meta:
        model = Fatura
        fields = "__all__"
        read_only_fields = ["id", "criado_em", "atualizado_em"]


class FaturaViewSet(viewsets.ModelViewSet):
    serializer_class = FaturaSerializer
    permission_classes = [AdminLeMasterAltera]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    filterset_fields = ["status", "empresa"]

    def get_queryset(self):
        u = self.request.user
        qs = Fatura.objects.select_related("empresa")
        return qs if u.eh_master else qs.filter(empresa_id=u.empresa_id)

    @action(detail=True, methods=["post"])
    def cobrar(self, request, pk=None):
        """MASTER: cria (ou recria) o link de pagamento no Mercado Pago da plataforma."""
        from apps.integracoes.provedores.base import ErroProvedor
        from apps.plataforma import cobranca

        f = self.get_object()
        if f.status != "ABERTA":
            raise ValidationError({"detail": "só fatura em aberto recebe cobrança"})
        if not cobranca.token_mp():
            raise ValidationError({"detail": "configure o Mercado Pago em Plataforma → Recebimentos"})
        try:
            cobranca.gerar_cobranca(f, forcar=True)
        except ErroProvedor as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        f.refresh_from_db()
        return Response(self.get_serializer(f).data)

    @action(detail=True, methods=["post"], url_path="marcar-paga")
    def marcar_paga(self, request, pk=None):
        """MASTER: baixa manual (recebeu por fora: transferência, dinheiro). Libera a empresa."""
        from apps.plataforma import cobranca

        forma = request.data.get("forma") or "PIX"
        if forma not in {c[0] for c in FormaPagamento.choices()}:
            raise ValidationError({"forma": ["forma inválida"]})
        f = cobranca.confirmar_fatura(self.get_object(), forma)
        return Response(self.get_serializer(f).data)


class RecebimentosView(APIView):
    """MASTER: conta do Mercado Pago que recebe as assinaturas e o resumo do que entrou.

    PUT {"token": "APP_USR-...", "metodo": "CHECKOUT"|"PIX"}: o token é conferido no
    Mercado Pago antes de salvar (cifrado). {"token": ""} remove o token salvo."""

    def get_permissions(self):
        from apps.core.permissoes_api import UsuarioLiberado

        return [UsuarioLiberado()]

    def _master(self, request):
        if not request.user.eh_master:
            raise PermissionDenied("somente o MASTER")

    def _dados(self):
        from datetime import timedelta

        from django.db.models import Count, Sum
        from django.utils import timezone

        from apps.plataforma import cobranca
        from apps.plataforma.models import ConfiguracaoPlataforma

        cfg = ConfiguracaoPlataforma.atual()
        hoje = timezone.localdate()
        inicio_mes = hoje.replace(day=1)

        def soma(qs):
            r = qs.aggregate(v=Sum("valor_centavos"), n=Count("id"))
            return {"valor_centavos": r["v"] or 0, "quantidade": r["n"]}

        abertas = Fatura.objects.filter(status="ABERTA")
        return {
            "configurado": bool(cobranca.token_mp()),
            "origem": "painel" if cfg.mp_token_cifrado else ("ambiente" if cobranca.token_mp() else ""),
            "conta": cfg.mp_conta,
            "metodo": cfg.metodo,
            "metodos": [{"valor": v, "rotulo": r} for v, r in cfg.METODOS],
            "webhook_url": cobranca.url_webhook(),
            "recebido_mes": soma(Fatura.objects.filter(status="PAGA", pago_em__date__gte=inicio_mes)),
            "recebido_30d": soma(Fatura.objects.filter(status="PAGA", pago_em__date__gte=hoje - timedelta(days=30))),
            "em_aberto": soma(abertas.filter(vencimento__gte=hoje)),
            "vencido": soma(abertas.filter(vencimento__lt=hoje)),
            "sem_link": abertas.filter(link_pagamento="").count(),
        }

    def get(self, request):
        self._master(request)
        return Response(self._dados())

    def put(self, request):
        from apps.integracoes.provedores.base import ErroProvedor
        from apps.integracoes.provedores.mercadopago import MercadoPago
        from apps.plataforma.models import ConfiguracaoPlataforma

        self._master(request)
        cfg = ConfiguracaoPlataforma.atual()
        metodo = request.data.get("metodo")
        if metodo:
            if metodo not in dict(cfg.METODOS):
                raise ValidationError({"metodo": ["opção inválida"]})
            cfg.metodo = metodo
        if "token" in request.data:
            token = (request.data.get("token") or "").strip()
            if token:
                try:
                    conta = MercadoPago(token).conta()
                except ErroProvedor as exc:
                    raise ValidationError({"token": [f"o Mercado Pago recusou o token: {exc}"]}) from exc
                cfg.definir_token(token)
                cfg.mp_conta = conta["apelido"] or conta["email"] or conta["id"]
            else:
                cfg.definir_token("")
                cfg.mp_conta = ""
        cfg.save()
        return Response(self._dados())

    def post(self, request):
        """Gera o link das faturas em aberto que ainda não têm."""
        from apps.plataforma import cobranca

        self._master(request)
        if not cobranca.token_mp():
            raise ValidationError({"detail": "configure o token do Mercado Pago primeiro"})
        gerados, falhas = 0, []
        for f in Fatura.objects.filter(status="ABERTA", link_pagamento="").select_related("empresa", "plano"):
            try:
                cobranca.gerar_cobranca(f)
                gerados += 1
            except Exception as exc:  # noqa: BLE001
                falhas.append(f"{f.empresa.nome}: {exc}")
        return Response({**self._dados(), "gerados": gerados, "falhas": falhas})


class WhatsAppView(APIView):
    """WhatsApp da loja conectado por QR Code (gerente+).

    GET  → situação (conectado?, número)
    POST {"acao": "conectar"}    → devolve o QR Code (data:image/png;base64,…) para ler no celular
    POST {"acao": "desconectar"} → desliga o número da loja"""

    def get_permissions(self):
        from apps.core.permissoes_api import UsuarioLiberado

        return [UsuarioLiberado()]

    def _loja(self, request):
        from apps.core.api import loja_da_requisicao

        loja = loja_da_requisicao(request, obrigatoria=True)
        if not request.user.eh_gerente:
            raise PermissionDenied("requer gerente")
        return loja

    def get(self, request):
        from apps.integracoes import whatsapp

        return Response(whatsapp.situacao(self._loja(request)))

    def post(self, request):
        from apps.integracoes import whatsapp
        from apps.integracoes.provedores.base import ErroProvedor
        from apps.integracoes.provedores.evolution import configurado

        loja = self._loja(request)
        if not configurado():
            raise ValidationError({"detail": "o servidor de WhatsApp não está configurado nesta instalação"})
        acao = request.data.get("acao")
        try:
            if acao == "conectar":
                return Response(whatsapp.conectar(loja))
            if acao == "desconectar":
                return Response(whatsapp.desconectar(loja))
        except ErroProvedor as exc:
            raise ValidationError({"detail": f"servidor de WhatsApp: {exc}"}) from exc
        raise ValidationError({"acao": ["use conectar ou desconectar"]})


class AssinaturaView(APIView):
    """ADMIN: situação da assinatura da própria empresa (banner do painel).
    POST {"plano": <id>} troca o plano a partir da próxima fatura."""

    permission_classes = [EhAdmin]

    def _empresa(self, request):
        if not request.user.empresa_id:
            raise ValidationError({"detail": "usuário sem empresa"})
        return Empresa.objects.select_related("plano").get(pk=request.user.empresa_id)

    def _dados(self, e):
        from django.utils import timezone

        from apps.plataforma import cobranca

        hoje = timezone.localdate()
        f = cobranca.fatura_em_aberto(e)
        planos = Plano.objects.filter(ativo=True, publico=True).order_by("ordem", "preco_mensal_centavos")
        return {
            "status": e.status_assinatura,
            "plano": str(e.plano_id) if e.plano_id else None,
            "plano_nome": e.plano.nome if e.plano_id else "",
            "trial_ate": e.trial_ate,
            "dias_de_teste": (e.trial_ate - hoje).days if e.trial_ate and e.status_assinatura == "TRIAL" else None,
            "tolerancia_dias": int(getattr(settings, "APFOOD_DIAS_TOLERANCIA", 10)),
            "fatura_aberta": FaturaSerializer(f).data | {"vencida": f.vencimento < hoje} if f else None,
            "planos": PlanoSerializer(planos, many=True).data,
        }

    def get(self, request):
        return Response(self._dados(self._empresa(request)))

    def post(self, request):
        from apps.plataforma import cobranca

        e = self._empresa(request)
        plano = Plano.objects.filter(pk=request.data.get("plano")).first() if request.data.get("plano") else None
        if plano is None:
            raise ValidationError({"plano": ["escolha um plano"]})
        try:
            cobranca.trocar_plano(e, plano)
        except DjangoValidationError as exc:
            raise _erros_django(exc) from exc
        return Response(self._dados(e))


# =============================================================================
# Rótulos das enumerações (o painel mostra os mesmos nomes do backend)
# =============================================================================
class EnumsView(APIView):
    permission_classes = [UsuarioLiberado]

    def get(self, request):
        from apfood_core import enums

        dados = {}
        for nome in dir(enums):
            cls = getattr(enums, nome)
            if isinstance(cls, type) and issubclass(cls, enums._Rotulado) and cls is not enums._Rotulado:
                dados[nome] = [{"valor": v, "rotulo": r} for v, r in cls.choices()]
        return Response(dados)


# =============================================================================
# Campanhas de WhatsApp
# =============================================================================
class CampanhaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Campanha
        exclude = ["loja"]
        read_only_fields = ["id", "criado_em", "atualizado_em", "status", "total", "enviados", "falhas",
                            "iniciada_em", "concluida_em", "criado_por"]


class CampanhaViewSet(EscopoLojaMixin, viewsets.ModelViewSet):
    queryset = Campanha.objects.all()
    serializer_class = CampanhaSerializer
    permission_classes = [EhGerente]

    def perform_update(self, serializer):
        if serializer.instance.status != "RASCUNHO":
            raise ValidationError({"detail": ["campanha já enviada não pode ser alterada"]})
        serializer.save()

    def perform_destroy(self, instance):
        if instance.status == "ENVIANDO":
            raise ValidationError({"detail": ["aguarde terminar o envio"]})
        instance.delete()

    @action(detail=True, methods=["get"])
    def previa(self, request, pk=None):
        from apps.marketing import campanhas

        c = self.get_object()
        clientes = list(campanhas.publico(c)[:500])
        return Response({"total": len(clientes), "exemplo": campanhas.texto(c, clientes[0]) if clientes else "",
                         "nomes": [x.nome for x in clientes[:10]]})

    @action(detail=True, methods=["post"])
    def enviar(self, request, pk=None):
        from apps.marketing import campanhas

        c = campanhas.iniciar(self.get_object(), request.user)
        return Response(CampanhaSerializer(c).data)


class PushView(APIView):
    """App ApFood Empresa registra o celular para receber push (pedido novo, ninguém aceitou...)."""

    permission_classes = [UsuarioLiberado]

    def post(self, request):
        from apps.integracoes import push

        push.registrar(str(request.data.get("token", "")), "empresa", usuario=request.user)
        return Response({"ok": True, "ativo": push.ativo()})


class RedeView(APIView):
    """Visão da rede (todas as lojas da empresa): GET ?inicio=&fim= — só ADMIN."""

    permission_classes = [EhAdmin]

    def get(self, request):
        from apps.api.relatorios import periodo
        from apps.lojas import rede

        inicio, fim = periodo(request)
        lojas = request.user.lojas_permitidas().order_by("nome")
        return Response({"inicio": inicio, "fim": fim, **rede.resumo(lojas, inicio, fim)})


class RedeReplicarView(APIView):
    """POST {"origem": loja_id, "destinos": [loja_id...], "somente_precos": bool} — copia cardápio/preços."""

    permission_classes = [EhAdmin]

    def post(self, request):
        from apps.lojas import rede

        lojas = {str(l.id): l for l in request.user.lojas_permitidas()}
        origem = lojas.get(str(request.data.get("origem")))
        destinos = [lojas[d] for d in request.data.get("destinos") or [] if d in lojas and d != str(getattr(origem, "id", ""))]
        if origem is None or not destinos:
            raise ValidationError({"detail": "Escolha a loja de origem e pelo menos uma loja de destino."})
        somente = bool(request.data.get("somente_precos"))
        resultado = {d.nome: rede.replicar(origem, d, somente_precos=somente) for d in destinos}
        from apps.realtime.eventos import catalogo_alterado

        for d in destinos:
            catalogo_alterado(d.id, "produtos")
        return Response({"resultado": resultado})
