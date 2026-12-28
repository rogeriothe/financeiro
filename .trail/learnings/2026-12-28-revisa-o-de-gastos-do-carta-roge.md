---
title: "Revisão de gastos do cartão: conciliar é explícito e as parcelas se acham pela assinatura"
author: Rogério
date: 2026-12-28
branch: master
cost: { minutes: 8, tokens: 108771 }
id: l-9a86de4d
scope: repo
status: active
src: agent
touches:
  - src/cartao/services.py
  - src/cartao/views.py
  - src/templates/cartao/gasto_revisao.html
  - src/cartao/tests/test_revisao.py
  - src/entries/services/inbox_ai.py
---

## Decided
- Gasto ganhou o campo booleano `conciliado`. Na tela de revisão, "Salvar" mantém o gasto na fila e "Salvar e conciliar" marca e avança para o próximo. A fila são os não conciliados, com filtros opcionais de cartão e competência, da compra mais antiga para a mais recente.
- Aplicar categoria, centro de custo e observação às parcelas vale para todas as parcelas da compra, inclusive as já conciliadas, após confirmar num modal. Valor, data e descrição das outras parcelas não mudam.
- As parcelas não têm vínculo no banco: elas se reconhecem pela mesma assinatura da importação (cartão, data local da compra, `description_key`, total de parcelas, valor da parcela).
- Cadastro de dados pessoais (descrição + valor) em Configurações. Antes de enviar fatura PDF ou item da Inbox para a IA, cada valor é apagado só na cópia enviada, because o usuário quer o original guardado no sistema e a IA sem os dados. Texto da Inbox e nome do arquivo também são limpos.
- A busca usa o valor como cadastrado, sem acento e (para documentos) só os dígitos, because o PyMuPDF ignora maiúsculas mas não acentos nem pontuação.
- Mais longos primeiro, otherwise um sobrenome cadastrado deixaria pedaços do nome completo.

## Tried and ruled out
- Salvar sempre conciliar: ruled out because o usuário quer poder salvar um ajuste sem tirar o gasto da fila.
- Checkbox de conciliado no formulário: ruled out em favor de um botão explícito que também avança.
- Aplicar só às parcelas não conciliadas ou só às seguintes: o usuário escolheu todas.
- Trocar cada letra por "X": ruled out because o usuário preferiu apagar, que é mais simples.
- Saldo da conta de IA em Configurações: ruled out because nenhum provedor (Anthropic, OpenAI, Gemini) devolve saldo com a chave de inferência; Anthropic só tem relatório de custo pela Admin API, com chave de admin.

## Watch out
- As irmãs são calculadas a partir do estado salvo, antes do form gravar: se a edição muda a descrição ou o valor, a assinatura muda e as parcelas deixariam de se achar.
- Duas compras idênticas (mesmo dia, descrição, valor e nº de parcelas) no mesmo cartão se misturam como uma compra só.
- No POST da revisão os filtros vêm como `filtro_cartao`/`filtro_competencia`, porque `cartao` é o campo do GastoForm.

In the code: `parcelas_da_compra` e `aplicar_nas_parcelas` em src/cartao/services.py; `gasto_revisao` em src/cartao/views.py; template src/templates/cartao/gasto_revisao.html.
- PDF escaneado e fotos não mudam, because só a camada de texto é pesquisada. Valor quebrado entre linhas também escapa.
- Valor com menos de 3 caracteres é recusado, otherwise apagaria trechos comuns.

In the code: src/configuracoes/anonimizacao.py; chamado em `InvoiceExtractor.extract_transactions` (src/cartao/services.py) e `analyze_inbox_item` (src/entries/services/inbox_ai.py).
