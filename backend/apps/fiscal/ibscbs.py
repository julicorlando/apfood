"""IBS e CBS (reforma tributária) nos dados enviados à Focus NFe.

O que vai na nota depende do regime (NT 2025.002 e NT 2026.005):
  • Simples (CRT 1), tudo no DAS  → atividade do item + IBS/CBS pela alíquota efetiva do Simples;
  • Simples com regime regular    → igual ao regime normal + marca do regime de apuração;
  • Excesso de sublimite (CRT 2)  → IBS pelo regime normal; CBS zerada no grupo normal e informada pelo Simples;
  • Regime normal (CRT 3)         → alíquotas cheias com a redução do cClassTrib;
  • MEI (CRT 4)                   → não informa.
Prazos: regime normal desde 03/08/2026; Simples a partir de 01/03/2027 (Ato Conjunto RFB/CGIBS 7/2026).
Nomes dos campos: campos.focusnfe.com.br/nfe. Alíquotas do IBS: 2026 = 0,1% (UF); 2027 e 2028 = 0,05% UF + 0,05% município.

⚠ O enquadramento (cClassTrib, redução, atividade, alíquota efetiva) é do contador. Falta de dado NÃO segura a venda:
a nota sai como antes, sem o grupo, e a tela Fiscal mostra a pendência.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from apfood_core.enums import RegimeTributario as R

D = Decimal
INICIO_SIMPLES = date(2027, 1, 1)  # a partilha do DAS só tem IBS/CBS a partir daqui
OBRIGATORIO_SIMPLES = date(2027, 3, 1)


def _dois(v: Decimal) -> Decimal:
    return v.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def aliquotas_ibs(ano: int) -> tuple[Decimal, Decimal] | None:
    """(UF, município) em %. None = ano sem alíquota definida aqui."""
    if ano <= 2026:
        return D("0.1"), D("0")
    if ano <= 2028:
        return D("0.05"), D("0.05")
    return None


def aliquota_cbs(cfg, ano: int) -> Decimal | None:
    return D("0.9") if ano <= 2026 else cfg.cbs_aliquota


def modo(cfg) -> tuple[bool, bool]:
    """(usa o grupo do regime regular, usa o grupo do Simples)."""
    if cfg.regime_tributario == R.MEI:
        return False, False
    if cfg.regime_tributario == R.NORMAL or cfg.simples_regime_regular:
        return True, False
    return cfg.regime_tributario == R.SIMPLES_EXCESSO, True


def pendencias(cfg, dia: date) -> list[str]:
    """O que falta para informar IBS/CBS neste dia ([] = pronto ou não se aplica)."""
    if not cfg.ibs_cbs_ativo or cfg.regime_tributario == R.MEI:
        return []
    regular, simples = modo(cfg)
    if (simples or cfg.regime_tributario != R.NORMAL) and dia < INICIO_SIMPLES:
        return []
    faltam = []
    if regular:
        if aliquotas_ibs(dia.year) is None:
            faltam.append(f"alíquota do IBS de {dia.year} ainda não cadastrada no sistema")
        if not simples and aliquota_cbs(cfg, dia.year) is None:
            faltam.append(f"informe a alíquota da CBS de {dia.year}")
    if simples:
        if cfg.regime_tributario == R.SIMPLES_NACIONAL and cfg.simples_ibs_aliquota is None:
            faltam.append("informe a alíquota efetiva do IBS no Simples")
        if cfg.simples_cbs_aliquota is None:
            faltam.append("informe a alíquota efetiva da CBS no Simples")
    return faltam


def se_aplica(cfg, dia: date) -> bool:
    if not cfg.ibs_cbs_ativo or cfg.regime_tributario == R.MEI or pendencias(cfg, dia):
        return False
    return cfg.regime_tributario == R.NORMAL or dia >= INICIO_SIMPLES


def aplicar(dados: dict, itens: list[dict], cfg, dia: date) -> dict:
    """Acrescenta IBS/CBS a `dados` (saída de montar_nfce/montar_nfe). `itens` traz `cclasstrib` e `reducao`
    do produto, na mesma ordem. Os totais são a soma exata dos itens (a SEFAZ confere)."""
    if not se_aplica(cfg, dia):
        return dados
    regular, simples = modo(cfg)
    normal = cfg.regime_tributario == R.NORMAL
    uf, mun = aliquotas_ibs(dia.year) or (D(0), D(0))
    cbs = D(0) if simples else (aliquota_cbs(cfg, dia.year) or D(0))
    tot = {k: D(0) for k in ("base", "uf", "mun", "cbs", "sn_ibs", "sn_cbs")}
    for item, origem in zip(dados["items"], itens, strict=True):
        classe = origem.get("cclasstrib") or cfg.ibs_cbs_cclasstrib
        reducao = origem.get("reducao")
        if reducao is None:  # produto com código próprio e sem redução informada = alíquota cheia
            reducao = D(0) if origem.get("cclasstrib") and origem["cclasstrib"] != cfg.ibs_cbs_cclasstrib else cfg.ibs_cbs_reducao
        reducao = D(reducao)
        base = (D(item["valor_bruto"]) - D(item.get("valor_desconto", "0")) + D(item.get("valor_outras_despesas", "0")))
        item["ibs_cbs_situacao_tributaria"], item["ibs_cbs_classificacao_tributaria"] = classe[:3], classe
        if not normal:
            item["codigo_atividade_simples_nacional"] = cfg.simples_atividade
        if regular:
            fator = 1 - reducao / 100
            valores = {}
            for nome, aliq in (("ibs_uf", uf), ("ibs_mun", mun), ("cbs", cbs)):
                efetiva = (aliq * fator).quantize(D("0.0001"), rounding=ROUND_HALF_UP)
                valores[nome] = _dois(base * efetiva / 100)
                item[f"{nome}_aliquota"], item[f"{nome}_valor"] = f"{aliq:.4f}", f"{valores[nome]:.2f}"
                if reducao:
                    item[f"{nome}_percentual_reducao_aliquota"] = f"{reducao:.4f}"
                    item[f"{nome}_aliquota_efetiva"] = f"{efetiva:.4f}"
            item["ibs_cbs_base_calculo"] = f"{base:.2f}"
            item["ibs_valor_total"] = f"{valores['ibs_uf'] + valores['ibs_mun']:.2f}"
            tot["base"] += base
            tot["uf"] += valores["ibs_uf"]
            tot["mun"] += valores["ibs_mun"]
            tot["cbs"] += valores["cbs"]
        if simples:
            if cfg.regime_tributario == R.SIMPLES_NACIONAL:
                v = _dois(base * cfg.simples_ibs_aliquota / 100)
                item["ibs_aliquota_simples_nacional"] = f"{cfg.simples_ibs_aliquota:.4f}"
                item["ibs_valor_simples_nacional"] = f"{v:.2f}"
                tot["sn_ibs"] += v
            v = _dois(base * cfg.simples_cbs_aliquota / 100)
            item["cbs_aliquota_simples_nacional"] = f"{cfg.simples_cbs_aliquota:.4f}"
            item["cbs_valor_simples_nacional"] = f"{v:.2f}"
            tot["sn_cbs"] += v
    if regular:
        dados.update(ibs_cbs_base_calculo=f"{tot['base']:.2f}", ibs_uf_valor_total=f"{tot['uf']:.2f}",
                     ibs_mun_valor_total=f"{tot['mun']:.2f}", ibs_valor_total=f"{tot['uf'] + tot['mun']:.2f}",
                     cbs_valor_total=f"{tot['cbs']:.2f}")
    if simples:
        dados.update(ibs_valor_total_simples_nacional=f"{tot['sn_ibs']:.2f}",
                     cbs_valor_total_simples_nacional=f"{tot['sn_cbs']:.2f}")
    if not normal and cfg.simples_regime_regular:
        dados["regime_apuracao_ibs_cbs_emitente"] = "1"
    return dados
