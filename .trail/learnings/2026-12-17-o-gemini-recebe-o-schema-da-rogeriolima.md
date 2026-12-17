---
title: "O Gemini recebe o schema da Inbox como JSON Schema padrão, não no formato próprio do Google"
author: Rogeriolima
date: 2026-12-17
branch: master
cost: { minutes: 5, tokens: 78797 }
id: l-cdff07c5
scope: repo
status: active
src: agent
touches:
  - src/core/ai.py
  - src/entries/services/inbox_ai.py
---

## Decided
O schema da Inbox segue o JSON Schema padrão, because ele é compartilhado entre Gemini, OpenAI e Anthropic e usa tipos que aceitam nulo em lista. No Gemini ele vai pelo parâmetro de JSON Schema, que aceita esse formato.

## Tried and ruled out
Enviar pelo parâmetro de schema próprio do SDK: ruled out because ele não aceita lista em "type" e falha antes de qualquer chamada à API, deixando todos os itens da Inbox com erro.

## Watch out
O erro do SDK era AttributeError, fora do que o plano B capturava. Testes com provedor falso não detectam isso; é preciso usar o SDK real simulando só o HTTP.
O httpx em nível INFO grava o token do Telegram nos logs, porque registra a URL completa.

In the code: response_json_schema em GeminiProvider (src/core/ai.py), build_result_schema (src/entries/services/inbox_ai.py), GeminiSchemaTests, LOGGING em settings.py.
