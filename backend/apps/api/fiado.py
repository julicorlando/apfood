"""Fiado no painel. Todos da loja consultam, vendem e recebem; liberar, abater e ver a lista completa é do gerente."""

from apfood_core.enums import FormaPagamento
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.clientes import fiado
from apps.clientes.models import Cliente
from apps.core.api import UsuarioLiberado, loja_da_requisicao


class ReceberIn(serializers.Serializer):
    id = serializers.UUIDField(required=False)
    valor_centavos = serializers.IntegerField(min_value=1)
    forma = serializers.ChoiceField([(f.value, f.rotulo) for f in FormaPagamento if f in fiado.FORMAS_RECEBIMENTO])
    observacao = serializers.CharField(required=False, allow_blank=True, default="", max_length=255)


class AbaterIn(serializers.Serializer):
    valor_centavos = serializers.IntegerField(min_value=1)
    motivo = serializers.CharField(max_length=255)


class ConfigIn(serializers.Serializer):
    liberado = serializers.BooleanField()
    limite_centavos = serializers.IntegerField(min_value=0, max_value=100_000_000)


class PixIn(serializers.Serializer):
    valor_centavos = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class FiadoView(APIView):
    """GET ?busca=: procura o cliente (PDV). Sem busca: a caderneta toda (gerente+)."""

    permission_classes = [UsuarioLiberado]

    def get(self, request):
        loja = loja_da_requisicao(request)
        busca = (request.query_params.get("busca") or "").strip()
        if not busca and not request.user.eh_gerente:
            raise PermissionDenied("requer gerente")
        clientes = fiado.listar(loja, busca=busca)
        return Response({"ativo": loja.fiado_ativo, "prazo_dias": loja.fiado_prazo_dias, "clientes": clientes,
                         "total_centavos": sum(max(0, c["saldo_centavos"]) for c in clientes),
                         "vencido_centavos": sum(c["vencido_centavos"] for c in clientes)})


class _Cliente(APIView):
    permission_classes = [UsuarioLiberado]

    def cliente(self, request, pk):
        return get_object_or_404(Cliente.objects.ativos().select_related("loja"), pk=pk, loja=loja_da_requisicao(request))

    def entrada(self, cls, request):
        e = cls(data=request.data)
        e.is_valid(raise_exception=True)
        return e.validated_data

    def extrato(self, c):
        c.refresh_from_db()
        return Response({**fiado.extrato(c), "link": fiado.link(c)})


class FiadoClienteView(_Cliente):
    """GET: extrato. PUT {liberado, limite_centavos}: gerente+."""

    def get(self, request, pk):
        return self.extrato(self.cliente(request, pk))

    def put(self, request, pk):
        c = self.cliente(request, pk)
        if not request.user.eh_gerente:
            raise PermissionDenied("requer gerente")
        fiado.configurar(c, request.user, **self.entrada(ConfigIn, request))
        return self.extrato(c)


class FiadoAcaoView(_Cliente):
    """POST receber | abater | pix | cobrar."""

    def post(self, request, pk, acao):
        c = self.cliente(request, pk)
        if acao == "receber":
            d = self.entrada(ReceberIn, request)
            fiado.receber(c, request.user, valor_centavos=d["valor_centavos"], forma=FormaPagamento(d["forma"]),
                          observacao=d["observacao"], id=d.get("id"))
        elif acao == "abater":
            if not request.user.eh_gerente:
                raise PermissionDenied("requer gerente")
            fiado.abater(c, request.user, **self.entrada(AbaterIn, request))
        elif acao == "pix":
            x = fiado.gerar_pix(c, valor_centavos=self.entrada(PixIn, request).get("valor_centavos"))
            return Response({"valor_centavos": x.valor_centavos, **x.dados_externos}, status=201)
        elif acao == "cobrar":
            fiado.cobrar(c)
        else:
            return Response({"detail": "ação inválida"}, status=404)
        return self.extrato(c)
