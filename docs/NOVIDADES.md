# Novidades de dezembro de 2026

Tudo se liga em **Configurações → Dados da loja**, menos o IBS/CBS (**Configurações → Fiscal**).

| Função | Como liga | Vem ligada? |
|---|---|---|
| Fiado | "Vender fiado para clientes liberados" | não |
| Peça também | "Mostrar Peça também no carrinho" | sim |
| Pedido em grupo | "Permitir pedido em grupo" | sim |
| Avaliar no Google | cole o link do Perfil da Empresa | não |
| Venda por quilo | no cadastro do produto | não |
| Previsão de produção | Estoque e compras → Previsão de produção | sempre |
| IBS e CBS | "Informar IBS e CBS nas notas" | não |

## Fiado
1. O gerente libera o cliente e define o limite em **Clientes e entrega → Fiado**.
2. No PDV ou na mesa, escolha **Fiado** ao receber o pagamento e o cliente que fica devendo.
3. A venda fica quitada e **nada entra no caixa**. Quando o cliente paga, o valor entra no caixa aberto (ou cai no Pix pelo link do extrato).

O sistema recusa a venda acima do limite ou com conta vencida (dá para desligar esta última regra). O lembrete automático vai no dia do
vencimento e, em atraso, no máximo uma vez por semana, só para o próprio cliente. Depende da rotina `rotinas_diarias`.
Cancelar o pedido tira a compra da caderneta. Cliente que deve não pode ser excluído nem anonimizado.
O PDV para Windows mostra o fiado, mas a venda fiada é feita pelo painel web.

## Venda por quilo e balança
Marque "Vender por quilo" no produto: o preço passa a ser o do kg. Para baixar estoque, use a unidade KG.
O painel web lê balanças **Toledo e Filizola** (saída serial ou USB-serial, protocolo com STX/ETX, peso em gramas) no **Chrome ou Edge do
computador, com HTTPS**: toque em "Ler da balança" e escolha a porta uma vez. Em outros aparelhos e no PDV para Windows, digite o peso.
**Atualize o PDV para Windows antes de cadastrar produtos por quilo:** a versão antiga não envia o peso, e o servidor recusa a venda.

## Previsão de produção
Média do mesmo dia da semana nas últimas 8 semanas, com mais peso para as recentes, mais a margem escolhida. Os insumos vêm do que
realmente saiu do estoque. Não conhece feriado, evento ou chuva.

## Pedido em grupo
Quem cria manda o link; cada pessoa escolhe no próprio celular; quem criou fecha. A loja recebe **um** pedido, com "Para Fulano" em cada
item. A entrega é dividida entre quem pediu. Com o Mercado Pago ligado, cada um paga a sua parte no Pix. O grupo vale por 6 horas.

## Avaliar no Google
O mesmo convite aparece para todos, qualquer que seja a nota dada no ApFood. Filtrar só os satisfeitos é proibido pelo Google.

## IBS e CBS
Preencha com o contador: cClassTrib, redução, atividade e alíquotas do Simples. Produtos de revenda (lata, cerveja) podem ter código próprio
no cadastro do produto.
- **Regime normal:** obrigatório desde 03/08/2026. Em 2027, informe a nova alíquota da CBS.
- **Simples:** obrigatório na NF-e e na NFC-e em 01/03/2027; o sistema começa a enviar em 01/01/2027, se estiver ligado.
- **MEI:** não informa.

Se faltar algum dado, a venda não para: a nota sai sem esses campos e a tela Fiscal mostra a pendência.
A base usada é o valor do item, menos o desconto, mais a entrega e outras despesas. **No regime normal, confirme com o contador se é preciso
tirar o ICMS, o PIS e a COFINS da base**: o sistema não calcula esses valores hoje.
Teste em homologação antes de ligar em produção.
