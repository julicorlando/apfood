// Fiado: quem deve, extrato, recebimento, lembrete no WhatsApp e limite de cada cliente.
import { get, post, put, sessao } from "../api.js";
import {
  aviso, botaoAcao, centavos, data, dataHora, dinheiro, erro, etiqueta, h, kpi, modal, pedirTexto, reais, rotulo, tabela, trocar, uuid,
} from "../ui.js";
import { mostrarPix } from "./comum.js";

const FORMAS = ["DINHEIRO", "PIX", "CARTAO_DEBITO", "CARTAO_CREDITO", "OUTRO"];

export function fiado() {
  return {
    titulo: "Fiado",
    async render(raiz) {
      const topo = h("div");
      const area = h("div");
      const busca = h("input", { type: "search", placeholder: "Buscar ou liberar cliente (nome ou telefone)…" });
      let espera = null, pedido = 0;
      busca.addEventListener("input", () => { clearTimeout(espera); espera = setTimeout(() => carregar().catch(erro), 300); });
      trocar(raiz, topo, h("div", { class: "barra-ferramentas" }, busca), area);

      async function carregar() {
        const n = ++pedido;
        const t = busca.value.trim();
        const r = await get(`/api/fiado/${t.length >= 2 ? `?busca=${encodeURIComponent(t)}` : ""}`);
        if (n !== pedido) return;
        if (t.length < 2) {
          trocar(topo,
            r.ativo ? null : h("div", { class: "alerta alerta-aviso", style: { marginBottom: "16px" } }, "O fiado está desligado nesta loja. Ligue em ", h("a", { href: "#/loja" }, "Dados da loja"), "."),
            h("div", { class: "grade grade-kpi", style: { marginBottom: "16px" } },
              kpi("A receber", dinheiro(r.total_centavos), `${r.clientes.filter((c) => c.saldo_centavos > 0).length} cliente(s) devendo`),
              kpi("Vencido", dinheiro(r.vencido_centavos), `prazo da loja: ${r.prazo_dias} dias`)));
        }
        trocar(area, tabela([
          { rotulo: "Cliente", valor: (c) => h("div", null, h("div", { class: "negrito" }, c.nome), h("small", { class: "muted" }, c.telefone)) },
          { rotulo: "Deve", classe: "num", valor: (c) => (c.saldo_centavos < 0 ? `crédito ${dinheiro(-c.saldo_centavos)}` : dinheiro(c.saldo_centavos)) },
          { rotulo: "Situação", valor: (c) => (c.vencido_centavos ? etiqueta(`vencido ${dinheiro(c.vencido_centavos)}`, "e-erro")
            : c.saldo_centavos > 0 ? etiqueta(c.vencimento ? `vence ${data(c.vencimento)}` : "em aberto", "e-alerta") : etiqueta("em dia", "e-ok")) },
          { rotulo: "Limite", classe: "num", valor: (c) => (c.liberado ? dinheiro(c.limite_centavos) : "não liberado") },
        ], r.clientes, { aoClicar: (c) => abrir(c.id), vazio: t ? "Nenhum cliente encontrado. Cadastre em Clientes." : "Ninguém no fiado ainda. Busque um cliente acima para liberar." }));
      }

      async function abrir(id) {
        let e = await get(`/api/fiado/${id}/`);
        const corpo = h("div");
        const m = modal({ titulo: e.nome, corpo, tamanho: "modal-grande", aoFechar: () => carregar().catch(erro) });
        const agir = async (promessa, msg) => { e = await promessa; if (msg) aviso(msg, "ok"); desenhar(); };

        function desenhar() {
          const deve = e.saldo_centavos > 0;
          const limite = h("input", { type: "text", inputmode: "decimal", value: e.limite_centavos ? reais(e.limite_centavos) : "", placeholder: "Limite (R$)", style: { maxWidth: "140px" } });
          trocar(corpo,
            h("div", { class: "grade grade-kpi" },
              kpi(e.saldo_centavos < 0 ? "Crédito do cliente" : "Deve", dinheiro(Math.abs(e.saldo_centavos)), e.vencido_centavos ? `${dinheiro(e.vencido_centavos)} vencidos` : e.vencimento ? `vence ${data(e.vencimento)}` : ""),
              kpi("Ainda pode comprar", dinheiro(e.disponivel_centavos), e.liberado ? `limite ${dinheiro(e.limite_centavos)}` : "não liberado")),
            deve ? h("div", { class: "acoes", style: { margin: "14px 0" } },
              botaoAcao("Receber", receber, "botao botao-primario"),
              botaoAcao("Pix (QR Code)", async () => mostrarPix(await post(`/api/fiado/${id}/pix/`))),
              botaoAcao("Lembrar no WhatsApp", () => agir(post(`/api/fiado/${id}/cobrar/`), "Lembrete enviado para o cliente.")),
              e.link ? botaoAcao("Copiar link do extrato", async () => { await navigator.clipboard.writeText(e.link); aviso("Link copiado.", "ok"); }) : null,
              botaoAcao("Abater dívida", abater, "botao botao-perigo")) : null,
            h("div", { class: "cartao", style: { margin: "14px 0" } }, h("h3", { style: { marginTop: 0 } }, "Limite do cliente"),
              h("div", { class: "acoes" }, limite,
                botaoAcao(e.liberado ? "Salvar limite" : "Liberar fiado", () => agir(put(`/api/fiado/${id}/`, { liberado: true, limite_centavos: centavos(limite.value) }), "Limite salvo."), "botao botao-primario"),
                e.liberado ? botaoAcao("Bloquear novas compras", () => agir(put(`/api/fiado/${id}/`, { liberado: false, limite_centavos: e.limite_centavos }), "Fiado bloqueado para este cliente.")) : null)),
            h("h3", null, "Extrato"),
            tabela([
              { rotulo: "Quando", valor: (x) => dataHora(x.em) },
              { rotulo: "Lançamento", valor: (x) => h("div", null, x.origem || x.tipo_rotulo, x.forma ? ` · ${rotulo("FormaPagamento", x.forma)}` : "",
                x.observacao ? h("small", { class: "muted", style: { display: "block" } }, x.observacao) : null) },
              { rotulo: "Valor", classe: "num", valor: (x) => `${x.tipo === "COMPRA" ? "+" : "−"} ${dinheiro(x.valor_centavos)}` },
              { rotulo: "Vencimento", valor: (x) => (x.tipo !== "COMPRA" ? "" : x.aberto_centavos ? data(x.vencimento) : etiqueta("paga", "e-ok")) },
              { rotulo: "Por", campo: "por" },
            ], e.lancamentos, { vazio: "Nenhuma compra no fiado." }));
        }

        function receber() {
          const valor = h("input", { type: "text", inputmode: "decimal", value: reais(e.saldo_centavos) });
          const forma = h("select", null, FORMAS.map((f) => h("option", { value: f }, rotulo("FormaPagamento", f))));
          const chave = uuid();
          const mm = modal({
            titulo: `Receber de ${e.nome}`, tamanho: "modal-pequeno",
            corpo: h("div", { class: "grade" }, h("label", { class: "campo" }, h("span", null, "Valor (pode ser só uma parte)"), valor),
              h("label", { class: "campo" }, h("span", null, "Como pagou"), forma), h("small", { class: "muted" }, "Entra no seu caixa aberto.")),
            rodape: [botaoAcao("Confirmar recebimento", async () => {
              await agir(post(`/api/fiado/${id}/receber/`, { id: chave, valor_centavos: centavos(valor.value), forma: forma.value }), "Pagamento registrado.");
              mm.fechar();
            }, "botao botao-primario")],
          });
        }

        async function abater() {
          const v = await pedirTexto("Abater dívida", { rotulo: `Valor (deve ${dinheiro(e.saldo_centavos)}). Não entra dinheiro no caixa.`, ok: "Continuar" });
          if (!v) return;
          const motivo = await pedirTexto("Motivo do abatimento", { rotulo: "Fica registrado no extrato", ok: "Abater" });
          if (motivo) await agir(post(`/api/fiado/${id}/abater/`, { valor_centavos: centavos(v), motivo }), "Dívida abatida.");
        }
        desenhar();
        return m;
      }
      if (sessao.loja) await carregar();
    },
  };
}
