---
title: "Parcelas repetidas são lançamentos independentes, criados só pela tela de novo lançamento"
author: Rogeriolima
date: 2026-12-16
branch: master
cost: { minutes: 3, tokens: 58924 }
id: l-3319e18c
scope: repo
status: active
src: agent
touches:
  - src/entries/forms.py
  - src/manage.py
---

## Decided
Cada parcela é gravada como um lançamento comum, numerado na descrição, sem vínculo entre elas, because assim não há mudança no banco e o deploy automático não leva migration.
A repetição fica num formulário próprio de criação, because o formulário base também é usado pela edição, pela Inbox e pelo bot, que esperam um único lançamento.
Pagamento e anexos valem só para a primeira parcela, because as demais ainda vão vencer.

## Watch out
Editar ou excluir a série inteira não é possível sem criar um vínculo no banco.
As datas são calculadas sempre a partir da primeira; somar mês a mês faria o dia 31 virar 28 para sempre.
Os testes locais usam o Postgres do ambiente e falham por senha; com o host vazio caem no SQLite.

In the code: EntryCreateForm.save_all em src/entries/forms.py; src/entries/services/installments.py; `POSTGRES_HOST= uv run python src/manage.py test src`.
