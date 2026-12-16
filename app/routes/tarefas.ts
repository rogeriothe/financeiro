import { Request, Response, Router } from "express";
import { store } from "../store.js";

export const tarefasPageRouter = Router();
export const tarefasApiRouter = Router();

tarefasPageRouter.get("/", (_req: Request, res: Response) => {
  res.render("tarefas/tarefas_board", { title: "Tarefas" });
});

tarefasApiRouter.get("/lists", (_req: Request, res: Response) => {
  const lists = [...store.taskLists].sort((a, b) => a.created_at.localeCompare(b.created_at));
  res.json(lists);
});

tarefasApiRouter.post("/lists", (req: Request, res: Response) => {
  const name = String(req.query.name ?? req.body?.name ?? "").trim();
  if (!name) {
    res.status(400).json({ error: "Nome da lista é obrigatório." });
    return;
  }
  const list = store.createTaskList(name);
  res.json(list);
});

tarefasApiRouter.put("/lists/:listId", (req: Request, res: Response) => {
  const listId = Number(req.params.listId);
  const name = String(req.body?.name ?? "").trim();
  if (!name) {
    res.status(400).json({ error: "Nome da lista é obrigatório." });
    return;
  }
  const updated = store.updateTaskList(listId, name);
  if (!updated) {
    res.status(404).json({ error: "Lista não encontrada." });
    return;
  }
  res.json(updated);
});

tarefasApiRouter.delete("/lists/:listId", (req: Request, res: Response) => {
  const ok = store.deleteTaskList(Number(req.params.listId));
  if (!ok) {
    res.status(404).json({ error: "Lista não encontrada." });
    return;
  }
  res.json({ success: true });
});

tarefasApiRouter.get("/tasks", (_req: Request, res: Response) => {
  const tasks = [...store.tasks].sort((a, b) =>
    a.order !== b.order ? a.order - b.order : b.created_at.localeCompare(a.created_at)
  );
  res.json(tasks);
});

tarefasApiRouter.post("/tasks", (req: Request, res: Response) => {
  const taskListId = Number(req.body?.task_list_id);
  const title = String(req.body?.title ?? "").trim();
  const description = String(req.body?.description ?? "").trim();
  if (!Number.isInteger(taskListId) || !title) {
    res.status(400).json({ error: "Lista e título são obrigatórios." });
    return;
  }
  const task = store.createTask(taskListId, title, description);
  if (!task) {
    res.status(404).json({ error: "Lista não encontrada." });
    return;
  }
  res.json(task);
});

tarefasApiRouter.put("/tasks/:taskId", (req: Request, res: Response) => {
  const taskId = Number(req.params.taskId);
  const patch: { title?: string; description?: string; is_completed?: boolean } = {};
  if (req.body?.title !== undefined) patch.title = String(req.body.title).trim();
  if (req.body?.description !== undefined) patch.description = String(req.body.description);
  if (req.body?.is_completed !== undefined) patch.is_completed = Boolean(req.body.is_completed);

  const updated = store.updateTask(taskId, patch);
  if (!updated) {
    res.status(404).json({ error: "Tarefa não encontrada." });
    return;
  }
  res.json(updated);
});

tarefasApiRouter.delete("/tasks/:taskId", (req: Request, res: Response) => {
  const ok = store.deleteTask(Number(req.params.taskId));
  if (!ok) {
    res.status(404).json({ error: "Tarefa não encontrada." });
    return;
  }
  res.json({ success: true });
});

tarefasApiRouter.post("/tasks/reorder", (req: Request, res: Response) => {
  const taskId = Number(req.body?.task_id);
  const taskListId = Number(req.body?.task_list_id);
  const newOrder = Number(req.body?.new_order ?? 0);
  const ok = store.reorderTask(taskId, taskListId, newOrder);
  if (!ok) {
    res.status(404).json({ error: "Tarefa ou lista não encontrada." });
    return;
  }
  res.json({ success: true });
});
