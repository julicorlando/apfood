"""Fiado: limite, atraso, caixa, cancelamento, Pix pelo link, lembrete e permissões."""

from datetime import timedelta

import pytest
from apfood_core.enums import CanalVenda, FormaPagamento, StatusPedido, TipoAtendimento
from django.utils import timezone
from rest_framework.test import APIClient

from apps.caixa import services as caixa
from apps.clientes import fiado
from apps.clientes.models import Cliente, LancamentoFiado
from apps.core.excecoes import ErroNegocio
from apps.integracoes.models import Tarefa
from apps.integracoes.tests.test_integracoes import integracao, provedor  # noqa: F401
from apps.pedidos import services as ps

FIADO = FormaPagamento.FIADO


def api(u=None):
    c = APIClient()
    if u:
        c.force_authenticate(u)
    return c


@pytest.fixture
def ana(loja, gerente):
    loja.fiado_ativo = True
    loja.save()
    c = Cliente.objects.create(loja=loja, nome="Ana Souza", telefone="81999990000")
    return fiado.configurar(c, gerente, liberado=True, limite_centavos=3000)


def venda(loja, cardapio, u, qtd=2, tel="81999990000"):
    return ps.criar_pedido(loja, ps.PedidoIn(CanalVenda.BALCAO, TipoAtendimento.RETIRADA, [ps.ItemIn(str(cardapio["lata"].id), qtd)],
                                             nome_cliente="Ana Souza", telefone_cliente=tel), u)


def vender_fiado(loja, cardapio, u, qtd=2, **kw):
    p = venda(loja, cardapio, u, qtd)
    return p, ps.registrar_pagamento(usuario=u, pedido=p, forma=FIADO, valor_centavos=p.total_centavos, **kw)


def test_venda_fiada_quita_o_pedido_sem_mexer_no_caixa(loja, cardapio, operador, ana):
    p, pg = vender_fiado(loja, cardapio, operador)  # nem precisa de caixa aberto
    assert ps.falta_pagar(p) == 0 and pg.turno_id is None
    s = fiado.situacao(ana)
    assert s["saldo_centavos"] == 1400 and s["vencimento"] == timezone.localdate() + timedelta(days=30)
    assert ps.registrar_pagamento(usuario=operador, pedido=p, forma=FIADO, valor_centavos=1400, id=pg.id).id == pg.id
    assert LancamentoFiado.objects.count() == 1


def test_limite_atraso_e_cliente_nao_liberado(loja, cardapio, operador, ana):
    vender_fiado(loja, cardapio, operador, 4)  # 28,00 de 30,00
    with pytest.raises(ErroNegocio, match="passa do limite"):
        vender_fiado(loja, cardapio, operador, 1)
    LancamentoFiado.objects.update(vencimento=timezone.localdate() - timedelta(days=1))
    Cliente.objects.filter(pk=ana.pk).update(fiado_limite_centavos=100000)
    with pytest.raises(ErroNegocio, match="vencidos"):
        vender_fiado(loja, cardapio, operador, 1)
    outro = venda(loja, cardapio, operador, 1, "81988887777")
    with pytest.raises(ErroNegocio, match="não está liberado"):
        ps.registrar_pagamento(usuario=operador, pedido=outro, forma=FIADO, valor_centavos=700)
    loja.fiado_ativo = False
    loja.save()
    with pytest.raises(ErroNegocio, match="desligado"):
        ps.registrar_pagamento(usuario=operador, pedido=outro, forma=FIADO, valor_centavos=700)


def test_receber_entra_no_caixa_e_quita_a_mais_antiga(loja, cardapio, operador, ana):
    vender_fiado(loja, cardapio, operador, 2)
    vender_fiado(loja, cardapio, operador, 1)
    with pytest.raises(ErroNegocio, match="abra o caixa"):
        fiado.receber(ana, operador, valor_centavos=1500, forma=FormaPagamento.DINHEIRO)
    t = caixa.abrir_turno(operador, loja, 1000)
    x = fiado.receber(ana, operador, valor_centavos=1500, forma=FormaPagamento.DINHEIRO)
    assert fiado.receber(ana, operador, valor_centavos=1500, forma=FormaPagamento.DINHEIRO, id=x.id).id == x.id  # reenvio
    s = fiado.situacao(ana)
    assert s["saldo_centavos"] == 600 and list(s["abertas"].values()) == [600]
    assert caixa.esperado(t)[FormaPagamento.DINHEIRO] == 2500
    with pytest.raises(ErroNegocio, match="até"):
        fiado.receber(ana, operador, valor_centavos=601, forma=FormaPagamento.PIX)
    with pytest.raises(ErroNegocio, match="inválida"):
        fiado.receber(ana, operador, valor_centavos=100, forma=FIADO)


def test_cancelar_o_pedido_tira_da_caderneta(loja, cardapio, gerente, ana):
    p, _ = vender_fiado(loja, cardapio, gerente)
    ps.transicionar(p, StatusPedido.CANCELADO, gerente, motivo="desistiu")
    assert fiado.situacao(ana)["saldo_centavos"] == 0


def test_relatorios_contam_o_dinheiro_so_quando_entra(loja, cardapio, gerente, ana):
    vender_fiado(loja, cardapio, gerente)
    r = api(gerente).get("/api/relatorios/fluxo-caixa/").json()
    assert r["total_entradas_liquidas_centavos"] == 0
    caixa.abrir_turno(gerente, loja, 0)
    fiado.receber(ana, gerente, valor_centavos=1000, forma=FormaPagamento.PIX)
    assert api(gerente).get("/api/relatorios/fluxo-caixa/").json()["total_entradas_liquidas_centavos"] == 1000
    f = api(gerente).get("/api/relatorios/faturamento/").json()
    assert f["fiado"] == {"vendido_centavos": 1400, "recebido_centavos": 1000} and f["recebido"]["bruto_centavos"] == 1000
    cupom = " ".join(x["texto"] for x in f["linhas"])
    assert "-R$ 14,00" in cupom and "Recebido de fiado anterior" in cupom


def test_pix_pelo_link_com_webhook(loja, cardapio, operador, ana, provedor):  # noqa: F811
    vender_fiado(loja, cardapio, operador)
    integracao(loja, "PAGAMENTO", "mercadopago", {"access_token": "APP_USR-x"})
    provedor.rotas[("POST", "/v1/payments")] = (201, {"id": 77, "status": "pending", "point_of_interaction": {
        "transaction_data": {"qr_code": "000201", "qr_code_base64": "iV", "ticket_url": ""}}})
    url = f"/api/publico/fiado/{ana.fiado_token}/"
    d = api().get(url).json()
    assert d["nome"] == "Ana" and d["saldo_centavos"] == 1400 and "telefone" not in d
    assert api().post(url, {"valor_centavos": 1000}, format="json").json()["qr_code"] == "000201"
    assert api().post(url, {"valor_centavos": 9999}, format="json").status_code == 400
    x = LancamentoFiado.objects.get(tipo="RECEBIMENTO")
    assert fiado.situacao(ana)["saldo_centavos"] == 1400  # só cai quando o banco confirma
    provedor.rotas[("GET", "/v1/payments/77")] = (200, {"id": 77, "status": "approved", "external_reference": str(x.id),
                                                        "transaction_amount": 10.0})
    for acao in ("payment.updated", "payment.created"):  # repetido: não conta duas vezes
        api().post(f"/api/webhooks/mercadopago/{loja.id}/", {"action": acao, "data": {"id": 77}}, format="json")
    assert fiado.situacao(ana)["saldo_centavos"] == 400
    assert api().get("/api/publico/fiado/errado/").status_code == 404


def test_lembrete_no_vencimento_e_no_maximo_um_por_semana(loja, cardapio, operador, ana, django_capture_on_commit_callbacks):
    vender_fiado(loja, cardapio, operador)
    loja.fiado_cobranca_automatica = True
    loja.save()
    integracao(loja, "WHATSAPP", "whatsapp", {})
    dez = timezone.localtime().replace(hour=11, minute=0)

    def rodar(dias, hora=11):
        with django_capture_on_commit_callbacks(execute=True):
            return fiado.rodar(loja, (dez + timedelta(days=dias)).replace(hour=hora))

    assert rodar(29) == 0 and rodar(30, hora=21) == 0  # antes do vencimento e fora do horário
    LancamentoFiado.objects.update(vencimento=timezone.localdate())
    assert rodar(0) == 1 and rodar(0) == 0 and rodar(3) == 0 and rodar(7) == 1
    texto = Tarefa.objects.filter(tipo="whatsapp.enviar").first().payload["mensagem"]
    assert "R$ 14,00" in texto and f"/fiado/{ana.fiado_token}/" in texto


def test_permissoes_e_vazamento(loja, cardapio, operador, gerente, ana):
    vender_fiado(loja, cardapio, operador)
    url = f"/api/fiado/{ana.id}/"
    assert api(operador).get("/api/fiado/").status_code == 403
    assert api(operador).get("/api/fiado/?busca=ana").json()["clientes"][0]["disponivel_centavos"] == 1600
    assert api(operador).put(url, {"liberado": True, "limite_centavos": 999999}, format="json").status_code == 403
    assert api(operador).post(url + "abater/", {"valor_centavos": 100, "motivo": "x"}, format="json").status_code == 403
    r = api(gerente).patch(f"/api/clientes/{ana.id}/", {"fiado_limite_centavos": 999999}, format="json").json()
    assert r["fiado_limite_centavos"] == 3000 and "fiado_token" not in r
    assert api(gerente).post(url + "abater/", {"valor_centavos": 400, "motivo": "acordo"}, format="json").json()["saldo_centavos"] == 1000
    assert api(gerente).post(f"/api/clientes/{ana.id}/anonimizar/").status_code == 400  # ainda deve
    assert api(gerente).delete(f"/api/clientes/{ana.id}/").status_code == 400

    from apps.contas.models import Usuario
    from apps.lojas.models import Empresa, Loja

    e = Empresa.objects.create(nome="Outra")
    outra = Loja.objects.create(empresa=e, nome="Outra", slug="outra", fiado_ativo=True)
    u = Usuario.objects.create_user("g2", password="x", papel="GERENTE", empresa=e)
    u.lojas.set([outra])
    assert api(u).get(url).status_code == 404 and api(u).get("/api/fiado/").json()["clientes"] == []


def test_pedido_online_com_o_telefone_nao_troca_o_nome(loja, cardapio, ana):
    api().post(f"/api/publico/lojas/{loja.slug}/pedidos/", {
        "tipo_atendimento": "RETIRADA", "nome_cliente": "Outra pessoa", "telefone_cliente": "81999990000",
        "forma_pagamento_prevista": "PIX", "itens": [{"produto_id": str(cardapio["lata"].id)}]}, format="json")
    ana.refresh_from_db()
    assert ana.nome == "Ana Souza"


def test_mesa_no_fiado_precisa_escolher_o_cliente(loja, cardapio, operador, ana):
    from apps.salao import services as salao

    c = salao.abrir(loja, operador, numero="7")
    ps.criar_pedido(loja, ps.PedidoIn(CanalVenda.MESA, TipoAtendimento.CONSUMO_LOCAL, [ps.ItemIn(str(cardapio["lata"].id), 1)], comanda=c), operador)
    c.refresh_from_db()
    corpo = {"forma": "FIADO", "valor_centavos": c.total_centavos}
    assert api(operador).post(f"/api/comandas/{c.id}/pagamentos/", corpo, format="json").status_code == 400
    assert api(operador).post(f"/api/comandas/{c.id}/pagamentos/", {**corpo, "cliente_id": str(ana.id)}, format="json").status_code == 201
    assert fiado.situacao(ana)["saldo_centavos"] == c.total_centavos
