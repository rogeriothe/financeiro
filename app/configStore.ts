export type AIProviderId = "gemini" | "openai" | "anthropic";
export type TaskExecutionMode = "async" | "eager";

export interface AIModelOption {
  id: string;
  label: string;
}

export interface AIProviderMeta {
  id: AIProviderId;
  label: string;
  envManagedOnly: boolean;
  envVarName: string;
  models: AIModelOption[];
}

export const AI_PROVIDERS: Record<AIProviderId, AIProviderMeta> = {
  gemini: {
    id: "gemini",
    label: "Gemini (Google AI)",
    envManagedOnly: true,
    envVarName: "GEMINI_API_KEY",
    models: [
      { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen (Recomendado · PDF nativo)" },
      { id: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash Lite (Mais rápido)" },
    ],
  },
  openai: {
    id: "openai",
    label: "OpenAI",
    envManagedOnly: false,
    envVarName: "OPENAI_API_KEY",
    models: [
      { id: "gpt-4o-mini", label: "GPT-4o mini (Econômico)" },
      { id: "gpt-4o", label: "GPT-4o (Alta precisão)" },
    ],
  },
  anthropic: {
    id: "anthropic",
    label: "Anthropic (Claude)",
    envManagedOnly: false,
    envVarName: "ANTHROPIC_API_KEY",
    models: [
      { id: "claude-sonnet-4-20250514", label: "Claude Sonnet 4 (Alta precisão)" },
      { id: "claude-3-5-haiku-latest", label: "Claude 3.5 Haiku (Mais rápido)" },
    ],
  },
};

export const AI_PROVIDER_LIST: AIProviderMeta[] = [
  AI_PROVIDERS.gemini,
  AI_PROVIDERS.openai,
  AI_PROVIDERS.anthropic,
];

export interface SecretStatus {
  configured: boolean;
  source: "env" | "session" | "none";
  masked: string | null;
}

export interface TelegramTestResult {
  ok: boolean;
  message: string;
  botUsername?: string;
  botName?: string;
  testedAt: string;
}

function maskSecret(secret: string): string {
  const trimmed = secret.trim();
  if (!trimmed) return "";
  if (trimmed.length <= 6) return "••••";
  return `••••${trimmed.slice(-4)}`;
}

function parseProvider(raw: string | undefined): AIProviderId {
  const normalized = String(raw ?? "").trim().toLowerCase();
  if (normalized === "openai" || normalized === "anthropic" || normalized === "gemini") {
    return normalized;
  }
  return "gemini";
}

function defaultModelFor(provider: AIProviderId): string {
  return AI_PROVIDERS[provider].models[0].id;
}

function resolveModel(provider: AIProviderId, candidate: string | undefined): string {
  const trimmed = String(candidate ?? "").trim();
  if (trimmed && AI_PROVIDERS[provider].models.some((m) => m.id === trimmed)) {
    return trimmed;
  }
  return defaultModelFor(provider);
}

export function parseTelegramAllowedIds(raw: string): { ids: string[]; invalid: string[] } {
  const tokens = raw
    .split(/[\s,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const validSet = new Set<string>();
  const invalid: string[] = [];
  for (const token of tokens) {
    if (/^\d{4,20}$/.test(token)) {
      validSet.add(token);
    } else {
      invalid.push(token);
    }
  }
  return { ids: Array.from(validSet), invalid };
}

class AppConfigStore {
  private aiProvider: AIProviderId;
  private aiModel: string;

  // Session overrides kept strictly in server memory (never written to disk or returned to browser)
  private openaiKeyOverride: string | null = null;
  private anthropicKeyOverride: string | null = null;
  private telegramTokenOverride: string | null = null;

  private telegramEnabled: boolean;
  private telegramAllowedIds: string[];
  private lastTelegramTest: TelegramTestResult | null = null;

  private taskMode: TaskExecutionMode;

  constructor() {
    this.aiProvider = parseProvider(process.env.AI_PROVIDER);
    this.aiModel = resolveModel(this.aiProvider, process.env.AI_MODEL);

    const envIds = parseTelegramAllowedIds(process.env.TELEGRAM_ALLOWED_USER_IDS ?? "");
    this.telegramAllowedIds = envIds.ids;
    this.telegramEnabled = Boolean((process.env.TELEGRAM_BOT_TOKEN ?? "").trim());

    this.taskMode =
      String(process.env.INBOX_TASKS_EAGER ?? "").trim().toLowerCase() === "true"
        ? "eager"
        : "async";
  }

  getActiveAI(): { provider: AIProviderId; model: string } {
    return { provider: this.aiProvider, model: this.aiModel };
  }

  getProviderApiKey(provider: AIProviderId): string {
    if (provider === "gemini") {
      return (process.env.GEMINI_API_KEY ?? "").trim();
    }
    if (provider === "openai") {
      return (this.openaiKeyOverride ?? process.env.OPENAI_API_KEY ?? "").trim();
    }
    return (this.anthropicKeyOverride ?? process.env.ANTHROPIC_API_KEY ?? "").trim();
  }

  getProviderSecretStatus(provider: AIProviderId): SecretStatus {
    if (provider === "gemini") {
      const envVal = (process.env.GEMINI_API_KEY ?? "").trim();
      return envVal
        ? { configured: true, source: "env", masked: null }
        : { configured: false, source: "none", masked: null };
    }
    const override = provider === "openai" ? this.openaiKeyOverride : this.anthropicKeyOverride;
    if (override) {
      return { configured: true, source: "session", masked: maskSecret(override) };
    }
    const envVal = (
      provider === "openai" ? process.env.OPENAI_API_KEY : process.env.ANTHROPIC_API_KEY
    )?.trim();
    if (envVal) {
      return { configured: true, source: "env", masked: maskSecret(envVal) };
    }
    return { configured: false, source: "none", masked: null };
  }

  updateAIConfig(params: {
    provider: AIProviderId;
    model?: string;
    openaiApiKey?: string;
    clearOpenaiKey?: boolean;
    anthropicApiKey?: string;
    clearAnthropicKey?: boolean;
  }): void {
    this.aiProvider = params.provider;
    this.aiModel = resolveModel(params.provider, params.model);

    if (params.clearOpenaiKey) {
      this.openaiKeyOverride = null;
    } else if (params.openaiApiKey && params.openaiApiKey.trim()) {
      this.openaiKeyOverride = params.openaiApiKey.trim();
    }

    if (params.clearAnthropicKey) {
      this.anthropicKeyOverride = null;
    } else if (params.anthropicApiKey && params.anthropicApiKey.trim()) {
      this.anthropicKeyOverride = params.anthropicApiKey.trim();
    }
  }

  getTelegramToken(): string {
    return (this.telegramTokenOverride ?? process.env.TELEGRAM_BOT_TOKEN ?? "").trim();
  }

  getTelegramSecretStatus(): SecretStatus {
    if (this.telegramTokenOverride) {
      return {
        configured: true,
        source: "session",
        masked: maskSecret(this.telegramTokenOverride),
      };
    }
    const envVal = (process.env.TELEGRAM_BOT_TOKEN ?? "").trim();
    if (envVal) {
      return { configured: true, source: "env", masked: maskSecret(envVal) };
    }
    return { configured: false, source: "none", masked: null };
  }

  updateTelegramConfig(params: {
    enabled: boolean;
    botToken?: string;
    clearBotToken?: boolean;
    allowedUserIds: string[];
  }): void {
    this.telegramEnabled = params.enabled;
    this.telegramAllowedIds = params.allowedUserIds;
    if (params.clearBotToken) {
      this.telegramTokenOverride = null;
      this.lastTelegramTest = null;
    } else if (params.botToken && params.botToken.trim()) {
      this.telegramTokenOverride = params.botToken.trim();
      this.lastTelegramTest = null;
    }
  }

  setLastTelegramTest(result: TelegramTestResult): void {
    this.lastTelegramTest = result;
  }

  getTaskExecutionMode(): TaskExecutionMode {
    return this.taskMode;
  }

  setTaskExecutionMode(mode: TaskExecutionMode): void {
    this.taskMode = mode;
  }

  getPublicSnapshot() {
    return {
      ai_provider: this.aiProvider,
      ai_model: this.aiModel,
      providers: AI_PROVIDER_LIST,
      provider_models_json: JSON.stringify(
        Object.fromEntries(AI_PROVIDER_LIST.map((p) => [p.id, p.models]))
      ),
      secrets: {
        gemini: this.getProviderSecretStatus("gemini"),
        openai: this.getProviderSecretStatus("openai"),
        anthropic: this.getProviderSecretStatus("anthropic"),
      },
      telegram: {
        enabled: this.telegramEnabled,
        secret: this.getTelegramSecretStatus(),
        allowed_user_ids: this.telegramAllowedIds,
        allowed_user_ids_text: this.telegramAllowedIds.join(", "),
        last_test: this.lastTelegramTest,
      },
      task_mode: this.taskMode,
    };
  }
}

export const configStore = new AppConfigStore();
