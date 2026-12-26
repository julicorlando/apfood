"""Pedido em grupo, venda por quilo, "Peça também", previsão de produção e convite do Google."""

from datetime import timedelta
from decimal import Decimal

import pytest
from apfood_core.enums import CanalVenda, FormaPagamento, StatusPedido, TipoAtendimento
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.cardapio.models import Produto
from apps.core.excecoes import ErroNegocio
from apps.core.testes import quitar
from apps.integracoes.tests.test_integracoes import integracao, provedor  # noqa: F401
from apps.pedidos import grupos
from apps.pedidos import services as ps
from apps.pedidos.models import Pagamento, PedidoGrupo


@pytest.fixture(autouse=True)
def _cache():
    cache.clear()


def api(u=None):
    c = APIClient()
    if u:
        c.force_authenticate(u)
    return c


# ----------------------------------------------------------------------------- grupo
def lata(cardapio, qtd=1, obs=""):
    return {"produto_id": str(cardapio["lata"].id), "quantidade": qtd, "observacao": obs}


def x_burger(cardapio):
    return {"produto_id": str(cardapio["x"].id), "quantidade": 1, "adicionais": [{"adicional_id": str(cardapio["ao_ponto"].id)}]}


@pytest.fixture
def grupo(loja, cardapio):
    base = f"/api/publico/lojas/{loja.slug}/grupos/"
    r = api().post(base, {"nome": "Júlio"}, format="json").json()
    url = f"{base}{r['token']}/"
    beto = api().post(url, {"acao": "entrar", "nome": "Beto"}, format="json").json()["participante"]
    api().post(url, {"acao": "entrar", "nome": "Caio"}, format="json")
    api().post(url, {"acao": "itens", "eu": r["participante"], "itens": [x_burger(cardapio)], "pronto": True}, format="json")
    api().post(url, {"acao": "itens", "eu": beto, "itens": [lata(cardapio, 2, "gelada")], "pronto": True}, format="json")
    return url, r["participante"], beto


FECHAR = {"nome_cliente": "Júlio", "telefone_cliente": "81999990000", "tipo_atendimento": "ENTREGA", "forma_pagamento_prevista": "PIX",
          "endereco": {"logradouro": "Rua A", "numero": "1", "bairro": "Centro"}}


def test_grupo_vira_um_pedido_e_divide_a_entrega(loja, cardapio, grupo):
    url, dono, beto = grupo
    assert api().post(url + "fechar/", {**FECHAR, "eu": beto}, format="json").status_code == 400  # só o dono fecha
    d = api().post(url + "fechar/", {**FECHAR, "eu": dono}, format="json").json()
    g = PedidoGrupo.objects.get()
    partes = {p["nome"]: p["total_centavos"] for p in d["pessoas"]}
    taxa = g.pedido.taxa_entrega_centavos
    assert g.pedido.subtotal_centavos == 4400 and sum(partes.values()) == g.pedido.total_centavos
    assert partes["Caio"] == 0 and partes["Beto"] == 1400 + taxa // 2  # quem não pediu não paga entrega
    assert sorted(i.observacao for i in g.pedido.itens.all()) == ["Para Beto: gelada", "Para Júlio"]
    assert api().post(url + "fechar/", {**FECHAR, "eu": dono}, format="json").status_code == 400  # não duplica
    assert api().post(url, {"acao": "itens", "eu": beto, "itens": []}, format="json").status_code == 400


def test_grupo_nao_mostra_dados_de_quem_criou(loja, cardapio, grupo):
    url, dono, beto = grupo
    api().post(url + "fechar/", {**FECHAR, "eu": dono}, format="json")
    for q in ("", f"?eu={beto}"):
        texto = api().get(url + q).content.decode()
        assert "81999990000" not in texto and "Rua A" not in texto and dono not in texto and "/pedido/" not in texto
    assert "/pedido/" in api().get(f"{url}?eu={dono}").content.decode()


def test_cada_um_paga_a_sua_parte(loja, cardapio, grupo, provedor, operador):  # noqa: F811
    url, dono, beto = grupo
    integracao(loja, "PAGAMENTO", "mercadopago", {"access_token": "x"})
    n = iter(range(500, 600))
    provedor.rotas[("POST", "/v1/payments")] = lambda _r: (201, {"id": next(n), "status": "pending", "point_of_interaction": {
        "transaction_data": {"qr_code": "000201", "qr_code_base64": "", "ticket_url": ""}}})
    assert api().post(url, {"acao": "pix", "eu": beto}, format="json").status_code == 400  # antes de enviar
    api().post(url + "fechar/", {**FECHAR, "eu": dono}, format="json")
    a = api().post(url, {"acao": "pix", "eu": dono}, format="json").json()["pix"]
    b = api().post(url, {"acao": "pix", "eu": beto}, format="json").json()["pix"]
    ped = PedidoGrupo.objects.get().pedido
    assert a["valor_centavos"] + b["valor_centavos"] == ped.total_centavos
    assert ped.pagamentos.count() == 2  # um Pix não apaga o do outro, e a forma "prevista" saiu
    pg_b = ped.pagamentos.get(dados_externos__pagador="Beto")
    ps.confirmar_pagamento_online(pg_b, valor_centavos=pg_b.valor_centavos)
    pagos = {p["nome"]: p["pago"] for p in api().get(url).json()["pessoas"]}
    assert pagos == {"Júlio": False, "Beto": True, "Caio": False}
    from apps.caixa import services as caixa

    caixa.abrir_turno(operador, loja, 0)
    ps.registrar_pagamento(usuario=operador, pedido=ped, forma=FormaPagamento.DINHEIRO, valor_centavos=100)
    assert Pagamento.objects.filter(status="PENDENTE").count() == 1  # receber no caixa não derruba o QR do Júlio


def test_grupo_expirado_cheio_e_nome_repetido(loja, cardapio, grupo):
    url, _, beto = grupo
    assert api().post(url, {"acao": "entrar", "nome": "beto"}, format="json").status_code == 400
    PedidoGrupo.objects.update(expira_em=timezone.now() - timedelta(minutes=1))
    assert api().get(url).json()["status"] == "ENCERRADO"
    assert api().post(url, {"acao": "itens", "eu": beto, "itens": []}, format="json").status_code == 400


def test_pagina_do_grupo(loja, cardapio, grupo):
    from django.test import Client

    token = PedidoGrupo.objects.get().token
    assert token in Client().get(f"/{loja.slug}/grupo/{token}/").content.decode()
    assert Client().get(f"/{loja.slug}/grupo/nao-existe/").status_code == 404


def test_dividir_nao_perde_centavo():
    assert grupos.dividir(1000, 3) == [334, 333, 333] and sum(grupos.dividir(701, 4)) == 701


# ----------------------------------------------------------------------------- por quilo
@pytest.fixture
def quilo(loja, cardapio):
    return Produto.objects.create(loja=loja, categoria=cardapio["x"].categoria, nome="Self-service", preco_centavos=6990, unidade="KG",
                                  vendido_por_peso=True, controla_estoque=True, estoque_atual=Decimal("10"), custo_centavos=2000)


def pesar(loja, quilo, u, gramas=432):
    return ps.criar_pedido(loja, ps.PedidoIn(CanalVenda.BALCAO, TipoAtendimento.CONSUMO_LOCAL,
                                             [ps.ItemIn(str(quilo.id), 1, peso_gramas=gramas)]), u)


def test_venda_por_quilo(loja, quilo, gerente):
    p = pesar(loja, quilo, gerente)
    item = p.itens.get()
    assert p.total_centavos == 3020 and item.nome_variacao == "0,432 kg"  # 69,90 × 0,432 = 30,1968
    quitar(p)
    ps.concluir(p, gerente)
    quilo.refresh_from_db()
    assert quilo.estoque_atual == Decimal("9.568")
    r = api(gerente).get("/api/relatorios/cmv/").json()
    assert r["custo_centavos"] == 864
    from apps.fiscal.services import _itens_fiscais
    from apps.integracoes.provedores.focusnfe import montar_nfce

    n = montar_nfce(itens=_itens_fiscais(p), pagamentos=[], desconto_centavos=0, outras_centavos=0, cnpj_emitente="1", data_emissao="")["items"][0]
    assert n["unidade_comercial"] == "KG" and n["quantidade_comercial"] == "0.4320" and n["valor_bruto"] == "30.20"
    assert round(Decimal(n["quantidade_comercial"]) * Decimal(n["valor_unitario_comercial"]), 2) == Decimal("30.20")


def test_quilo_so_com_balanca(loja, quilo, cardapio, gerente):
    with pytest.raises(ErroNegocio, match="informe o peso"):
        pesar(loja, quilo, gerente, None)
    with pytest.raises(ErroNegocio, match="não é vendido por quilo"):
        pesar(loja, cardapio["lata"], gerente)
    r = api().post(f"/api/publico/lojas/{loja.slug}/pedidos/", {
        "tipo_atendimento": "RETIRADA", "nome_cliente": "Ana", "telefone_cliente": "11987654321", "forma_pagamento_prevista": "PIX",
        "itens": [{"produto_id": str(quilo.id), "peso_gramas": 1}]}, format="json")
    assert r.status_code == 400 and "balcão" in str(r.json())
    nomes = [p["nome"] for c in api().get(f"/api/publico/lojas/{loja.slug}/").json()["categorias"] for p in c["produtos"]]
    assert "Self-service" not in nomes


# ----------------------------------------------------------------------------- peça também
def test_sugestoes_pelo_que_sai_junto():
    from apps.marketing.sugestoes import calcular

    pedidos = [{"x", "batata"}] * 6 + [{"x", "agua"}] * 2 + [{"pizza", "vinho"}] * 5 + [{"x"}] * 2
    r = calcular(pedidos)
    assert r["pares"]["x"] == [["batata", 0.6]] and r["pares"]["pizza"] == [["vinho", 1.0]]  # água: poucos pedidos juntos
    assert r["populares"][0] == "x" and calcular([]) == {"pares": {}, "populares": []}


def test_sugestoes_no_cardapio_respeitam_o_botao(loja, cardapio):
    url = f"/api/publico/lojas/{loja.slug}/"
    assert "sugestoes" in api().get(url).json()
    loja.sugestoes_ativas = False
    loja.save()
    assert "sugestoes" not in api().get(url).json()


# ----------------------------------------------------------------------------- previsão
def test_previsao_usa_o_mesmo_dia_da_semana(loja, cardapio, gerente):
    from apps.pedidos.models import Pedido

    hoje = timezone.localdate()

    def dia(d, qtd):
        p = ps.criar_pedido(loja, ps.PedidoIn(CanalVenda.BALCAO, TipoAtendimento.RETIRADA, [
            ps.ItemIn(str(cardapio["x"].id), qtd, adicionais=[ps.AdicionalIn(str(cardapio["ao_ponto"].id), 1)])]), gerente)
        quitar(p)
        ps.concluir(p, gerente)
        Pedido.objects.filter(pk=p.pk).update(data_referencia=d)

    alvo = hoje + timedelta(days=1)
    for semana, qtd in ((1, 10), (2, 10), (3, 10)):
        dia(alvo - timedelta(weeks=semana), qtd)
    dia(alvo - timedelta(days=9), 40)  # outro dia da semana: não entra
    r = api(gerente).get("/api/relatorios/previsao/").json()
    assert r["data"] == alvo.isoformat() and len(r["dias_usados"]) == 3 and not r["pouco_historico"]
    x = r["produtos"][0]
    assert (x["nome"], x["previsto"], x["preparar"]) == ("X-Burger", 10, 11)
    pao = next(i for i in r["insumos"] if i["nome"] == "Pão")
    assert pao["precisa"] == 11 and pao["tem"] == -20 and pao["falta"] == 11
    assert api(gerente).get(f"/api/relatorios/previsao/?data={hoje - timedelta(days=1)}").status_code == 400


def test_previsao_sem_historico_e_so_gerente(loja, gerente, operador):
    assert api(gerente).get("/api/relatorios/previsao/").json()["produtos"] == []
    assert api(operador).get("/api/relatorios/previsao/").status_code == 403


# ----------------------------------------------------------------------------- google
def test_convite_do_google_igual_para_todas_as_notas(loja, cardapio, operador, gerente):
    from apps.contas.models import Usuario
    from apps.integracoes.notificacoes import mensagem

    adm = Usuario.objects.create_user("adm", password="x", papel="ADMIN", empresa=loja.empresa)
    url = f"/api/lojas/{loja.id}/"
    for ruim in ("https://golpe.com/google.com", "http://g.page/r/x", "https://google.com.golpe.com/", "javascript:alert(1)"):
        assert api(adm).patch(url, {"google_avaliacao_url": ruim}, format="json").status_code == 400
    link = "https://g.page/r/abc/review"
    assert api(adm).patch(url, {"google_avaliacao_url": link}, format="json").status_code == 200
    vistos = []
    for nota in (1, 5):
        p = ps.criar_pedido(loja, ps.PedidoIn(CanalVenda.DELIVERY, TipoAtendimento.RETIRADA, [ps.ItemIn(str(cardapio["lata"].id), 1)],
                                              telefone_cliente="81999990000"), operador)
        rast = f"/api/publico/pedidos/{p.token_rastreio}/"
        assert api().get(rast).json()["google_avaliacao_url"] == ""  # só depois de receber
        quitar(p)
        p = ps.concluir(p, gerente)
        assert p.status == StatusPedido.CONCLUIDO
        api().post(rast, {"nota": nota}, format="json")
        vistos.append(api().get(rast).json()["google_avaliacao_url"])
        p.loja.refresh_from_db()
        assert link in mensagem(p)
    assert vistos == [link, link]
