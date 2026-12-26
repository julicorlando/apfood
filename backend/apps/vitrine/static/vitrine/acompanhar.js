/* ApFood — acompanhamento do pedido em tempo real (WebSocket + consulta de reserva). */
(function () {
  "use strict";
  const C = window.ApCarrinho;
  const TOKEN = JSON.parse(document.getElementById("token-pedido").textContent);
  const API = "/api/publico/pedidos/" + encodeURIComponent(TOKEN) + "/";
  const FINAIS = ["CONCLUIDO", "CANCELADO", "RECUSADO"];
  const $ = function (s) { return document.querySelector(s); };
  let ultimo = null, ws = null, tentativas = 0, timer = null;

  function el(tag, attrs, filhos) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(function ([k, v]) {
      if (v === null || v === undefined || v === false) return;
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v);
    });
    (Array.isArray(filhos) ? filhos : filhos !== undefined ? [filhos] : []).forEach(function (f) {
      if (f) e.appendChild(typeof f === "string" || typeof f === "number" ? document.createTextNode(String(f)) : f);
    });
    return e;
  }

  function hora(iso) { return iso ? new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : ""; }

  function etapas(p) {
    const entrega = p.tipo_atendimento === "ENTREGA";
    const lista = [
      { st: ["PENDENTE"], rot: "Pedido enviado", sub: "aguardando a loja confirmar", t: p.criado_em },
      { st: ["RECEBIDO"], rot: "Pedido confirmado", t: p.aceito_em },
      { st: ["EM_PREPARO", "PRONTO"], rot: p.status === "PRONTO" && !entrega ? "Pronto para retirar!" : "Em preparo" },
    ];
    if (entrega) lista.push({ st: ["SAIU_PARA_ENTREGA"], rot: "Saiu para entrega", t: p.saiu_entrega_em });
    lista.push({ st: ["CONCLUIDO"], rot: entrega ? "Entregue" : "Retirado", t: p.concluido_em });
    const ordem = lista.findIndex(function (e) { return e.st.includes(p.status); });
    return el("ol", { class: "etapas" }, lista.map(function (e, i) {
      const cls = i < ordem ? "feita" : i === ordem ? (p.status === "CONCLUIDO" ? "feita" : "atual") : "";
      return el("li", { class: cls }, [e.rot, e.t ? el("small", { text: "  " + hora(e.t) }) : null,
        i === ordem && e.sub ? el("div", {}, el("small", { text: e.sub })) : null]);
    }));
  }

  function blocoPix(p) {
    let pix = p.pix;
    if (!pix) { try { pix = JSON.parse(sessionStorage.getItem("apfood_pix_" + TOKEN) || "null"); } catch (e) { pix = null; } }
    if (!pix || p.pago || FINAIS.includes(p.status)) return null;
    const copia = el("div", { class: "copia", text: pix.qr_code || "" });
    const btn = el("button", { class: "btn", style: "justify-content:center", text: "Copiar código Pix", onclick: async function () {
      try { await navigator.clipboard.writeText(pix.qr_code); btn.textContent = "Copiado ✓"; }
      catch (e) { const r = document.createRange(); r.selectNodeContents(copia); getSelection().removeAllRanges(); getSelection().addRange(r); }
    } });
    return el("div", { class: "cartao qr" }, [el("b", { text: "Pague com Pix: " + C.reais(pix.valor_centavos) }),
      pix.qr_code_base64 ? el("img", { src: "data:image/png;base64," + pix.qr_code_base64, alt: "QR Code Pix" }) : null,
      copia, btn, el("small", { text: "Assim que o banco confirmar, o pedido aparece como pago aqui." })]);
  }

  // Entregador a caminho: mapa (OpenStreetMap) com a posição enviada pelo celular dele
  function blocoRastreio(p) {
    const r = p.rastreio;
    if (!r) return null;
    const d = 0.01;
    const bbox = [r.longitude - d, r.latitude - d, r.longitude + d, r.latitude + d].join(",");
    const mapa = el("iframe", { class: "mapa-rastreio", title: "Mapa do entregador", loading: "lazy",
      src: "https://www.openstreetmap.org/export/embed.html?bbox=" + bbox + "&layer=mapnik&marker=" + r.latitude + "," + r.longitude });
    const quando = new Date(r.atualizado_em).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    const dist = r.distancia_km !== undefined
      ? (r.distancia_km < 0.3 ? "está chegando! 🛵" : "está a " + String(r.distancia_km).replace(".", ",") + " km (~" + r.minutos + " min)") : "está a caminho 🛵";
    return el("div", { class: "cartao" }, [el("b", { text: r.entregador + " " + dist }), mapa,
      el("small", { text: "Posição de " + quando + " · atualiza sozinho" })]);
  }

  function blocoPrevisao(p) {
    const v = p.previsao;
    if (!v) return null;
    const chegada = v.tipo === "chegada";
    const titulo = v.minutos <= 2 ? (chegada ? "Chegando! 🛵" : "Quase pronto!") : (chegada ? "Chega em ~" : "Fica pronto em ~") + v.minutos + " min";
    return el("div", { class: "cartao previsao" }, [
      el("small", { text: chegada ? "Previsão de chegada" : "Previsão" }),
      el("div", { class: "previsao-min", text: titulo }),
      el("small", { class: "muted", text: "por volta das " + v.ate + (v.base === "entregador" ? " · pela posição do entregador" : " · estimativa da loja") })]);
  }

  function blocoFoto(p) {
    if (!p.foto_entrega) return null;
    return el("div", { class: "cartao" }, [el("b", { text: "📷 Foto da entrega" }),
      el("small", { class: "muted", text: "O entregador deixou o pedido e registrou esta foto." }),
      el("a", { href: p.foto_entrega, target: "_blank", rel: "noopener" }, el("img", { class: "foto-entrega", src: p.foto_entrega, alt: "Foto do pedido entregue" }))]);
  }

  function blocoRepetir(p) {
    if (p.status !== "CONCLUIDO" || !(p.repetir || []).length || !p.loja_slug) return null;
    return el("a", { class: "btn", style: "justify-content:center", href: "/" + p.loja_slug + "/?repetir=" + encodeURIComponent(TOKEN), text: "🔁 Pedir de novo" });
  }

  function blocoFidelidade(p) {
    const f = p.fidelidade;
    if (!f || !f.meta) return null;
    const selos = [];
    for (let i = 0; i < f.meta; i++) selos.push(el("span", { class: "selo-fid" + (i < f.selos ? " cheio" : ""), text: i < f.selos ? "★" : "☆" }));
    return el("div", { class: "cartao" }, [el("b", { text: "Cartão fidelidade" }), el("div", { class: "selos-fid" }, selos),
      el("small", { text: f.selos + " de " + f.meta + " selos" + (f.saldo_centavos ? " · crédito disponível: " + C.reais(f.saldo_centavos) : "") })]);
  }

  function blocoCodigo(p) {
    if (!p.codigo_entrega) return null;
    return el("div", { class: "cartao codigo-entrega" }, [
      el("small", { text: "Código de recebimento" }),
      el("div", { class: "codigo", text: p.codigo_entrega }),
      el("small", { text: (p.entregador ? p.entregador + " vai pedir" : "O entregador vai pedir") + " este código na entrega. Só informe quando receber o pedido." }),
    ]);
  }

  let avaliacaoDispensada = false;
  try { avaliacaoDispensada = localStorage.getItem("apfood_avaliar_" + TOKEN) === "nao"; } catch (e) { /* ok */ }

  function blocoAvaliacao(p) {
    if (p.avaliacao) {
      return el("div", { class: "cartao avaliacao" }, [el("b", { text: "Obrigado pela avaliação!" }),
        el("div", { class: "estrelas-lidas", text: "★".repeat(p.avaliacao.nota) + "☆".repeat(5 - p.avaliacao.nota) })]);
    }
    if (!p.pode_avaliar || avaliacaoDispensada) return null;
    let nota = 0;
    const botoes = [1, 2, 3, 4, 5].map(function (n) {
      return el("button", { type: "button", class: "estrela", "aria-label": n + " estrela" + (n > 1 ? "s" : ""), text: "☆", onclick: function () {
        nota = n;
        botoes.forEach(function (b, i) { b.textContent = i < n ? "★" : "☆"; b.classList.toggle("marcada", i < n); });
        enviar.disabled = false;
      } });
    });
    const comentario = el("textarea", { rows: 2, maxlength: 500, placeholder: "Quer contar algo? (opcional)" });
    const erro = el("p", { class: "erros" });
    const enviar = el("button", { class: "btn", type: "button", text: "Enviar avaliação", disabled: true, onclick: async function () {
      enviar.disabled = true; erro.textContent = "";
      try {
        const r = await fetch(API, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ nota: nota, comentario: comentario.value }) });
        const d = await r.json().catch(function () { return {}; });
        if (!r.ok) { erro.textContent = d.detail || "Não foi possível enviar agora."; enviar.disabled = false; return; }
        carregar();
      } catch (e) { erro.textContent = "Sem conexão. Tente de novo."; enviar.disabled = false; }
    } });
    const depois = el("button", { class: "btn secundario", type: "button", text: "Agora não", onclick: function () {
      avaliacaoDispensada = true;
      try { localStorage.setItem("apfood_avaliar_" + TOKEN, "nao"); } catch (e) { /* ok */ }
      cartao.remove();
    } });
    const cartao = el("div", { class: "cartao avaliacao" }, [
      el("b", { text: "Como foi seu pedido?" }), el("small", { text: "Opcional — ajuda a " + p.loja + " a melhorar." }),
      el("div", { class: "estrelas" }, botoes), comentario, erro,
      el("div", { class: "acoes-avaliacao" }, [depois, enviar])]);
    return cartao;
  }

  // O mesmo convite para todos os clientes, qualquer que seja a nota dada aqui (regra do Google)
  function blocoGoogle(p) {
    if (!/^https:\/\//.test(p.google_avaliacao_url || "")) return null;
    return el("div", { class: "cartao", style: "display:grid;gap:8px;text-align:center" }, [
      el("b", { text: "📍 Avalie a " + p.loja + " no Google" }),
      el("small", { text: "Sua opinião sincera ajuda quem está procurando onde pedir." }),
      el("a", { class: "btn", style: "justify-content:center", href: p.google_avaliacao_url, target: "_blank", rel: "noopener", text: "Avaliar no Google" })]);
  }

  function blocoIndicacao(p) {
    const i = p.indicacao;
    if (!i) return null;
    const texto = "Peça na " + p.loja + " com o meu código " + i.codigo + " e ganhe " + C.reais(i.desconto_centavos) + " de desconto no primeiro pedido: " + i.link;
    return el("div", { class: "cartao", style: "display:grid;gap:6px;text-align:center" }, [
      el("b", { text: "🎁 Indique e ganhe" }),
      el("small", { text: "Seu amigo ganha " + C.reais(i.desconto_centavos) + " no 1º pedido e você ganha " + C.reais(i.premio_centavos) + " de crédito quando ele receber." }),
      el("div", { class: "codigo", style: "font-size:28px;font-weight:800;letter-spacing:4px", text: i.codigo }),
      el("a", { class: "btn", style: "justify-content:center", target: "_blank", rel: "noopener",
        href: "https://wa.me/?text=" + encodeURIComponent(texto), text: "Compartilhar no WhatsApp" }),
    ]);
  }

  function render(p) {
    document.documentElement.style.setProperty("--cor", p.cor_primaria || "#e4572e");
    document.title = "Pedido #" + (p.numero || "") + " — " + p.loja;
    const cancelado = p.status === "CANCELADO" || p.status === "RECUSADO";
    const titulo = cancelado ? "Pedido cancelado" : p.status === "CONCLUIDO" ? "Pedido finalizado 🎉" : p.etapa;
    const tel = (p.whatsapp || "").replace(/\D/g, "");
    const zap = tel ? "https://wa.me/" + (tel.length <= 11 ? "55" + tel : tel) + "?text=" +
      encodeURIComponent("Olá! Sobre o meu pedido #" + (p.numero || "") + "…") : null;
    const itens = p.itens.map(function (i) {
      return el("div", { class: "item-car" }, [el("div", { class: "txt" }, [el("b", { text: i.quantidade + "x " + i.nome + (i.variacao ? " (" + i.variacao + ")" : "") }),
        (i.adicionais || []).length ? el("small", { text: i.adicionais.join(", ") }) : null,
        i.observacao ? el("small", { text: "Obs.: " + i.observacao }) : null]), el("span", { text: C.reais(i.total_centavos) })]);
    });
    const linhas = [["Subtotal", C.reais(p.subtotal_centavos)]];
    if (p.taxa_entrega_centavos) linhas.push(["Entrega", C.reais(p.taxa_entrega_centavos)]);
    if (p.desconto_centavos) linhas.push(["Desconto", "−" + C.reais(p.desconto_centavos)]);
    const FORMAS = { PIX: "Pix", DINHEIRO: "Dinheiro", CARTAO_CREDITO: "Cartão de crédito", CARTAO_DEBITO: "Cartão de débito", VOUCHER: "Vale-refeição" };
    $("#conteudo").replaceChildren(
      el("div", { class: "cartao" }, [el("small", { text: p.loja }), el("p", { class: "grande", text: titulo }),
        el("div", { text: "Pedido #" + (p.numero || "") }),
        cancelado && p.motivo_cancelamento ? el("p", { class: "erros", text: "Motivo: " + p.motivo_cancelamento }) : null,
        cancelado ? null : etapas(p)]),
      p.agendado_para && !cancelado && p.status !== "CONCLUIDO" ? el("div", { class: "cartao agendado", text: "📅 Agendado para " +
        new Date(p.agendado_para).toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "2-digit" }) + " às " +
        new Date(p.agendado_para).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) }) : null,
      p.cartao_url && !p.pago && !cancelado ? el("div", { class: "cartao", style: "display:grid;gap:8px" }, [
        el("b", { text: "Pagamento com cartão pendente" }),
        el("a", { class: "btn", style: "justify-content:center", href: p.cartao_url, text: "💳 Pagar com cartão agora" })]) : null,
      blocoPrevisao(p),
      blocoFoto(p),
      blocoAvaliacao(p),
      blocoGoogle(p),
      blocoCodigo(p),
      blocoPix(p),
      blocoRastreio(p),
      el("div", { class: "cartao" }, [el("b", { text: "Itens" })].concat(itens).concat([el("div", { class: "resumo" },
        linhas.map(function ([a, b]) { return el("div", {}, [el("span", { text: a }), el("span", { text: b })]); })
          .concat([el("div", { class: "total" }, [el("span", { text: "Total" }), el("span", { text: C.reais(p.total_centavos) })])]))])
        .concat([el("div", { style: "margin-top:8px" }, [p.pago ? el("span", { class: "ok", text: "✓ Pago" })
          : el("span", { text: "Pagamento: " + (FORMAS[p.forma_prevista] || "na entrega") + (p.troco_para_centavos ? " · troco para " + C.reais(p.troco_para_centavos) : "") })])])
        .concat(p.endereco ? [el("div", { style: "margin-top:6px" }, el("small", { text: "📍 " + p.endereco }))] : [])),
      blocoFidelidade(p),
      blocoIndicacao(p),
      el("div", { class: "cartao", style: "display:grid;gap:8px" }, [
        blocoRepetir(p),
        zap ? el("a", { class: "btn secundario", href: zap, target: "_blank", rel: "noopener", text: "Falar com a loja no WhatsApp" }) : null,
        el("a", { class: "btn secundario", href: "/" + p.loja_slug + "/", text: "Voltar ao cardápio" })]),
      el("p", { class: "status-ws", id: "status-ws" }),
    );
    indicador();
  }

  function indicador() {
    const s = $("#status-ws");
    if (s) s.textContent = ultimo && FINAIS.includes(ultimo.status) ? "" : ws && ws.readyState === 1 ? "● atualizando em tempo real" : "atualiza a cada 20 s";
  }

  async function carregar() {
    try {
      const r = await fetch(API, { headers: { Accept: "application/json" } });
      if (r.status === 404) { $("#conteudo").replaceChildren(el("div", { class: "cartao", text: "Pedido não encontrado." })); return; }
      const p = await r.json();
      const mudou = ultimo && ultimo.status !== p.status;
      ultimo = p;
      render(p);
      if (mudou && navigator.vibrate) navigator.vibrate(200);
      if (FINAIS.includes(p.status)) { clearInterval(timer); if (ws) ws.close(); }
    } catch (e) { /* sem rede: tenta de novo no próximo ciclo */ }
  }

  function conectar() {
    if (!("WebSocket" in window) || (ultimo && FINAIS.includes(ultimo.status))) return;
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/pedido/" + encodeURIComponent(TOKEN) + "/");
    ws.onopen = function () { tentativas = 0; indicador(); };
    ws.onmessage = function () { carregar(); };
    ws.onclose = function () { indicador(); if (!(ultimo && FINAIS.includes(ultimo.status))) setTimeout(conectar, Math.min(30000, 2000 * ++tentativas)); };
  }

  carregar().then(conectar);
  timer = setInterval(carregar, 20000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) carregar(); });
})();
