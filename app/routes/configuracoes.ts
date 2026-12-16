import { Request, Response, Router } from "express";
import {
  AI_PROVIDERS,
  AIProviderId,
  configStore,
  parseTelegramAllowedIds,
  TaskExecutionMode,
} from "../configStore.js";
import { testTelegramBotConnection } from "../services/aiInvoice.js";
import { taskRunner } from "../tasks.js";

export const configuracoesRouter = Router();

function addFlash(req: Request, tags: "success" | "danger" | "warning" | "info", text: string): void {
  if (!req.session.messages) req.session.messages = [];
  req.session.messages.push({ tags, text });
}

// GET /configuracoes/
configuracoesRouter.get("/", (_req: Request, res: Response) => {
  res.render("configuracoes/index", {
    title: "Configurações",
    config: configStore.getPublicSnapshot(),
    recent_tasks: taskRunner.listTasks(15),
  });
});

// POST /configuracoes/ia/
configuracoesRouter.post("/ia/", (req: Request, res: Response) => {
  const rawProvider = String(req.body.ai_provider ?? "").trim().toLowerCase();
  const provider: AIProviderId =
    rawProvider === "openai" || rawProvider === "anthropic" || rawProvider === "gemini"
      ? rawProvider
      : "gemini";
  const model = String(req.body.ai_model ?? "").trim();

  const openaiApiKey = String(req.body.openai_api_key ?? "").trim();
  const clearOpenaiKey = req.body.clear_openai_key === "1";
  const anthropicApiKey = String(req.body.anthropic_api_key ?? "").trim();
  const clearAnthropicKey = req.body.clear_anthropic_key === "1";

  configStore.updateAIConfig({
    provider,
    model,
    openaiApiKey,
    clearOpenaiKey,
    anthropicApiKey,
    clearAnthropicKey,
  });

  const active = configStore.getActiveAI();
  addFlash(
    req,
    "success",
    `Configurações de IA salvas (${AI_PROVIDERS[active.provider].label} · ${active.model}).`
  );
  res.redirect("/configuracoes/");
});

// POST /configuracoes/telegram/
configuracoesRouter.post("/telegram/", (req: Request, res: Response) => {
  const enabled = req.body.telegram_enabled === "on" || req.body.telegram_enabled === "1";
  const botToken = String(req.body.telegram_bot_token ?? "").trim();
  const clearBotToken = req.body.clear_telegram_token === "1";
  const rawAllowedIds = String(req.body.telegram_allowed_user_ids ?? "");

  const { ids, invalid } = parseTelegramAllowedIds(rawAllowedIds);
  if (invalid.length > 0) {
    addFlash(
      req,
      "danger",
      `IDs inválidos ignorados (${invalid.slice(0, 3).join(", ")}). Informe apenas IDs numéricos do Telegram separados por vírgula.`
    );
    res.redirect("/configuracoes/");
    return;
  }

  configStore.updateTelegramConfig({
    enabled,
    botToken,
    clearBotToken,
    allowedUserIds: ids,
  });

  addFlash(req, "success", "Configurações do Telegram salvas com sucesso.");
  res.redirect("/configuracoes/");
});

// POST /configuracoes/telegram/test/
configuracoesRouter.post("/telegram/test/", async (req: Request, res: Response) => {
  const token = configStore.getTelegramToken();
  const result = await testTelegramBotConnection(token);
  configStore.setLastTelegramTest(result);
  addFlash(req, result.ok ? "success" : "danger", result.message);
  res.redirect("/configuracoes/");
});

// POST /configuracoes/tarefas/mode/
configuracoesRouter.post("/tarefas/mode/", (req: Request, res: Response) => {
  const rawMode = String(req.body.task_mode ?? "").trim();
  const mode: TaskExecutionMode = rawMode === "eager" ? "eager" : "async";
  configStore.setTaskExecutionMode(mode);
  addFlash(
    req,
    "success",
    mode === "async"
      ? "Fila nativa configurada para execução assíncrona em segundo plano."
      : "Fila nativa configurada para execução imediata (síncrona)."
  );
  res.redirect("/configuracoes/");
});

// GET /configuracoes/tarefas/ (JSON status)
configuracoesRouter.get("/tarefas/", (_req: Request, res: Response) => {
  res.json({
    mode: configStore.getTaskExecutionMode(),
    tasks: taskRunner.listTasks(20),
  });
});

// GET /configuracoes/tarefas/:id/ (JSON single task polling)
configuracoesRouter.get("/tarefas/:id/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const task = Number.isInteger(id) ? taskRunner.getTask(id) : undefined;
  if (!task) {
    res.status(404).json({ error: "Tarefa não encontrada." });
    return;
  }
  res.json(task);
});
