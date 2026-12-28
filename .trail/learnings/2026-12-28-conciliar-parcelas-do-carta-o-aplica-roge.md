---
title: Conciliar parcelas do cartão aplica a descrição e concilia todas; a descrição da fatura fica guardada à parte
author: Rogério
date: 2026-12-28
branch: master
cost: { minutes: 26, tokens: 251576 }
id: l-26fb5fd0
scope: repo
status: active
replaces: l-9a86de4d
src: agent
touches:
  - src/cartao/services.py
  - src/cartao/views.py
  - src/templates/cartao/gasto_revisao.html
  - src/ativos/services/fiscal.py
  - src/ativos/views.py
  - src/templates/ativos/index.html
  - src/ativos/tests/test_fiscal.py
  - src/ativos/urls.py
  - src/cartao/migrations/0005_gasto_descricao_fatura.py
  - src/cartao/models.py
---

## Decided
- Na revisão, "Aplicar a todas" agora copia também a descrição (além de categoria, centro de custo e observação) para todas as parcelas da compra, inclusive as já conciliadas. Valor e data não mudam.
- Com "Salvar e conciliar" + "Aplicar a todas", as outras parcelas também ficam conciliadas, porque o usuário não quer conferir parcela a parcela. A fila pula essas parcelas ao avançar. Com só "Salvar", elas são atualizadas mas continuam na fila.
- O modal de confirmação continua; ao conciliar ele avisa que todas sairão da fila.
- Gasto ganhou `descricao_fatura` (descrição como veio da fatura). Parcelas irmãs e a reimportação comparam por `descricao_chave` (= `descricao_fatura` ou `descricao`), because renomear a descrição mudaria a assinatura e a reimportação da fatura duplicaria as parcelas.
- Continua valendo: as parcelas não têm vínculo no banco, se acham pela assinatura (cartão, data local, description_key, total de parcelas, valor da parcela); "Salvar" mantém na fila e "Salvar e conciliar" avança.
- Botão "Importar XML" ao lado de "Novo ativo" envia o XML direto (sem modal) e cadastra o ativo na hora, depois abre o detalhe para o usuário conferir.
- NF-e/NFC-e: o ativo é o item de maior valor (`vProd`); os demais itens vão nas observações, because uma nota com vários itens não deve virar vários ativos. NFS-e vira ativo com a descrição do serviço e categoria "Outro".
- Loja = emitente (fantasia ou razão social), data = emissão, garantia lida do texto `infCpl` ("garantia de 12 meses"/"1 ano"), senão 0.
- Mesma chave de acesso já anexada: não duplica, leva ao ativo existente.
- Lançamento (Entry) e gasto do cartão sem categoria ou centro de custo recebem "-- definir depois --" ao salvar (no `save()` do modelo), because assim vale para formulário, bot, Inbox, importação e clonagem sem repetir a regra.
- Na Inbox, a IA e o histórico tentam classificar primeiro; só o que sobra vira "-- definir depois --". O valor de fallback conta como não localizado: reprocessar a IA ainda pode classificar.
- O histórico de sugestões ignora "-- definir depois --", otherwise ele viraria a sugestão mais comum.
- Migração de ajuste em `cartao` 0006: preenche centro de custo nulo em lançamentos, gastos e itens pendentes da Inbox, e categoria nula nos itens pendentes da Inbox.
- Os termos de dados pessoais são ordenados por tamanho decrescente e, no empate, pelo texto, because vêm de um set e a forma com e sem acento do mesmo nome tem o mesmo tamanho: sem desempate a ordem dependia do hash aleatório do Python.

## Tried and ruled out
- Salvar sempre conciliar e checkbox de conciliado: ruled out, o usuário quer salvar sem tirar da fila e um botão explícito.
- Manter a descrição das outras parcelas: ruled out a pedido do usuário.

## Watch out
- A migração 0005 preenche `descricao_fatura` com a descrição atual de todos os gastos existentes; gastos criados à mão ficam em branco até serem renomeados na revisão.
- Duas compras idênticas no mesmo dia/cartão ainda se misturam como uma só.

In the code: `parcelas_da_compra`, `aplicar_nas_parcelas`, `_existing_by_signature` em src/cartao/services.py; `gasto_revisao` em src/cartao/views.py; src/templates/cartao/gasto_revisao.html.
- Categoria padrão é Eletrodoméstico para NF-e; a mensagem pede para conferir.

In the code: `read_purchase` em src/ativos/services/fiscal.py; `asset_import_xml` em src/ativos/views.py; botão em src/templates/ativos/index.html.
- A migração fica no app `cartao` e não em `entries`, because o teste de migração de `core` roda só com `core` e `entries` instalados, e uma dependência em `cartao` quebra o grafo.
- `bulk_create`/`update()` não passam pelo `save()`: quem usar precisa aplicar o fallback.

In the code: src/core/defaults.py (`FALLBACK_LABEL`, `fallback_category`, `fallback_cost_center`); `Entry.save` e `Gasto.save`; `_apply_extraction` em src/entries/services/inbox_ai.py; `entry_initial_from_item` e `suggest_from_history` em src/entries/services/inbox.py.
- O sintoma era o CI falhar de vez em quando no teste do nome completo e passar no push seguinte, sem mudança no código. Para reproduzir, rode o teste com valores diferentes de PYTHONHASHSEED.
- O log do job no Actions só abre com `gh` autenticado; as annotations públicas só dizem "exit code 1".

In the code: `termos_cadastrados` em src/configuracoes/anonimizacao.py; teste `test_nome_completo_antes_de_parte_cadastrada` em src/configuracoes/tests/test_dados_pessoais.py.
