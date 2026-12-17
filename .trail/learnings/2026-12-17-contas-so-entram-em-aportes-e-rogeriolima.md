---
title: "Contas só entram em aportes e resgates, e o histórico foi para a Carteira"
author: Rogeriolima
date: 2026-12-17
branch: master
cost: { minutes: 11, tokens: 125516 }
id: l-2c23524f
scope: repo
status: active
src: agent
touches:
  - src/core/models.py
---

## Decided
Aporte e resgate exigem conta; rendimento nunca tem conta, because o valor fica dentro do investimento.
O histórico de aportes e resgates foi vinculado à Carteira, because assim nenhum registro fica sem conta; o usuário aprovou.
Banco é texto livre opcional, sem cadastro próprio, because só serve para identificar a conta.

## Tried and ruled out
Reaproveitar a tela genérica de categorias e centros de custo: ruled out because ela só suporta o campo descrição.

## Watch out
Lançamentos não têm conta: o saldo exibido é só saldo inicial − aportes + resgates, não o saldo real do banco.
A Carteira pode aparecer negativa até o saldo inicial ser informado.
Vínculo do histórico em migration separada da que cria a coluna, para não misturar dados e estrutura no PostgreSQL.

In the code: `Account.with_totals()` em src/core/models.py; a regra de conta obrigatória está em `InvestmentMovement.clean()`, que não roda em `objects.create()`.
