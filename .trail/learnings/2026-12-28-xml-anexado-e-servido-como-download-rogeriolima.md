---
title: XML anexado é servido como download e a NF-e é vista em PDF gerado na hora
author: Rogeriolima
date: 2026-12-28
branch: master
cost: { minutes: 6, tokens: 97809 }
id: l-a171743f
scope: repo
status: active
src: agent
touches:
  - src/ativos/services/nfe.py
  - src/ativos/services/danfe.py
  - src/ativos/forms.py
  - src/ativos/tests/test_nfe.py
  - nginx/default.conf
---

## Decided
- Anexos de ativos aceitam XML. Ao enviar, o XML é lido; se for NF-e/NFC-e (raiz `nfeProc` ou `NFe` no namespace do portal fiscal, com chave de 44 dígitos), grava `nfe_key`, força o tipo "Nota fiscal" e preenche o título. O DANFE é gerado a cada pedido a partir do XML, sem guardar PDF, porque o XML é a fonte da verdade.
- O nginx serve /media/ sem login, e um XML com namespace XHTML pode rodar script no navegador. Por isso arquivos .xml em /media/ saem com `Content-Disposition: attachment` e `CSP: sandbox`.
In the code: `src/ativos/services/nfe.py` (read_nfe), `src/ativos/services/danfe.py` (build_danfe), view `document_danfe`, `map $uri` no topo de `nginx/default.conf`.

## Tried and ruled out
- Location regex aninhada dentro de `location /media/` com `alias`: ruled out because a herança de `alias` em location aninhada é frágil; o `map` com valor vazio (add_header não envia cabeçalho vazio) é mais seguro.

## Watch out
- O XML é recusado se tiver DOCTYPE ou ENTITY (uma NF-e nunca usa), contra entidades maliciosas.
- XML que não é NF-e é aceito e guardado, só não tem visualização em PDF.
