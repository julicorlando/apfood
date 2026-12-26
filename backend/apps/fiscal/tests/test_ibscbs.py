"""IBS e CBS por regime. Conferência feita à mão: base 100,00."""

from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from apps.fiscal import ibscbs


def cfg(regime, **kw):
    base = dict(regime_tributario=regime, ibs_cbs_ativo=True, ibs_cbs_cclasstrib="200047", ibs_cbs_reducao=D(40), cbs_aliquota=None,
                simples_regime_regular=False, simples_atividade="01", simples_ibs_aliquota=None, simples_cbs_aliquota=None)
    return SimpleNamespace(**{**base, **kw})


def nota(*valores, **extra):
    return {"items": [{"valor_bruto": v, **extra} for v in valores]}


VAZIO = {"cclasstrib": "", "reducao": None}


def test_regime_normal_2026_com_reducao_de_restaurante():
    d = ibscbs.aplicar(nota("100.00"), [VAZIO], cfg("NORMAL"), date(2026, 12, 26))
    i = d["items"][0]
    assert (i["ibs_cbs_situacao_tributaria"], i["ibs_cbs_classificacao_tributaria"]) == ("200", "200047")
    assert (i["cbs_aliquota"], i["cbs_percentual_reducao_aliquota"], i["cbs_aliquota_efetiva"], i["cbs_valor"]) == ("0.9000", "40.0000", "0.5400", "0.54")
    assert (i["ibs_uf_valor"], i["ibs_mun_valor"], i["ibs_valor_total"]) == ("0.06", "0.00", "0.06")
    assert (d["ibs_cbs_base_calculo"], d["cbs_valor_total"], d["ibs_valor_total"]) == ("100.00", "0.54", "0.06")
    assert "codigo_atividade_simples_nacional" not in i and "cbs_valor_total_simples_nacional" not in d


def test_produto_de_revenda_com_codigo_proprio_paga_cheio():
    d = ibscbs.aplicar(nota("100.00"), [{"cclasstrib": "000001", "reducao": None}], cfg("NORMAL"), date(2026, 12, 26))
    i = d["items"][0]
    assert i["ibs_cbs_situacao_tributaria"] == "000" and i["cbs_valor"] == "0.90" and "cbs_aliquota_efetiva" not in i


def test_desconto_e_entrega_entram_na_base_e_total_e_a_soma_dos_itens():
    d = ibscbs.aplicar(nota("33.33", "33.33", "33.34", valor_desconto="1.00", valor_outras_despesas="3.00"), [VAZIO] * 3, cfg("NORMAL"), date(2026, 9, 1))
    assert d["ibs_cbs_base_calculo"] == "106.00"
    assert D(d["cbs_valor_total"]) == sum(D(i["cbs_valor"]) for i in d["items"])


def test_simples_no_das_usa_so_o_grupo_do_simples():
    c = cfg("SIMPLES_NACIONAL", simples_ibs_aliquota=D("0.0068"), simples_cbs_aliquota=D("0.6132"))
    assert ibscbs.aplicar(nota("100.00"), [VAZIO], c, date(2026, 12, 31)) == nota("100.00")  # antes de 2027 nada muda
    d = ibscbs.aplicar(nota("100.00", "50.00"), [VAZIO] * 2, c, date(2027, 3, 1))
    i = d["items"][0]
    assert i["codigo_atividade_simples_nacional"] == "01" and i["cbs_aliquota_simples_nacional"] == "0.6132"
    assert (i["ibs_valor_simples_nacional"], i["cbs_valor_simples_nacional"]) == ("0.01", "0.61")
    assert (d["ibs_valor_total_simples_nacional"], d["cbs_valor_total_simples_nacional"]) == ("0.01", "0.92")
    assert "cbs_aliquota" not in i and "ibs_cbs_base_calculo" not in d and "regime_apuracao_ibs_cbs_emitente" not in d


def test_simples_com_regime_regular_e_excesso_de_sublimite():
    d = ibscbs.aplicar(nota("100.00"), [VAZIO], cfg("SIMPLES_NACIONAL", simples_regime_regular=True, cbs_aliquota=D("8.7")), date(2027, 3, 1))
    assert d["regime_apuracao_ibs_cbs_emitente"] == "1" and d["cbs_valor_total"] == "5.22" and "cbs_valor_total_simples_nacional" not in d
    assert (d["ibs_uf_valor_total"], d["ibs_mun_valor_total"]) == ("0.03", "0.03")
    d = ibscbs.aplicar(nota("100.00"), [VAZIO], cfg("SIMPLES_EXCESSO", simples_cbs_aliquota=D("6.43")), date(2027, 3, 1))
    assert d["cbs_valor_total"] == "0.00" and d["ibs_valor_total"] == "0.06" and d["cbs_valor_total_simples_nacional"] == "6.43"
    assert "ibs_valor_simples_nacional" not in d["items"][0]


@pytest.mark.parametrize("c", [cfg("MEI"), cfg("NORMAL", ibs_cbs_ativo=False), cfg("NORMAL"), cfg("SIMPLES_NACIONAL")])
def test_desligado_mei_ou_incompleto_nao_mexe_na_nota(c):
    assert ibscbs.aplicar(nota("10.00"), [VAZIO], c, date(2027, 3, 1)) == nota("10.00")


def test_pendencias_avisam_o_que_falta():
    assert ibscbs.pendencias(cfg("NORMAL"), date(2026, 12, 26)) == []
    assert "CBS de 2027" in ibscbs.pendencias(cfg("NORMAL"), date(2027, 1, 1))[0]
    assert len(ibscbs.pendencias(cfg("SIMPLES_NACIONAL"), date(2027, 3, 1))) == 2


def test_nota_enviada_leva_os_campos(loja_fiscal, cardapio, operador, provedor):
    import json

    from apfood_core.enums import FormaPagamento

    from apps.fiscal import services as fiscal
    from apps.fiscal.models import ConfiguracaoFiscal
    from apps.pedidos import services as ps

    ConfiguracaoFiscal.objects.update(regime_tributario="NORMAL", ibs_cbs_ativo=True, cbs_aliquota=D("8.7"))
    p = venda(loja_fiscal, cardapio, operador)
    ps.registrar_pagamento(usuario=operador, pedido=p, forma=FormaPagamento.PIX, valor_centavos=1400, pago_online=True)
    provedor.rotas[("POST", "/v2/nfce")] = (201, {"status": "autorizado", "numero": "1", "chave_nfe": "NFe" + "4" * 44})
    assert fiscal.documento_da_venda(p)["tipo"] == "NFCE"
    enviado = json.loads(provedor.chamadas[-1].content)
    assert enviado["items"][0]["ibs_cbs_classificacao_tributaria"] == "200047" and enviado["ibs_cbs_base_calculo"] == "14.00"


from apps.integracoes.tests.test_integracoes import loja_fiscal, provedor, venda  # noqa: E402, F401
