/* Peças opcionais da tela (null/undefined/false) não viram o texto "null" ao montar a página. */
(function () {
  if (typeof Element === "undefined") return;  // fora do navegador (testes)
  [Element.prototype, DocumentFragment.prototype].forEach(function (proto) {
    ["append", "prepend", "replaceChildren"].forEach(function (m) {
      const original = proto[m];
      if (!original || original.semNulos) return;
      const f = function () {
        return original.apply(this, Array.prototype.filter.call(arguments, function (x) { return x !== null && x !== undefined && x !== false; }));
      };
      f.semNulos = true;
      proto[m] = f;
    });
  });
})();
/* ApFood — regras do carrinho do cardápio digital (puras, testáveis no Node).
 * Espelham apfood_core (totais.py / precos.py). O servidor sempre recalcula:
 * aqui é só para mostrar o preço certo enquanto o cliente monta o pedido. */
(function (raiz, fabrica) {
  if (typeof module === "object" && module.exports) module.exports = fabrica();
  else raiz.ApCarrinho = fabrica();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  function reais(c) {
    const v = (c || 0) / 100;
    return "R$ " + v.toFixed(2).replace(".", ",").replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  }

  function paraCentavos(texto) {
    if (texto === null || texto === undefined || texto === "") return 0;
    let t = String(texto).replace(/[R$\s]/g, "");
    if (t.indexOf(",") >= 0) t = t.replace(/\./g, "").replace(",", ".");
    const n = Number(t);
    if (!isFinite(n) || n < 0) return NaN;
    return Math.round(n * 100);
  }

  /** Índices auxiliares a partir do JSON de /api/publico/lojas/<slug>/ */
  function indexar(cardapio) {
    const produtos = {}, categoriaDe = {};
    (cardapio.categorias || []).forEach(function (c) {
      c.produtos.forEach(function (p) { produtos[p.id] = p; categoriaDe[p.id] = c; });
    });
    return { produtos: produtos, categoriaDe: categoriaDe };
  }

  /** Preço unitário (sem adicionais) de um produto, num tamanho opcional. */
  function precoBase(produto, nomeVariacao) {
    if (nomeVariacao) {
      const v = (produto.variacoes || []).find(function (x) { return x.nome === nomeVariacao; });
      if (v) return v.preco_centavos;
    }
    return produto.preco_centavos;
  }

  /** Desconto por unidade de uma promoção (mesma regra de apfood_core/promocoes.py). */
  function descontoPromocao(promo, preco) {
    if (!promo || preco <= 0) return 0;
    let d = 0;
    if (promo.tipo === "PERCENTUAL") d = Math.round(preco * Math.min(Math.max(promo.valor, 0), 100) / 100);
    else if (promo.tipo === "VALOR") d = promo.valor;
    else if (promo.tipo === "PRECO_FIXO") d = preco - promo.valor;
    return Math.max(0, Math.min(d, preco));
  }

  /**
   * item = {produto_id, variacao_id?, sabores?: [ids, inclui o principal], adicionais: [{adicional_id, quantidade}], quantidade}
   * Devolve {unitario, adicionais_por_unidade, total}.
   */
  function precificar(idx, item) {
    const p = idx.produtos[item.produto_id];
    if (!p) return { unitario: 0, adicionais_por_unidade: 0, total: 0 };
    const variacao = item.variacao_id ? (p.variacoes || []).find(function (v) { return v.id === item.variacao_id; }) : null;
    const nomeVar = variacao ? variacao.nome : null;
    let unitario = variacao ? variacao.preco_centavos : p.preco_centavos;
    const sabores = item.sabores || [];
    if (sabores.length > 1) {
      const cat = idx.categoriaDe[p.id] || {};
      const precos = sabores.map(function (sid) { const sp = idx.produtos[sid]; return sp ? precoBase(sp, nomeVar) : 0; });
      unitario = cat.regra_preco_sabores === "MEDIA"
        ? Math.round(precos.reduce(function (a, b) { return a + b; }, 0) / precos.length)
        : Math.max.apply(null, precos);
    }
    const desconto = descontoPromocao(p.promocao, unitario);  // promoção programada (dia/horário)
    unitario -= desconto;
    if (p.por_peso) unitario = precoDoPeso(unitario, item.peso_gramas);  // até aqui era o preço do quilo
    const opcoes = {};
    (p.grupos || []).forEach(function (g) { g.opcoes.forEach(function (o) { opcoes[o.id] = o; }); });
    const ad = (item.adicionais || []).reduce(function (s, a) {
      const o = opcoes[a.adicional_id];
      return s + (o ? o.preco_centavos * (a.quantidade || 1) : 0);
    }, 0);
    const qtd = Math.max(1, item.quantidade || 1);
    return { unitario: unitario, adicionais_por_unidade: ad, total: (unitario + ad) * qtd, desconto_promocao: desconto };
  }

  // ---- venda por quilo (igual a apfood_core.precos.preco_do_peso)
  function precoDoPeso(precoQuilo, gramas) { return Math.floor((precoQuilo * (gramas || 0) + 500) / 1000); }
  function textoPeso(gramas) { return (gramas / 1000).toFixed(3).replace(".", ",") + " kg"; }

  /** "0,432" ou "0.432" (kg) → gramas. NaN = inválido. */
  function pesoParaGramas(texto) {
    const t = String(texto || "").trim().replace(",", ".");
    if (!/^\d{1,3}(\.\d{1,3})?$/.test(t)) return NaN;
    return Math.round(Number(t) * 1000);
  }

  /**
   * Resposta da balança (protocolos de caixa Toledo e Filizola: STX, 5 ou 6 números em gramas, ETX).
   * Devolve {gramas} | {erro: "instavel"|"negativo"|"sobrecarga"} | null (ainda não chegou um quadro inteiro).
   */
  function pesoDaBalanca(texto) {
    const quadros = String(texto || "").match(/\x02([^\x02\x03]*)\x03/g);
    if (!quadros) return null;
    const q = quadros[quadros.length - 1].slice(1, -1).trim();
    if (/^I+$/.test(q)) return { erro: "instavel" };
    if (/^N+$/.test(q)) return { erro: "negativo" };
    if (/^S+$/.test(q)) return { erro: "sobrecarga" };
    if (/^\d{5,6}$/.test(q)) return { gramas: parseInt(q, 10) };
    const kg = /^(\d{1,3})[.,](\d{3})$/.exec(q);  // modelos que mandam o ponto decimal
    return kg ? { gramas: Number(kg[1]) * 1000 + Number(kg[2]) } : null;
  }

  /**
   * "Peça também": até `max` produtos que costumam sair junto com o que está no carrinho.
   * `s` = {pares: {id: [[id, força]]}, populares: [id]}. Evita categoria que já está no carrinho
   * quando completa com os mais pedidos (quem pegou um lanche não precisa ver outro lanche).
   */
  function sugerir(idx, itens, s, max) {
    if (!s || !itens.length) return [];
    const tem = {}, cats = {}, pontos = {};
    itens.forEach(function (i) {
      (i.sabores || []).concat([i.produto_id]).forEach(function (id) { tem[id] = true; });
      const p = idx.produtos[i.produto_id];
      if (p && p.combo) p.combo.produtos.forEach(function (id) { tem[id] = true; });
      const c = idx.categoriaDe[i.produto_id];
      if (c) cats[c.id] = true;
    });
    const serve = function (id) {
      const p = idx.produtos[id], c = idx.categoriaDe[id];
      return p && !tem[id] && !p.esgotado && !p.por_peso && !(c && c.disponivel === false);
    };
    Object.keys(tem).forEach(function (id) {
      ((s.pares || {})[id] || []).forEach(function (par) { if (serve(par[0])) pontos[par[0]] = Math.max(pontos[par[0]] || 0, par[1]); });
    });
    const ids = Object.keys(pontos).sort(function (a, b) { return pontos[b] - pontos[a]; });
    (s.populares || []).forEach(function (id) {
      const c = idx.categoriaDe[id];
      if (ids.length < max && ids.indexOf(id) < 0 && serve(id) && c && !cats[c.id]) ids.push(id);
    });
    return ids.slice(0, max).map(function (id) { return idx.produtos[id]; });
  }

  /** Dá para pôr no carrinho com um toque (sem tamanho nem escolha obrigatória)? */
  function semEscolha(p) {
    return !(p.variacoes || []).length && !(p.grupos || []).some(function (g) { return g.min > 0; });
  }

  /** Item do carrinho no formato que o servidor recebe. */
  function paraApi(i) {
    const r = { produto_id: i.produto_id, quantidade: i.quantidade, variacao_id: i.variacao_id || null,
      sabores: i.sabores || [], adicionais: i.adicionais || [], observacao: i.observacao || "" };
    if (i.peso_gramas) r.peso_gramas = i.peso_gramas;
    return r;
  }

  /** Erros de montagem do item (mesmas regras do servidor). [] = válido. */
  function validar(idx, item) {
    const p = idx.produtos[item.produto_id];
    if (!p) return ["Produto indisponível"];
    const erros = [];
    if (p.esgotado) erros.push(p.nome + " está esgotado");
    if (p.por_peso && !(item.peso_gramas > 0)) erros.push("Informe o peso");
    if ((p.variacoes || []).length && !item.variacao_id) erros.push("Escolha o tamanho");
    const cat = idx.categoriaDe[p.id] || {};
    const sabores = item.sabores || [];
    if (sabores.length > Math.max(1, cat.max_sabores || 1)) erros.push("Máximo de " + cat.max_sabores + " sabores");
    const porGrupo = {};
    (item.adicionais || []).forEach(function (a) {
      (p.grupos || []).forEach(function (g) {
        const o = g.opcoes.find(function (x) { return x.id === a.adicional_id; });
        if (o) {
          porGrupo[g.id] = (porGrupo[g.id] || 0) + (a.quantidade || 1);
          if ((a.quantidade || 1) > (o.max_por_item || 1)) erros.push(o.nome + ": até " + (o.max_por_item || 1));
        }
      });
    });
    (p.grupos || []).forEach(function (g) {
      const n = porGrupo[g.id] || 0;
      if (n < g.min) erros.push(g.nome + ": escolha " + (g.min === 1 ? "uma opção" : "ao menos " + g.min));
      if (n > g.max) erros.push(g.nome + ": no máximo " + g.max);
    });
    return erros;
  }

  /** Descrição curta para o carrinho. */
  function descrever(idx, item) {
    const p = idx.produtos[item.produto_id] || { nome: "?" };
    let nome = p.nome;
    const sabores = item.sabores || [];
    if (sabores.length > 1) {
      nome = sabores.map(function (s) { return "1/" + sabores.length + " " + ((idx.produtos[s] || {}).nome || "?"); }).join(" + ");
    }
    if (item.variacao_id) {
      const v = (p.variacoes || []).find(function (x) { return x.id === item.variacao_id; });
      if (v) nome += " (" + v.nome + ")";
    }
    if (item.peso_gramas) nome += " (" + textoPeso(item.peso_gramas) + ")";
    const nomes = {};
    (p.grupos || []).forEach(function (g) { g.opcoes.forEach(function (o) { nomes[o.id] = o.nome; }); });
    const extras = (item.adicionais || []).map(function (a) {
      return (a.quantidade > 1 ? a.quantidade + "x " : "") + (nomes[a.adicional_id] || "");
    }).filter(Boolean);
    return { titulo: nome, detalhe: extras.join(", ") };
  }

  /** Sabores que podem acompanhar `produto` (mesma categoria e mesmo tamanho disponível). */
  function saboresCompativeis(idx, produto, nomeVariacao) {
    const cat = idx.categoriaDe[produto.id];
    if (!cat || (cat.max_sabores || 1) < 2) return [];
    return cat.produtos.filter(function (p) {
      if (p.id === produto.id || p.esgotado) return false;
      if (!nomeVariacao) return !(p.variacoes || []).length;
      return (p.variacoes || []).some(function (v) { return v.nome === nomeVariacao; });
    });
  }

  function totais(idx, itens, taxa, desconto) {
    const subtotal = itens.reduce(function (s, i) { return s + precificar(idx, i).total; }, 0);
    const t = taxa || 0, d = Math.min(desconto || 0, subtotal + t);
    return { subtotal: subtotal, taxa: t, desconto: d, total: Math.max(0, subtotal + t - d) };
  }

  /** Carrinho salvo no navegador, por loja. */
  function Carrinho(slug, armazenamento) {
    this.chave = "apfood_carrinho_" + slug;
    this.store = armazenamento || (typeof localStorage !== "undefined" ? localStorage : null);
    this.itens = [];
    try { this.itens = JSON.parse((this.store && this.store.getItem(this.chave)) || "[]"); } catch (e) { this.itens = []; }
  }
  Carrinho.prototype.salvar = function () {
    try { if (this.store) this.store.setItem(this.chave, JSON.stringify(this.itens)); } catch (e) { /* modo privado */ }
  };
  Carrinho.prototype.adicionar = function (item) { this.itens.push(item); this.salvar(); };
  Carrinho.prototype.quantidade = function (i, delta) {
    const it = this.itens[i];
    if (!it) return;
    it.quantidade = (it.quantidade || 1) + delta;
    if (it.quantidade <= 0) this.itens.splice(i, 1);
    this.salvar();
  };
  Carrinho.prototype.limpar = function () { this.itens = []; this.salvar(); };
  Carrinho.prototype.contagem = function () {
    return this.itens.reduce(function (s, i) { return s + (i.quantidade || 1); }, 0);
  };
  /** Remove itens que sumiram do cardápio (produto/opção excluídos desde a última visita). */
  Carrinho.prototype.sanear = function (idx) {
    const antes = this.itens.length;
    this.itens = this.itens.filter(function (i) { return idx.produtos[i.produto_id] && validar(idx, i).length === 0; });
    if (this.itens.length !== antes) this.salvar();
    return antes - this.itens.length;
  };

  function telefoneValido(t) {
    const d = String(t || "").replace(/\D/g, "");
    return d.length === 10 || d.length === 11;
  }

  function mascaraTelefone(t) {
    const d = String(t || "").replace(/\D/g, "").slice(0, 11);
    if (d.length <= 2) return d;
    if (d.length <= 6) return "(" + d.slice(0, 2) + ") " + d.slice(2);
    if (d.length <= 10) return "(" + d.slice(0, 2) + ") " + d.slice(2, 6) + "-" + d.slice(6);
    return "(" + d.slice(0, 2) + ") " + d.slice(2, 7) + "-" + d.slice(7);
  }

  return {
    reais: reais, paraCentavos: paraCentavos, indexar: indexar, precificar: precificar, validar: validar,
    descontoPromocao: descontoPromocao, precoDoPeso: precoDoPeso, textoPeso: textoPeso, pesoParaGramas: pesoParaGramas,
    pesoDaBalanca: pesoDaBalanca, sugerir: sugerir, semEscolha: semEscolha, paraApi: paraApi,
    descrever: descrever, saboresCompativeis: saboresCompativeis, totais: totais, Carrinho: Carrinho,
    telefoneValido: telefoneValido, mascaraTelefone: mascaraTelefone,
  };
});
