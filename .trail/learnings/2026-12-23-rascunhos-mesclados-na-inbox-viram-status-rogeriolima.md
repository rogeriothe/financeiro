---
title: Rascunhos mesclados na Inbox viram status merged em vez de excluídos
author: Rogeriolima
date: 2026-12-23
branch: master
id: l-5d9f41b7
scope: repo
status: active
src: agent
touches:
  - AGENTS.md
  - src/entries/admin.py
  - src/entries/models.py
  - src/entries/services/inbox.py
  - src/entries/services/inbox_ai.py
  - src/entries/urls.py
  - src/entries/views_inbox.py
  - src/templates/entries/inbox/detail.html
  - src/templates/entries/inbox/list.html
---

## Decided
- Ao juntar rascunhos da Inbox, os itens secundários recebem `status="merged"` e `merged_into` apontando para o principal, mantendo `telegram_chat_id` e `telegram_message_id` intactos, because apagar o registro quebraria a deduplicação (`uniq_inbox_telegram_message`) e faria o bot do Telegram reimportar mensagens já recebidas.
- Anexos extras ficam em `InboxAttachment` (`extra_attachments`) preservando `InboxItem.attachment` como slot `"primary"`, because mantém compatibilidade total com o fluxo simples, testes existentes e bot sem migração de dados; se o principal for só texto, o primeiro arquivo copiado preenche `primary`.
- O papel de cada anexo (`fatura` ou `comprovante`) é classificado pela IA via `attachment_roles` em JSON Schema padrão com objetos estritos (`additionalProperties: False`, `required: ["index", "role"]`), compatível com `response_json_schema` no Gemini e `strict: True` na OpenAI.

## Tried and ruled out
- Apagar rascunhos secundários após mesclar: ruled out because remove o registro usado na deduplicação do Telegram e perde a rastreabilidade dos anexos originais.

## Watch out
- Na importação/vínculo (`inbox_import`/`inbox_link`), diferencie ausência dos campos `inbox_fatura_slot`/`inbox_comprovante_slot` no POST (`None` -> usa sugestão padrão da IA) de string vazia (`""` -> usuário escolheu "Nenhum").

In the code: `merge_inbox_items`, `default_entry_attachment_slots` (`src/entries/services/inbox.py`), `InboxAttachment` (`src/entries/models.py`), `build_result_schema` (`src/entries/services/inbox_ai.py`), `inbox_merge` (`src/entries/views_inbox.py`).
