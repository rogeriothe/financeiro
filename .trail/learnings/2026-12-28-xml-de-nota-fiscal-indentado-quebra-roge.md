---
title: "XML de nota fiscal indentado quebra o PDF: o espaço em volta dos valores é removido antes de gerar"
author: Rogério
date: 2026-12-28
branch: master
cost: { minutes: 1, tokens: 1267 }
id: l-154dbf1c
scope: repo
status: active
src: agent
touches:
  - src/ativos/services/fiscal.py
---

## Decided
- Antes de chamar a BrazilFiscalReport, o XML perde o espaço em branco junto às tags (regex `>\s+|\s+<`), because a biblioteca usa o texto cru como chave e falha com KeyError no XML indentado. Isso não muda dado nenhum, porque o schema da NF-e proíbe espaço no início e no fim de um campo. Reserializar com ElementTree ficou de fora, because trocaria os prefixos de namespace.
In the code: `PADDING` e `render_pdf` em `src/ativos/services/fiscal.py`; teste `test_renders_pdf_from_indented_xml`.

## Watch out
- Uma nota real (Magalu) foi anexada com o XML indentado: `<cDV>\n  0\n</cDV>`. A biblioteca falha com `KeyError: '\n 0\n '` (indPres, modFrete), e a view responde 404 com "PDF da nota N falhou" no log do container web.
- O `.venv` local aponta para um Python que não existe mais, because o interpretador /usr/local/bin/python3 sumiu. Os testes rodaram na imagem de produção, com `src/` montado.
