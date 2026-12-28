---
title: "Insights do dashboard usam só lançamentos para poupança e categorias, o cartão fica num quadro à parte"
author: Rogério
date: 2026-12-28
branch: master
cost: { minutes: 21, tokens: 171914 }
id: l-d7104f13
scope: repo
status: active
src: agent
touches:
  - src/financeiro_project/insights.py
  - src/financeiro_project/tests.py
  - src/financeiro_project/views.py
  - src/templates/dashboard.html
  - src/templates/dashboard/insights.html
  - ROADMAP.md
  - src/cartao/tests/test_pagamento_fatura.py
  - src/cartao/models.py
  - src/cartao/services.py
---

## Decided
- Taxa de poupança e gasto por categoria somam só os lançamentos liquidados, sem as compras do cartão, because o pagamento da fatura costuma virar um lançamento e o mesmo gasto contaria duas vezes. As compras do cartão aparecem só no quadro de parcelas comprometidas.
- O uso do limite do cartão nos Insights considera as parcelas com competência a partir do mês atual, não o `limite_utilizado()` do modelo, que soma todas as compras desde sempre.
- As abas são escolhidas pelo servidor (`?tab=insights`), para calcular os insights só quando a aba é aberta e manter o filtro de centro de custo entre as abas.
- A projeção começa em zero e mostra o fluxo acumulado, because o sistema não guarda o saldo real das contas bancárias (lançamentos não têm conta). O usuário escolheu assim.
- As faturas do cartão entram no dia de vencimento de cada cartão, somando as parcelas da competência, because o usuário não lança a fatura como conta a pagar. Fatura com vencimento antes de hoje é tida como paga.
- Lançamentos em aberto já vencidos contam no dia de hoje, because ainda serão pagos ou recebidos.
- O botão "Lançar pagamento" da fatura cria um lançamento a pagar em aberto (valor = total da fatura, vencimento da fatura, categoria "Cartão de crédito", boleto) e grava o vínculo cartão + competência num registro próprio, because sem vínculo a projeção de caixa contaria a fatura duas vezes: pelo lançamento e pelas parcelas.
- A projeção de 90 dias pula as faturas que têm pagamento lançado; as demais continuam entrando pelas parcelas no vencimento. Isso substitui o aviso anterior de que lançar a fatura duplicaria o valor.
- Uma fatura só aceita um pagamento lançado. Excluir o lançamento apaga o vínculo e libera o botão.
- Se a fatura mudar depois de lançada, a tela avisa a diferença e aponta para o lançamento; o valor não é atualizado sozinho.

## Watch out
- O Chart.js precisa ser carregado antes do conteúdo das abas: o script do include roda na hora e quebra se a tag vier depois.
- Se as categorias das compras do cartão forem incluídas um dia, é preciso tirar o lançamento de pagamento da fatura para não contar duas vezes.

In the code: `insights_context` em src/financeiro_project/insights.py (constantes de meta e alertas no topo); `DASHBOARD_TABS` em src/financeiro_project/views.py; src/templates/dashboard/insights.html.
- Se a fatura passar a ser lançada como conta a pagar, a projeção conta o mesmo gasto duas vezes.

In the code: `_cash_projection` e `_future_installments` em src/financeiro_project/insights.py; `PROJECTION_DAYS` e `PROJECTION_PERIOD_DAYS` no topo; teste `test_cash_projection_90_days`.
- O lançamento nasce com o centro de custo "-- definir depois --"; com filtro de centro de custo nos Insights, a fatura lançada pode sumir da projeção dos dois lados.

In the code: `PagamentoFatura` em src/cartao/models.py (migração 0007), `lancar_pagamento_fatura` em src/cartao/services.py, view `fatura_lancar_pagamento`, `lancadas` em `_cash_projection` (src/financeiro_project/insights.py); testes em src/cartao/tests/test_pagamento_fatura.py.

## Tried and ruled out
- Campo na tela para digitar o saldo atual: ruled out, o usuário preferiu começar em zero.
- Usar só os lançamentos em aberto, sem o cartão: ruled out, deixaria de fora as faturas, que não viram lançamento.
- Somar faturas e pular o mês que já tem lançamento da categoria de cartão: ruled out, heurística frágil sem necessidade, já que a fatura não é lançada.
- Pôr campos de cartão/competência no próprio lançamento: ruled out, o vínculo fica no app de cartão e o lançamento segue genérico (Inbox, bot e edição usam o mesmo modelo).
