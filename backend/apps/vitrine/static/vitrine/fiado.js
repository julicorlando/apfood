/* ApFood — extrato do fiado para o cliente, com pagamento por Pix. */
(function () {
  "use strict";
  const C = window.ApCarrinho;
  const API = "/api/publico/fiado/" + encodeURIComponent(JSON.parse(document.getElementById("token-fiado").textContent)) + "/";
  const area = document.getElementById("conteudo");
  let pix = null, saldoAnterior = null;

  function el(tag, attrs, filhos) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (v === null || v === undefined || v === false) return;
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v);
    });
    [].concat(filhos || []).forEach(function (f) { if (f) e.append(f); });
    return e;
  }
  const data = function (iso) { return iso ? String(iso).slice(0, 10).split("-").reverse().join("/") : ""; };

  function blocoPagar(d) {
    if (d.saldo_centavos <= 0 || !d.pix_online) return null;
    if (pix) {
      const copiar = el("button", { type: "button", class: "btn", style: "justify-content:center", text: "Copiar código Pix", onclick: async function () {
        try { await navigator.clipboard.writeText(pix.qr_code); copiar.textContent = "Copiado ✓"; } catch (e) { copiar.textContent = "Selecione o código acima"; }
      } });
      return el("div", { class: "cartao qr" }, [el("b", { text: "Pix de " + C.reais(pix.valor_centavos) }),
        pix.qr_code_base64 ? el("img", { src: "data:image/png;base64," + pix.qr_code_base64, alt: "QR Code Pix" }) : null,
        el("div", { class: "copia", text: pix.qr_code }), copiar,
        el("small", { text: "Assim que o banco confirmar, o saldo muda aqui." }),
        el("button", { type: "button", class: "btn secundario", text: "Pagar outro valor", onclick: function () { pix = null; render(d); } })]);
    }
    const valor = el("input", { inputmode: "decimal", value: (d.saldo_centavos / 100).toFixed(2).replace(".", ","), "aria-label": "Valor a pagar" });
    const erros = el("p", { class: "erros", role: "alert" });
    const btn = el("button", { type: "button", class: "btn", style: "justify-content:center", text: "Gerar Pix", onclick: async function () {
      const v = C.paraCentavos(valor.value);
      if (!(v > 0) || v > d.saldo_centavos) { erros.textContent = "Digite um valor até " + C.reais(d.saldo_centavos) + "."; return; }
      btn.disabled = true; erros.textContent = "";
      try {
        const r = await fetch(API, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify({ valor_centavos: v }) });
        const x = await r.json().catch(function () { return {}; });
        if (!r.ok) throw new Error(x.detail || Object.values(x).flat()[0] || "Não foi possível gerar o Pix.");
        pix = x; render(d);
      } catch (e) { erros.textContent = e.message; btn.disabled = false; }
    } });
    return el("div", { class: "cartao" }, [el("b", { text: "Pagar com Pix" }),
      el("label", { class: "campo" }, [el("span", { text: "Valor (pode ser só uma parte)" }), valor]), btn, erros]);
  }

  function render(d) {
    const deve = d.saldo_centavos > 0;
    const tel = (d.whatsapp || "").replace(/\D/g, "");
    area.replaceChildren.apply(area, [
      el("div", { class: "cartao" }, [el("small", { text: "Olá, " + d.nome }),
        el("p", { class: "grande", text: deve ? "Em aberto: " + C.reais(d.saldo_centavos) : d.saldo_centavos < 0 ? "Você tem " + C.reais(-d.saldo_centavos) + " de crédito" : "Tudo pago. Obrigado! 🎉" }),
        d.vencido_centavos ? el("p", { class: "erros", text: C.reais(d.vencido_centavos) + " já venceram" })
          : deve && d.vencimento ? el("small", { text: "Vence em " + data(d.vencimento) }) : null]),
      blocoPagar(d),
      d.lancamentos.length ? el("div", { class: "cartao" }, [el("b", { text: "Extrato" })].concat(d.lancamentos.map(function (x) {
        const compra = x.tipo === "COMPRA";
        return el("div", { class: "item-car" }, [el("div", { class: "txt" }, [el("b", { text: x.origem || x.tipo_rotulo }),
          el("small", { text: new Date(x.em).toLocaleDateString("pt-BR") + (compra ? (x.aberto_centavos ? " · vence " + data(x.vencimento) : " · paga") : "") })]),
          el("span", { class: compra ? "" : "ok", text: (compra ? "" : "− ") + C.reais(x.valor_centavos) })]);
      }))) : null,
      tel ? el("a", { class: "btn secundario", target: "_blank", rel: "noopener", href: "https://wa.me/" + (tel.length <= 11 ? "55" + tel : tel), text: "Falar com a loja" }) : null,
    ].filter(Boolean));
  }

  async function carregar() {
    if (area.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;  // digitando o valor
    try {
      const r = await fetch(API, { headers: { Accept: "application/json" } });
      if (!r.ok) { area.replaceChildren(el("div", { class: "cartao", text: "Este link não está disponível." })); return; }
      const d = await r.json();
      if (saldoAnterior !== null && d.saldo_centavos < saldoAnterior) pix = null;
      if (d.saldo_centavos === saldoAnterior) return;
      saldoAnterior = d.saldo_centavos;
      render(d);
    } catch (e) { if (saldoAnterior === null) area.replaceChildren(el("div", { class: "cartao", text: "Sem conexão. Tente de novo em instantes." })); }
  }
  carregar();
  setInterval(function () { if (!document.hidden) carregar(); }, 10000);
})();
