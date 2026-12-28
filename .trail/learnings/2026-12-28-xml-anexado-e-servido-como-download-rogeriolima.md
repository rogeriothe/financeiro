---
title: XML anexado é servido como download e a NF-e é vista em PDF gerado na hora
author: Rogeriolima
date: 2026-12-28
branch: master
cost: { minutes: 34, tokens: 284584 }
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
  - src/ativos/migrations/0002_documento_xml_nfe.py
  - src/ativos/models.py
  - src/ativos/services/__init__.py
  - src/ativos/urls.py
  - src/ativos/views.py
---

## Decided
- Anexos de ativos aceitam XML. Ao enviar, o XML é lido; se for NF-e/NFC-e (raiz `nfeProc` ou `NFe` no namespace do portal fiscal, com chave de 44 dígitos), grava `nfe_key`, força o tipo "Nota fiscal" e preenche o título. O DANFE é gerado a cada pedido a partir do XML, sem guardar PDF, porque o XML é a fonte da verdade.
- O nginx serve /media/ sem login, e um XML com namespace XHTML pode rodar script no navegador. Por isso arquivos .xml em /media/ saem com `Content-Disposition: attachment` e `CSP: sandbox`.
In the code: `src/ativos/services/nfe.py` (read_nfe), `src/ativos/services/danfe.py` (build_danfe), view `document_danfe`, `map $uri` no topo de `nginx/default.conf`.
- A IA devolve o valor cobrado na fatura (a parcela). O gasto guarda valor_total = parcela × total de parcelas, porque as parcelas seguintes são projetadas a partir do gasto (não há um registro por parcela).
- Importação idempotente sem campo novo: a assinatura da compra é (data da compra, descrição normalizada sem acento/caixa/pontuação e sem o sufixo "03/10", total de parcelas, valor da parcela), sem o número da parcela. Assim a 4/10 do mês seguinte casa com o gasto criado pela 3/10. Compras idênticas contam uma a uma (duas linhas iguais na fatura viram dois gastos e reimportar não cria mais nenhum).
- Se uma fatura mais antiga é importada depois, o gasto existente baixa parcela_atual para projetar desde ela.
In the code: `gasto_signature`, `description_key`, `clean_description` e `InvoiceImportService._save_transactions` em `src/cartao/services.py`.
- Nada adotado ainda: a troca do gerador próprio aguarda a decisão do usuário. A recomendação foi usar a BrazilFiscalReport direto.
- Adotada a BrazilFiscalReport (pedido do usuário): DANFE para NF-e, DANFCe para NFC-e (cupom de bobina) e DANFSE para a NFS-e nacional. O gerador próprio em reportlab saiu. A nfelib não entrou.
- O reconhecimento no envio continua nosso e mínimo: só tipo, chave (44 dígitos na NF-e/NFC-e, 50 na NFS-e), número e emitente, para título e botão de PDF.
In the code: `src/ativos/services/fiscal.py` (`identify`, `render_pdf`), campos `fiscal_type`/`fiscal_key` em AssetDocument (migração 0003 renomeia `nfe_key`), view `document_pdf`.
- Revisto a pedido do usuário: a importação não grava mais um gasto com o total da compra parcelada. Cada parcela, da que aparece na fatura até a última, vira um gasto próprio (`parcela_avulsa=True`, `valor_total` = valor da parcela, `parcela_atual` = número dela), igual ao que os lançamentos já fazem. Gastos criados à mão continuam projetando as parcelas seguintes.
- A idempotência passou a ser por parcela: a assinatura inclui o número da parcela, e gastos projetados de antes também contam como parcelas existentes, para não duplicar.
- O PDF importado fica guardado e ligado ao cartão (`FaturaPdf`), e cada gasto criado aponta para ele. O mesmo arquivo (SHA-256) no mesmo cartão reaproveita o registro. Excluir o PDF mantém os gastos.
- O PDF só sai por view com login: nome aleatório em `media/faturas/<cartão>/` e o nginx responde 404 para `/media/faturas/`, porque `/media/` é público.
In the code: `_save_transactions`, `store_invoice_pdf` em `src/cartao/services.py`; `FaturaPdf` e `Gasto.parcela_avulsa`/`fatura_pdf` em `src/cartao/models.py` (migração 0003); views `fatura_pdf_view`/`fatura_pdf_delete`.

## Tried and ruled out
- Location regex aninhada dentro de `location /media/` com `alias`: ruled out because a herança de `alias` em location aninhada é frágil; o `map` com valor vazio (add_header não envia cabeçalho vazio) é mais seguro.
- Deduplicar por (data, valor_total, descrição exata) como antes: ruled out because descartava a segunda de duas compras iguais e não reconhecia a mesma compra parcelada na fatura seguinte.
- danfse-brasil: ruled out because só gera DANFSe da NFS-e Nacional (nota de serviço, namespace sped.fazenda.gov.br/nfse) e não lê NF-e de produto, que é a nota de compra de um bem. Também exige WeasyPrint com pango no sistema e fontes Arial/MS Sans Serif, não está no PyPI e a licença pede atribuição visível.
- nfelib (akretion, MIT): ruled out as dependência para o PDF because o to_pdf dela só reserializa o XML e chama `Danfe(xml=...)` da BrazilFiscalReport; os bindings (nfelib + lxml + xsdata, ~27 MB) só valem para validar, assinar ou transmitir notas, o que o app não faz.
- Um gasto com o total e parcelas projetadas (versão anterior desta sessão): ruled out because o usuário quer ver cada mês como um lançamento.

## Watch out
- O XML é recusado se tiver DOCTYPE ou ENTITY (uma NF-e nunca usa), contra entidades maliciosas.
- XML que não é NF-e é aceito e guardado, só não tem visualização em PDF.
- Gastos importados antes desta mudança podem ter a parcela gravada como valor total; não há como distinguir automaticamente.
- A data da compra precisa ser a original da compra (o prompt pede isso); se o banco mostrar a data da parcela, a assinatura muda de um mês para o outro.
- BrazilFiscalReport (LGPL-3, Python puro sobre fpdf2, sem dependência de sistema) gera DANFE, DANFCe (NFC-e) e DANFSE. Testada com o XML de exemplo: 1 página em ~0,1 s.
- Sem `tpAmb=1` no XML ela imprime "SEM VALOR FISCAL" e o aviso de homologação; o XML de exemplo dos testes não tem `tpAmb`.
In the code: XML de exemplo em `src/ativos/tests/test_nfe.py` (NFE_XML); gerador atual em `src/ativos/services/danfe.py`.
- A biblioteca lê o XML com ElementTree sem barrar entidades: `render_pdf` passa o XML antes pelo `parse_xml`, que recusa DTD/ENTITY.
- Ela não valida o XML: grupo obrigatório ausente vira ValueError/KeyError/AttributeError; a view responde 404 e registra no log.
- Gastos importados antes como total projetado continuam assim; não há conversão automática.
- Testes que passam pela importação gravam o PDF: use MEDIA_ROOT temporário.
