// Balança de balcão pela porta serial/USB (Web Serial: Chrome ou Edge no computador, com HTTPS).
// Protocolos de caixa Toledo e Filizola: o PDV manda ENQ (0x05) e a balança responde STX + peso em gramas + ETX.
// Sem balança (ou em celular), o operador digita o peso que aparece no visor.
import { botaoAcao, h, trocar } from "./ui.js";

const CHAVE = "apfood.balanca";
const VELOCIDADES = [2400, 4800, 9600, 19200];
const disponivel = () => "serial" in navigator;

function velocidade() { try { return Number(localStorage.getItem(CHAVE)) || 9600; } catch { return 9600; } }

/** Lê sem parar até `parar()`. `aoLer({gramas}|{erro})` a cada resposta. */
async function ler(porta, aoLer, vivo) {
  await porta.open({ baudRate: velocidade(), dataBits: 8, stopBits: 1, parity: "none" });
  const leitor = porta.readable.getReader();
  const escritor = porta.writable.getWriter();
  const pedir = setInterval(() => { escritor.write(new Uint8Array([5])).catch(() => {}); }, 400);
  const vigia = setInterval(() => { if (!vivo()) leitor.cancel().catch(() => {}); }, 150);
  let buffer = "";
  try {
    while (vivo()) {
      const { value, done } = await leitor.read();
      if (done) break;
      buffer = (buffer + String.fromCharCode(...value)).slice(-200);
      const r = window.ApCarrinho.pesoDaBalanca(buffer);
      if (r) { buffer = ""; aoLer(r); }
    }
  } finally {
    clearInterval(pedir);
    clearInterval(vigia);
    leitor.releaseLock();
    escritor.releaseLock();
    await porta.close().catch(() => {});
  }
}

/** Campo de peso (kg) para a montagem do item. `aoMudar(gramas|null)`. */
export function campoPeso(aoMudar) {
  let aberto = true, lendo = false;
  const campo = h("input", { type: "text", inputmode: "decimal", placeholder: "0,000", style: { fontSize: "24px", maxWidth: "160px" }, "aria-label": "Peso em kg" });
  const estado = h("small", { class: "muted" }, "Digite o peso em kg, como aparece na balança.");
  const mudou = () => { const g = window.ApCarrinho.pesoParaGramas(campo.value); aoMudar(g > 0 ? g : null); };
  campo.addEventListener("input", () => { lendo = false; mudou(); });
  const avisos = { instavel: "Peso instável: espere a balança parar.", negativo: "Peso negativo: zere a balança.", sobrecarga: "Peso acima do limite da balança." };

  async function conectar(porta) {
    if (lendo) return;
    lendo = true;
    trocar(estado, "Lendo a balança…");
    let respondeu = false;
    const semResposta = setTimeout(() => { if (!respondeu && lendo) trocar(estado, "A balança não respondeu. Confira o cabo, a velocidade e o protocolo (Toledo ou Filizola)."); }, 3000);
    try {
      await ler(porta, (r) => {
        respondeu = true;
        if (r.erro) { trocar(estado, avisos[r.erro]); return; }
        campo.value = (r.gramas / 1000).toFixed(3).replace(".", ",");
        trocar(estado, "⚖️ Peso lido da balança.");
        mudou();
      }, () => aberto && lendo);
    } catch (e) {
      trocar(estado, `Não foi possível ler a balança (${e.message}). Digite o peso.`);
    } finally { clearTimeout(semResposta); lendo = false; }
  }

  const vel = h("select", { "aria-label": "Velocidade da balança", style: { maxWidth: "120px" } },
    VELOCIDADES.map((v) => h("option", { value: v, selected: v === velocidade() }, `${v} bps`)));
  vel.addEventListener("change", () => { try { localStorage.setItem(CHAVE, vel.value); } catch { /* modo privado */ } });
  const botao = disponivel() ? botaoAcao("⚖️ Ler da balança", async () => {
    const autorizadas = await navigator.serial.getPorts();
    const porta = autorizadas[0] || await navigator.serial.requestPort().catch(() => null);
    if (porta) conectar(porta);
  }, "botao") : null;

  return {
    el: h("div", { class: "campo" }, h("span", null, "Peso (kg) *"), h("div", { class: "acoes" }, campo, botao, botao ? vel : null), estado),
    iniciar: async () => {  // balança já autorizada neste computador: começa a ler sozinha
      campo.focus();
      if (!disponivel()) return;
      const [porta] = await navigator.serial.getPorts().catch(() => []);
      if (porta && aberto) conectar(porta);
    },
    parar: () => { aberto = false; },
  };
}
