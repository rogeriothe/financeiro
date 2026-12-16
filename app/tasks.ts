import { configStore } from "./configStore.js";

export type TaskStatus = "queued" | "running" | "succeeded" | "failed";
export type TaskKind = "pdf_import" | "inbox_ai";

export interface BackgroundTaskRecord {
  id: number;
  kind: TaskKind;
  kind_label: string;
  title: string;
  provider: string;
  model: string;
  status: TaskStatus;
  summary: string;
  error: string;
  result_count: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
}

const KIND_LABELS: Record<TaskKind, string> = {
  pdf_import: "Importação de fatura PDF",
  inbox_ai: "Análise de item da Inbox",
};

const MAX_TASK_HISTORY = 40;

class NativeTaskRunner {
  private nextId = 1;
  private tasks: BackgroundTaskRecord[] = [];

  private async runRecord(
    task: BackgroundTaskRecord,
    handler: () => Promise<{ summary: string; resultCount?: number }>
  ): Promise<void> {
    const startMs = Date.now();
    task.status = "running";
    task.started_at = new Date(startMs).toISOString();

    try {
      const result = await handler();
      const endMs = Date.now();
      task.status = "succeeded";
      task.summary = result.summary;
      task.result_count = result.resultCount ?? 0;
      task.error = "";
      task.finished_at = new Date(endMs).toISOString();
      task.duration_ms = Math.max(1, endMs - startMs);
    } catch (err) {
      const endMs = Date.now();
      const message = err instanceof Error ? err.message : "Erro inesperado ao executar tarefa.";
      task.status = "failed";
      task.error = message.slice(0, 400);
      task.summary = "";
      task.finished_at = new Date(endMs).toISOString();
      task.duration_ms = Math.max(1, endMs - startMs);
    }
  }

  async enqueue(params: {
    kind: TaskKind;
    title: string;
    provider: string;
    model: string;
    handler: () => Promise<{ summary: string; resultCount?: number }>;
  }): Promise<BackgroundTaskRecord> {
    const task: BackgroundTaskRecord = {
      id: this.nextId++,
      kind: params.kind,
      kind_label: KIND_LABELS[params.kind],
      title: params.title,
      provider: params.provider,
      model: params.model,
      status: "queued",
      summary: "",
      error: "",
      result_count: 0,
      created_at: new Date().toISOString(),
      started_at: null,
      finished_at: null,
      duration_ms: null,
    };

    this.tasks.unshift(task);
    if (this.tasks.length > MAX_TASK_HISTORY) {
      this.tasks.length = MAX_TASK_HISTORY;
    }

    if (configStore.getTaskExecutionMode() === "eager") {
      await this.runRecord(task, params.handler);
    } else {
      setImmediate(() => {
        void this.runRecord(task, params.handler);
      });
    }

    return task;
  }

  getTask(id: number): BackgroundTaskRecord | undefined {
    return this.tasks.find((t) => t.id === id);
  }

  listTasks(limit = 20): BackgroundTaskRecord[] {
    return this.tasks.slice(0, limit);
  }
}

export const taskRunner = new NativeTaskRunner();
