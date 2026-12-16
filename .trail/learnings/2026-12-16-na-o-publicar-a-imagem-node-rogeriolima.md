---
title: Não publicar a imagem Node em produção enquanto a produção ainda espera o Django
author: Rogeriolima
date: 2026-12-16
branch: fix/remove-uv-lock
cost: { minutes: 1, tokens: 2135 }
id: l-47fee92f
scope: repo
status: active
src: agent
touches:
  - docker-compose.prod.yml
  - scripts/auto-update.sh
  - nginx/default.conf
  - server.ts
  - package.json
---

## Decided
O lock de dependências Python foi removido em vez de atualizado, because era sobra do app Django: nada o usa e ele só fazia o scanner de vulnerabilidades reprovar o CI.

## Tried and ruled out
Atualizar os pacotes Python vulneráveis: ruled out because sem pyproject.toml o uv fails with "No `pyproject.toml` found", e a imagem atual não instala esses pacotes.

## Watch out
Antes do push no master, pausar o cron de deploy ou fixar a imagem antiga por digest, because a falha do CI era o que impedia a publicação da imagem Node como latest; otherwise o deploy automático, se ativo, baixa essa imagem com a produção ainda configurada para o Django.

In the code: docker-compose.prod.yml e scripts/auto-update.sh rodam `uv run python src/manage.py ...`; nginx/default.conf aponta para a porta 8000 e server.ts usa 3000; package.json não tem driver de PostgreSQL.
