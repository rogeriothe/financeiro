---
title: "Insights do dashboard usam só lançamentos para poupança e categorias, o cartão fica num quadro à parte"
author: Rogério
date: 2026-12-28
branch: master
cost: { minutes: 8, tokens: 101996 }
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
---

## Decided
- Taxa de poupança e gasto por categoria somam só os lançamentos liquidados, sem as compras do cartão, because o pagamento da fatura costuma virar um lançamento e o mesmo gasto contaria duas vezes. As compras do cartão aparecem só no quadro de parcelas comprometidas.
- O uso do limite do cartão nos Insights considera as parcelas com competência a partir do mês atual, não o `limite_utilizado()` do modelo, que soma todas as compras desde sempre.
- As abas são escolhidas pelo servidor (`?tab=insights`), para calcular os insights só quando a aba é aberta e manter o filtro de centro de custo entre as abas.

## Watch out
- O Chart.js precisa ser carregado antes do conteúdo das abas: o script do include roda na hora e quebra se a tag vier depois.
- Se as categorias das compras do cartão forem incluídas um dia, é preciso tirar o lançamento de pagamento da fatura para não contar duas vezes.

In the code: `insights_context` em src/financeiro_project/insights.py (constantes de meta e alertas no topo); `DASHBOARD_TABS` em src/financeiro_project/views.py; src/templates/dashboard/insights.html.
