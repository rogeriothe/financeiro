import { GoogleGenAI } from "@google/genai";
import { AIProviderId, configStore, TelegramTestResult } from "../configStore.js";
import { round2, todayISO } from "../helpers.js";
import { Category, PAYMENT_METHODS, PaymentMethod } from "../store.js";

export interface ExtractedInvoiceItem {
  data_compra: string; // YYYY-MM-DDTHH:mm:ss
  descricao: string;
  valor_total: number;
  parcela_atual: number;
  total_parcelas: number;
  categoria_id: number;
  observacao: string;
}

export interface ExtractedInboxSuggestion {
  description: string;
  recipient_name: string;
  amount: number | null;
  transaction_date: string | null;
  transaction_type: "" | "expense" | "income";
  payment_method: "" | PaymentMethod;
  category_id: number | null;
  confidence: number;
}

function createGeminiClient(apiKey: string): GoogleGenAI {
  return new GoogleGenAI({
    apiKey,
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
}

function stripMarkdownFences(raw: string): string {
  const trimmed = raw.trim();
  const match = /^```(?:json)?\s*([\s\S]*?)\s*```$/i.exec(trimmed);
  return match ? match[1].trim() : trimmed;
}

function parseJsonSafely<T>(raw: string): T {
  const cleaned = stripMarkdownFences(raw);
  try {
    return JSON.parse(cleaned) as T;
  } catch {
    const start = cleaned.indexOf("{");
    const end = cleaned.lastIndexOf("}");
    if (start !== -1 && end > start) {
      return JSON.parse(cleaned.slice(start, end + 1)) as T;
    }
    throw new Error("O provedor de IA não retornou um JSON válido.");
  }
}

function matchCategory(suggested: unknown, categories: Category[]): number {
  const fallbackId = categories[0]?.id ?? 1;
  const query = String(suggested ?? "")
    .trim()
    .toLowerCase();
  if (!query) return fallbackId;

  const exact = categories.find((c) => c.description.toLowerCase() === query);
  if (exact) return exact.id;

  const partial = categories.find(
    (c) =>
      c.description.toLowerCase().includes(query) ||
      query.includes(c.description.toLowerCase())
  );
  return partial ? partial.id : fallbackId;
}

function assertProviderKey(provider: AIProviderId): string {
  const key = configStore.getProviderApiKey(provider);
  if (!key) {
    if (provider === "gemini") {
      throw new Error(
        "Chave do Gemini não encontrada no servidor. Verifique Settings > Secrets antes de importar."
      );
    }
    const label = provider === "openai" ? "OpenAI" : "Anthropic";
    throw new Error(
      `Chave da API da ${label} não configurada. Acesse Configurações para informar a chave ou troque o provedor para Gemini.`
    );
  }
  return key;
}

function normalizeIsoDate(raw: unknown): string {
  const str = String(raw ?? "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(str)) return str;
  const br = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(str);
  if (br) return `${br[3]}-${br[2]}-${br[1]}`;
  return todayISO();
}

const INVOICE_JSON_SCHEMA = {
  type: "object",
  properties: {
    items: {
      type: "array",
      description: "Lista de compras e lançamentos encontrados na fatura do cartão de crédito.",
      items: {
        type: "object",
        properties: {
          data_compra: {
            type: "string",
            description: "Data da compra no formato YYYY-MM-DD.",
          },
          descricao: {
            type: "string",
            description: "Nome do estabelecimento ou descrição da compra.",
          },
          valor_total: {
            type: "number",
            description: "Valor positivo em reais (BRL) cobrado na fatura.",
          },
          parcela_atual: {
            type: "integer",
            description: "Número da parcela atual (1 se à vista).",
          },
          total_parcelas: {
            type: "integer",
            description: "Total de parcelas da compra (1 se à vista).",
          },
          categoria_sugerida: {
            type: "string",
            description: "Nome exato de uma das categorias disponíveis.",
          },
          observacao: {
            type: "string",
            description: "Observação curta opcional (cidade ou detalhe relevante).",
          },
        },
        required: [
          "data_compra",
          "descricao",
          "valor_total",
          "parcela_atual",
          "total_parcelas",
          "categoria_sugerida",
        ],
      },
    },
  },
  required: ["items"],
};

async function callGeminiPdfExtraction(
  apiKey: string,
  model: string,
  pdfBase64: string,
  prompt: string
): Promise<string> {
  const ai = createGeminiClient(apiKey);
  const interaction = await ai.interactions.create({
    model,
    system_instruction:
      "Você é um assistente financeiro especializado em extrair lançamentos de faturas brasileiras de cartão de crédito em PDF. Ignore linhas de pagamento da fatura anterior, juros totais de resumo e cabeçalhos; retorne apenas compras/despesas reais em JSON válido.",
    input: [
      {
        type: "document",
        mime_type: "application/pdf",
        data: pdfBase64,
      },
      {
        type: "text",
        text: prompt,
      },
    ],
    response_format: {
      type: "text",
      mime_type: "application/json",
      schema: INVOICE_JSON_SCHEMA,
    },
    store: false,
  });

  const output = interaction.output_text?.trim();
  if (!output) {
    throw new Error("O Gemini não retornou texto na leitura da fatura.");
  }
  return output;
}

async function callAnthropicPdfExtraction(
  apiKey: string,
  model: string,
  pdfBase64: string,
  prompt: string
): Promise<string> {
  const response = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "x-api-key": apiKey,
      "anthropic-version": "2023-06-01",
    },
    body: JSON.stringify({
      model,
      max_tokens: 4096,
      system:
        "Você extrai lançamentos de faturas brasileiras de cartão de crédito. Responda APENAS com JSON válido no formato {\"items\": [...]} sem markdown.",
      messages: [
        {
          role: "user",
          content: [
            {
              type: "document",
              source: {
                type: "base64",
                media_type: "application/pdf",
                data: pdfBase64,
              },
            },
            {
              type: "text",
              text: prompt,
            },
          ],
        },
      ],
    }),
    signal: AbortSignal.timeout(45_000),
  });

  if (!response.ok) {
    const errText = await response.text().catch(() => "");
    throw new Error(`Erro na API da Anthropic (HTTP ${response.status}): ${errText.slice(0, 180)}`);
  }

  const data = (await response.json()) as {
    content?: Array<{ type?: string; text?: string }>;
  };
  const text = (data.content ?? [])
    .filter((b) => b.type === "text" && b.text)
    .map((b) => b.text)
    .join("\n")
    .trim();
  if (!text) {
    throw new Error("A API da Anthropic retornou resposta vazia.");
  }
  return text;
}

async function callOpenAIPdfExtraction(
  apiKey: string,
  model: string,
  pdfBase64: string,
  filename: string,
  prompt: string
): Promise<string> {
  const response = await fetch("https://api.openai.com/v1/responses", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      model,
      instructions:
        "Você extrai lançamentos de faturas brasileiras de cartão de crédito. Responda apenas com JSON válido contendo a chave 'items'.",
      input: [
        {
          role: "user",
          content: [
            {
              type: "input_file",
              filename: filename || "fatura.pdf",
              file_data: `data:application/pdf;base64,${pdfBase64}`,
            },
            {
              type: "input_text",
              text: prompt,
            },
          ],
        },
      ],
      text: {
        format: { type: "json_object" },
      },
    }),
    signal: AbortSignal.timeout(45_000),
  });

  if (!response.ok) {
    const errText = await response.text().catch(() => "");
    throw new Error(`Erro na API da OpenAI (HTTP ${response.status}): ${errText.slice(0, 180)}`);
  }

  const data = (await response.json()) as {
    output_text?: string;
    output?: Array<{ content?: Array<{ type?: string; text?: string }> }>;
  };

  let text = data.output_text?.trim() ?? "";
  if (!text && Array.isArray(data.output)) {
    text = data.output
      .flatMap((o) => o.content ?? [])
      .filter((c) => typeof c.text === "string")
      .map((c) => c.text)
      .join("\n")
      .trim();
  }
  if (!text) {
    throw new Error("A API da OpenAI retornou resposta vazia.");
  }
  return text;
}

export async function extractCreditCardInvoiceFromPdf(params: {
  pdfBuffer: Buffer;
  filename: string;
  categories: Category[];
}): Promise<{ provider: AIProviderId; model: string; items: ExtractedInvoiceItem[] }> {
  const { provider, model } = configStore.getActiveAI();
  const apiKey = assertProviderKey(provider);

  const categoryNames = params.categories.map((c) => c.description).join(", ");
  const prompt = [
    "Analise o PDF desta fatura de cartão de crédito e extraia cada compra/gasto listado.",
    `Categorias disponíveis: ${categoryNames || "Outros"}.`,
    "Retorne um objeto JSON com o formato exato:",
    '{"items":[{"data_compra":"YYYY-MM-DD","descricao":"Nome da compra","valor_total":123.45,"parcela_atual":1,"total_parcelas":1,"categoria_sugerida":"Categoria","observacao":""}]}',
    "Regras:",
    "- Use valores positivos em reais (ex.: 89.90) para valor_total.",
    "- Se a compra for parcelada (ex.: 2/6), informe parcela_atual=2 e total_parcelas=6.",
    "- Não inclua linhas de 'Pagamento recebido', 'Saldo anterior' ou 'Total da fatura'.",
  ].join("\n");

  const pdfBase64 = params.pdfBuffer.toString("base64");

  let rawJson: string;
  if (provider === "gemini") {
    rawJson = await callGeminiPdfExtraction(apiKey, model, pdfBase64, prompt);
  } else if (provider === "anthropic") {
    rawJson = await callAnthropicPdfExtraction(apiKey, model, pdfBase64, prompt);
  } else {
    rawJson = await callOpenAIPdfExtraction(apiKey, model, pdfBase64, params.filename, prompt);
  }

  const parsed = parseJsonSafely<{ items?: Array<Record<string, unknown>> }>(rawJson);
  const rawItems = Array.isArray(parsed.items) ? parsed.items : [];

  const cleaned: ExtractedInvoiceItem[] = [];
  for (const item of rawItems) {
    const descricao = String(item.descricao ?? "").trim();
    const valorNum = Number(String(item.valor_total ?? "").replace(",", "."));
    if (!descricao || Number.isNaN(valorNum) || valorNum <= 0) continue;

    const totalParcelasRaw = Number(item.total_parcelas ?? 1);
    const total_parcelas =
      Number.isInteger(totalParcelasRaw) && totalParcelasRaw >= 1 && totalParcelasRaw <= 60
        ? totalParcelasRaw
        : 1;
    const parcelaAtualRaw = Number(item.parcela_atual ?? 1);
    const parcela_atual =
      Number.isInteger(parcelaAtualRaw) && parcelaAtualRaw >= 1 && parcelaAtualRaw <= total_parcelas
        ? parcelaAtualRaw
        : 1;

    const isoDay = normalizeIsoDate(item.data_compra);
    cleaned.push({
      data_compra: `${isoDay}T12:00:00`,
      descricao: descricao.slice(0, 120),
      valor_total: round2(Math.abs(valorNum)),
      parcela_atual,
      total_parcelas,
      categoria_id: matchCategory(item.categoria_sugerida, params.categories),
      observacao: String(item.observacao ?? "").trim().slice(0, 240),
    });
  }

  if (cleaned.length === 0) {
    throw new Error("Nenhum gasto válido foi identificado no PDF enviado.");
  }

  return { provider, model, items: cleaned };
}

const INBOX_JSON_SCHEMA = {
  type: "object",
  properties: {
    description: { type: "string" },
    recipient_name: { type: "string" },
    amount: { type: "number" },
    transaction_date: { type: "string" },
    transaction_type: { type: "string", enum: ["expense", "income"] },
    payment_method: { type: "string", enum: ["PIX", "Espécie", "Crédito", "Débito"] },
    categoria_sugerida: { type: "string" },
    confidence: { type: "number" },
  },
  required: ["description", "transaction_type", "confidence"],
};

export async function analyzeInboxTextWithAI(params: {
  text: string;
  filename: string;
  categories: Category[];
}): Promise<{ provider: AIProviderId; model: string; suggestion: ExtractedInboxSuggestion }> {
  const { provider, model } = configStore.getActiveAI();
  const apiKey = assertProviderKey(provider);

  const categoryNames = params.categories.map((c) => c.description).join(", ");
  const prompt = [
    "Extraia os dados financeiros da mensagem/comprovante abaixo para lançamento pessoal.",
    `Arquivo: ${params.filename || "sem arquivo"}`,
    `Conteúdo: ${params.text || "sem texto"}`,
    `Categorias disponíveis: ${categoryNames || "Outros"}`,
    "Retorne apenas JSON com: description, recipient_name, amount (número positivo), transaction_date (YYYY-MM-DD), transaction_type ('expense' ou 'income'), payment_method ('PIX', 'Espécie', 'Crédito' ou 'Débito'), categoria_sugerida, confidence (0 a 1).",
  ].join("\n");

  let rawJson = "";
  if (provider === "gemini") {
    const ai = createGeminiClient(apiKey);
    const interaction = await ai.interactions.create({
      model,
      input: prompt,
      response_format: {
        type: "text",
        mime_type: "application/json",
        schema: INBOX_JSON_SCHEMA,
      },
      store: false,
    });
    rawJson = interaction.output_text?.trim() || "";
  } else if (provider === "anthropic") {
    const response = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-api-key": apiKey,
        "anthropic-version": "2023-06-01",
      },
      body: JSON.stringify({
        model,
        max_tokens: 1024,
        system: "Responda apenas com JSON válido sem markdown.",
        messages: [{ role: "user", content: prompt }],
      }),
      signal: AbortSignal.timeout(30_000),
    });
    if (!response.ok) {
      throw new Error(`Erro na API da Anthropic (HTTP ${response.status}).`);
    }
    const data = (await response.json()) as {
      content?: Array<{ type?: string; text?: string }>;
    };
    rawJson = (data.content ?? [])
      .filter((b) => b.type === "text" && b.text)
      .map((b) => b.text)
      .join("\n");
  } else {
    const response = await fetch("https://api.openai.com/v1/responses", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${apiKey}`,
      },
      body: JSON.stringify({
        model,
        input: prompt,
        text: { format: { type: "json_object" } },
      }),
      signal: AbortSignal.timeout(30_000),
    });
    if (!response.ok) {
      throw new Error(`Erro na API da OpenAI (HTTP ${response.status}).`);
    }
    const data = (await response.json()) as {
      output_text?: string;
      output?: Array<{ content?: Array<{ text?: string }> }>;
    };
    rawJson =
      data.output_text?.trim() ||
      (data.output ?? [])
        .flatMap((o) => o.content ?? [])
        .map((c) => c.text ?? "")
        .join("\n");
  }

  if (!rawJson) {
    throw new Error("O provedor de IA não retornou resposta para o item da Inbox.");
  }

  const parsed = parseJsonSafely<Record<string, unknown>>(rawJson);
  const amountNum = Number(String(parsed.amount ?? "").replace(",", "."));
  const pmRaw = String(parsed.payment_method ?? "").trim();
  const txType =
    parsed.transaction_type === "income" || parsed.transaction_type === "expense"
      ? parsed.transaction_type
      : "";
  const confidenceNum = Number(parsed.confidence ?? 0.8);

  return {
    provider,
    model,
    suggestion: {
      description: String(parsed.description ?? "").trim().slice(0, 120),
      recipient_name: String(parsed.recipient_name ?? "").trim().slice(0, 120),
      amount: !Number.isNaN(amountNum) && amountNum > 0 ? round2(amountNum) : null,
      transaction_date: parsed.transaction_date ? normalizeIsoDate(parsed.transaction_date) : null,
      transaction_type: txType,
      payment_method: PAYMENT_METHODS.includes(pmRaw as PaymentMethod) ? (pmRaw as PaymentMethod) : "",
      category_id: matchCategory(parsed.categoria_sugerida, params.categories),
      confidence:
        !Number.isNaN(confidenceNum) && confidenceNum >= 0 && confidenceNum <= 1
          ? round2(confidenceNum)
          : 0.85,
    },
  };
}

export async function testTelegramBotConnection(token: string): Promise<TelegramTestResult> {
  const testedAt = new Date().toISOString();
  const cleanToken = token.trim();
  if (!cleanToken) {
    return {
      ok: false,
      message: "Nenhum token do bot do Telegram configurado.",
      testedAt,
    };
  }
  if (!/^\d{5,15}:[A-Za-z0-9_-]{20,100}$/.test(cleanToken)) {
    return {
      ok: false,
      message: "Formato de token inválido. O token deve seguir o padrão 123456789:ABCdef...",
      testedAt,
    };
  }

  try {
    const url = `https://api.telegram.org/bot${encodeURIComponent(cleanToken)}/getMe`;
    const response = await fetch(url, {
      method: "GET",
      signal: AbortSignal.timeout(10_000),
    });

    const data = (await response.json().catch(() => null)) as {
      ok?: boolean;
      description?: string;
      result?: { username?: string; first_name?: string };
    } | null;

    if (!response.ok || !data?.ok || !data.result) {
      return {
        ok: false,
        message: data?.description
          ? `Telegram recusou a conexão: ${data.description}`
          : `Falha ao validar token no Telegram (HTTP ${response.status}).`,
        testedAt,
      };
    }

    const botUsername = data.result.username ? `@${data.result.username}` : "";
    const botName = data.result.first_name || "Bot";
    return {
      ok: true,
      message: `Conexão confirmada com ${botName}${botUsername ? ` (${botUsername})` : ""}.`,
      botUsername: botUsername || undefined,
      botName,
      testedAt,
    };
  } catch (err) {
    const isTimeout = err instanceof Error && err.name === "TimeoutError";
    return {
      ok: false,
      message: isTimeout
        ? "Tempo esgotado ao conectar na API do Telegram."
        : "Não foi possível alcançar a API do Telegram a partir deste servidor.",
      testedAt,
    };
  }
}
