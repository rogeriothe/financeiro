---
title: Voltar para o Django mantendo o visual da versão Node
author: Rogeriolima
date: 2026-12-16
branch: feat/voltar-django
cost: { minutes: 33, tokens: 497102 }
id: l-40dd56c2
scope: repo
status: active
replaces: l-47fee92f
src: agent
touches:
  - scripts/auto-update.sh
---

## Decided
A aplicação voltou para o Django, because a versão Node guardava tudo em memória e a produção nunca deixou de esperar o Django. O visual da versão Node foi mantido: as telas são o mesmo HTML convertido para templates.
Chaves de IA e token do Telegram ficam só no ambiente, because salvar na tela colocaria segredos no banco; a tela só mostra se estão configurados. Provedor, modelo, IDs autorizados e modo da fila ficam no banco e têm prioridade sobre o ambiente.

## Tried and ruled out
Reaproveitar o lock Python antigo: ruled out because o scanner de vulnerabilidades reprovava o CI; foi gerado um novo.

## Watch out
O push no master publica a imagem latest e o deploy automático a aplica com migrations: fazer backup do banco antes.
A ordenação padrão do modelo é ignorada pelo Django em consultas agregadas; ordenar explicitamente.

In the code: migrations novas só em src/investimentos e src/configuracoes; `with_totals()` usa `order_by("name")`; scripts/auto-update.sh roda `migrate --noinput`; `make backupdb` gera o backup.
