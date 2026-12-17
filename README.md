# Financeiro

Aplicação Django para registrar contas a pagar e receber, com interface responsiva baseada em Bootstrap. A página inicial é a agenda do mês; há também dashboard, lançamentos, investimentos, cartões de crédito, Inbox de comprovantes, quadro de tarefas e configurações.

## Lançamentos repetidos

Em **Novo lançamento**, ligue **Repetir lançamento** para criar de 2 a 120 lançamentos de uma vez
(ex.: 12 parcelas mensais). O valor pode ser o de cada parcela ou o total a dividir; os centavos que
sobram ficam na primeira. Cada um é gravado como `Descrição (1/12)` e depois é independente dos demais.

## Requisitos

- Python 3.12
- [uv](https://github.com/astral-sh/uv) 0.4 ou superior
- Docker 24+ (opcional)

## Configuração com uv

```bash
uv sync
cp .env.example .env
uv run python src/manage.py migrate
uv run python src/manage.py loaddata sample_entries  # opcional
uv run python src/manage.py createsuperuser          # requer credenciais de login
uv run python src/manage.py runserver
```

A aplicação ficará disponível em `http://127.0.0.1:8000`. O acesso requer autenticação; utilize o usuário criado via `createsuperuser`. Para adicionar outros usuários, repita o comando ou use o admin (`/admin/`).

### Bot do Telegram

Defina no `.env`:

```bash
TELEGRAM_BOT_TOKEN=seu_token_do_botfather
TELEGRAM_ALLOWED_USER_IDS=123456789,987654321
```

`TELEGRAM_ALLOWED_USER_IDS` é **obrigatório**: o bot é fail-safe e, quando a variável está
vazia ou ausente, nenhum usuário é autorizado. Depois que os IDs são salvos em `/configuracoes/`,
a lista da tela passa a valer no lugar da variável, sem reiniciar o bot.

Comandos do bot:

- `/start` e `/novo` — cadastro conversacional de lançamento;
- `/lista` — últimos 10 lançamentos;
- `/inbox <texto>` (ou `/rascunho <texto>`) — cria um item da Inbox a partir de texto;
- enviar **foto** ou **documento** (PDF/PNG/JPG/WEBP) diretamente cria um item da Inbox,
  sem precisar de `/start` antes de cada comprovante.

Para rodar localmente sem Docker:

```bash
uv run python src/manage.py run_telegram_bot
```

## Inbox

A **Inbox** é a caixa de entrada de dados financeiros ainda não confirmados. Ela fica entre a
captura da informação e o lançamento definitivo:

```text
Comprovante -> Telegram -> InboxItem -> análise OpenAI/Gemini -> Inbox Web -> revisão humana -> EntryForm -> Entry
```

- O comprovante é salvo primeiro (`MEDIA_ROOT/inbox/AAAA/MM/`) e o bot responde na hora
  `📥 Comprovante recebido e salvo na Inbox.`; a IA roda depois, fora do caminho da resposta.
- A IA **apenas sugere**: nunca cria lançamentos, categorias ou centros de custo. Se o provedor
  falhar, o item continua pendente na Inbox (`ai_status = error`, `status = pending`).
- O lançamento (`Entry`) só é criado quando você clica em **Importar lançamento** em `/entries/inbox/`,
  usando o mesmo `EntryForm` da tela de lançamentos. A importação é transacional e idempotente.
- O arquivo original nunca é apagado: ao importar, uma cópia vira o `comprovante` do lançamento.
- Origens já previstas no modelo: `telegram`, `web`, `email`, `csv`, `api`, `other` (hoje só o
  Telegram alimenta a Inbox; novas origens chamam `create_inbox_item(source=...)`).

Telas: `/entries/inbox/` (lista com filtros Pendentes/Importados/Descartados/Com erro de IA) e
`/entries/inbox/<id>/` (revisão com preview do comprovante, sugestões editáveis, aviso de possível
duplicidade e formulário de importação).

### Provedor de IA

A análise da Inbox e a importação de faturas de cartão usam a mesma camada (`src/core/ai.py`):

```bash
AI_PROVIDER=gemini        # gemini | openai | anthropic (alias: claude)
AI_MODEL=                 # vazio usa o padrão do provedor
GEMINI_API_KEY=
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
```

Padrões por provedor: `gemini-2.5-flash`, `gpt-4.1`, `claude-sonnet-5`. OpenAI usa Structured
Outputs (JSON Schema); Gemini usa `response_mime_type=application/json` com schema; Anthropic
recebe o schema no prompt. Os IDs de categoria/centro de custo enviados ao modelo são apenas os
existentes no banco e são revalidados no backend.

O provedor e o modelo também podem ser escolhidos em `/configuracoes/`; a escolha salva na tela tem
prioridade sobre `AI_PROVIDER`/`AI_MODEL`. As chaves ficam somente no `.env`: a tela mostra apenas se
estão configuradas.

### Processamento assíncrono

O projeto não usa Celery/Redis/RQ. A análise roda em uma thread (`src/entries/tasks.py`) logo após
a resposta ao Telegram. A importação de fatura PDF e o reprocessamento da Inbox usam o mesmo
mecanismo e ficam registrados em `/configuracoes/`. Para depurar de forma síncrona, use `INBOX_TASKS_EAGER=true`. Quando houver
volume que justifique, basta trocar a implementação de `run_background` por uma task de fila —
nenhum handler ou view precisa mudar.

## Executando com Docker

```bash
cp .env.example .env
docker compose up --build
```

O serviço web utiliza `uv` dentro do container e depende do PostgreSQL 16 definido em `docker-compose.yml`.
O `docker-compose.yml` também sobe o serviço `telegram-bot`, usando as variáveis do `.env`.

## Estrutura principal

- `src/financeiro_project/` — configurações globais do Django, formulários compartilhados e URLs do projeto.
- `src/core/` — app com modelos compartilhados entre domínios (categorias e contas) e a camada de IA (`core/ai.py`).
- `src/entries/` — app responsável pelos lançamentos e pela Inbox (`services/inbox.py`, `services/inbox_ai.py`, `bot/inbox.py`, `views_inbox.py`).
- `src/cartao/` — app responsável por cartões de crédito e gastos parcelados.
- `src/investimentos/` — tipos de investimento e movimentações (aporte, resgate e rendimento); aportes e resgates são vinculados a uma conta.
- `src/tarefas/` — quadro de tarefas e sua API (`/api/tarefas/`, com sessão e CSRF).
- `src/configuracoes/` — preferências de IA, Telegram e fila, e histórico das tarefas em segundo plano.
- `src/templates/` — templates base, telas HTML e página de login.
- `src/static/` — ativos estáticos (CSS, imagens).

## Boas práticas

- Valores positivos representam recebimentos; valores negativos, pagamentos.
- Informe o mesmo sinal ao preencher o campo “Valor recebido/pago”.
- Use `uv run ruff check src` para garantir estilo e imports.
- Rode os testes com `uv run python src/manage.py test` (ou `docker compose exec web uv run python src/manage.py test`).
- Em ambiente Docker, aplique migrações com `docker compose exec web uv run python src/manage.py migrate`.

## Licença

Este projeto está licenciado sob a [Creative Commons Attribution-ShareAlike 4.0 International](LICENSE) (CC BY-SA 4.0). Você pode reutilizar e adaptar, desde que forneça crédito e compartilhe contribuições derivadas sob a mesma licença.
