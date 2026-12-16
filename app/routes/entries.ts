import { Request, Response, Router } from "express";
import multer from "multer";
import { AI_PROVIDERS, configStore } from "../configStore.js";
import { buildQueryString, paginate, round2, todayISO } from "../helpers.js";
import { analyzeInboxTextWithAI } from "../services/aiInvoice.js";
import { EnrichedEntry, PAYMENT_METHODS, PaymentMethod, store } from "../store.js";
import { taskRunner } from "../tasks.js";

const upload = multer({ storage: multer.memoryStorage() });
export const entriesRouter = Router();

const DEFAULT_SORT_BY = "payment_date";
const DEFAULT_SORT_DIRECTION = "desc";
const SORTABLE_COLUMNS = new Set([
  "description",
  "category",
  "cost_center",
  "kind",
  "original_value",
  "received_value",
  "due_date",
  "payment_date",
  "status",
]);

interface FormValues {
  description: string;
  category: string;
  cost_center: string;
  forma_pagamento: string;
  due_date: string;
  tipo_lancamento: "pagar" | "receber";
  original_value: string;
  received_value: string;
  payment_date: string;
}

type FormErrors = Record<string, string[]>;

function addFlash(req: Request, tags: "success" | "danger" | "warning" | "info", text: string): void {
  if (!req.session.messages) req.session.messages = [];
  req.session.messages.push({ tags, text });
}

function defaultFormValues(entry?: EnrichedEntry | null): FormValues {
  if (entry) {
    return {
      description: entry.description,
      category: String(entry.category_id),
      cost_center: entry.cost_center_id ? String(entry.cost_center_id) : "",
      forma_pagamento: entry.forma_pagamento,
      due_date: entry.due_date,
      tipo_lancamento: entry.original_value >= 0 ? "receber" : "pagar",
      original_value: Math.abs(entry.original_value).toFixed(2),
      received_value: entry.received_value !== null ? Math.abs(entry.received_value).toFixed(2) : "",
      payment_date: entry.payment_date ?? "",
    };
  }
  return {
    description: "",
    category: store.categories[0] ? String(store.categories[0].id) : "",
    cost_center: "",
    forma_pagamento: "PIX",
    due_date: todayISO(),
    tipo_lancamento: "pagar",
    original_value: "",
    received_value: "",
    payment_date: "",
  };
}

function parseEntryForm(body: Record<string, unknown>): {
  values: FormValues;
  errors: FormErrors;
  cleaned?: {
    description: string;
    category_id: number;
    cost_center_id: number | null;
    forma_pagamento: PaymentMethod;
    due_date: string;
    original_value: number;
    received_value: number | null;
    payment_date: string | null;
  };
} {
  const description = String(body.description ?? "").trim();
  const category = String(body.category ?? "").trim();
  const cost_center = String(body.cost_center ?? "").trim();
  const forma_pagamento = String(body.forma_pagamento ?? "PIX").trim();
  const due_date = String(body.due_date ?? "").trim();
  const tipo_lancamento = body.tipo_lancamento === "receber" ? "receber" : "pagar";
  const original_value_raw = String(body.original_value ?? "").trim().replace(",", ".");
  const received_value_raw = String(body.received_value ?? "").trim().replace(",", ".");
  const payment_date = String(body.payment_date ?? "").trim();

  const values: FormValues = {
    description,
    category,
    cost_center,
    forma_pagamento,
    due_date,
    tipo_lancamento,
    original_value: original_value_raw,
    received_value: received_value_raw,
    payment_date,
  };

  const errors: FormErrors = {};
  const pushErr = (field: string, msg: string) => {
    if (!errors[field]) errors[field] = [];
    errors[field].push(msg);
  };

  if (!description) pushErr("description", "Este campo é obrigatório.");
  const categoryId = Number(category);
  if (!category || !Number.isInteger(categoryId) || !store.getCategory(categoryId)) {
    pushErr("category", "Selecione uma categoria válida.");
  }

  let costCenterId: number | null = null;
  if (cost_center) {
    const parsed = Number(cost_center);
    if (!Number.isInteger(parsed) || !store.getCostCenter(parsed)) {
      pushErr("cost_center", "Selecione um centro de custo válido.");
    } else {
      costCenterId = parsed;
    }
  }

  const validPayment = PAYMENT_METHODS.includes(forma_pagamento as PaymentMethod)
    ? (forma_pagamento as PaymentMethod)
    : "PIX";

  if (!due_date || !/^\d{4}-\d{2}-\d{2}$/.test(due_date)) {
    pushErr("due_date", "Informe uma data de vencimento válida.");
  }

  const parsedOrig = Number(original_value_raw);
  if (!original_value_raw || Number.isNaN(parsedOrig) || parsedOrig === 0) {
    pushErr("original_value", "O valor original não pode ser zero.");
  }

  let parsedReceived: number | null = null;
  if (received_value_raw !== "") {
    const num = Number(received_value_raw);
    if (Number.isNaN(num)) {
      pushErr("received_value", "Informe um valor numérico válido.");
    } else {
      parsedReceived = Math.abs(round2(num));
    }
  }

  if (payment_date && !/^\d{4}-\d{2}-\d{2}$/.test(payment_date)) {
    pushErr("payment_date", "Informe uma data de pagamento válida.");
  }
  if (payment_date && !parsedReceived) {
    pushErr("received_value", "Informe o valor recebido/pago ao definir a data de pagamento.");
  }

  if (Object.keys(errors).length > 0) {
    return { values, errors };
  }

  const multiplier = tipo_lancamento === "pagar" ? -1 : 1;
  return {
    values,
    errors,
    cleaned: {
      description,
      category_id: categoryId,
      cost_center_id: costCenterId,
      forma_pagamento: validPayment,
      due_date,
      original_value: round2(Math.abs(parsedOrig) * multiplier),
      received_value: parsedReceived !== null ? round2(parsedReceived * multiplier) : null,
      payment_date: payment_date || null,
    },
  };
}

const MONTH_NAMES_SHORT_PT = [
  "Jan",
  "Fev",
  "Mar",
  "Abr",
  "Mai",
  "Jun",
  "Jul",
  "Ago",
  "Set",
  "Out",
  "Nov",
  "Dez",
];

type StatusFilter = "all" | "open" | "overdue" | "paid";
type KindFilter = "all" | "receber" | "pagar";

function isEntryOverdue(entry: EnrichedEntry, today: string): boolean {
  return !entry.payment_date && entry.due_date < today;
}

function formatMonthOptionLabel(ym: string): string {
  const [yStr, mStr] = ym.split("-");
  const mIdx = Number(mStr) - 1;
  const label = MONTH_NAMES_SHORT_PT[mIdx] ?? mStr;
  return `${label}/${yStr}`;
}

function safeReturnPath(raw: unknown, fallback: string): string {
  const value = String(raw ?? "").trim();
  if (value.startsWith("/") && !value.startsWith("//")) {
    return value;
  }
  return fallback;
}

function computeTotals(entries: EnrichedEntry[]) {
  let receitas_previstas = 0;
  let receitas_realizadas = 0;
  let despesas_previstas = 0;
  let despesas_realizadas = 0;

  for (const e of entries) {
    if (e.original_value > 0) {
      receitas_previstas += e.original_value;
      if (e.payment_date && e.received_value !== null) {
        receitas_realizadas += e.received_value;
      }
    } else if (e.original_value < 0) {
      despesas_previstas += Math.abs(e.original_value);
      if (e.payment_date && e.received_value !== null) {
        despesas_realizadas += Math.abs(e.received_value);
      }
    }
  }

  receitas_previstas = round2(receitas_previstas);
  receitas_realizadas = round2(receitas_realizadas);
  despesas_previstas = round2(despesas_previstas);
  despesas_realizadas = round2(despesas_realizadas);

  const receitas_pct =
    receitas_previstas > 0 ? Math.min(100, Math.round((receitas_realizadas / receitas_previstas) * 100)) : 0;
  const despesas_pct =
    despesas_previstas > 0 ? Math.min(100, Math.round((despesas_realizadas / despesas_previstas) * 100)) : 0;

  return {
    receitas_previstas,
    receitas_realizadas,
    receitas_pct,
    despesas_previstas,
    despesas_realizadas,
    despesas_pct,
    resultado_previsto: round2(receitas_previstas - despesas_previstas),
    resultado_realizado: round2(receitas_realizadas - despesas_realizadas),
  };
}

function sortEntries(entries: EnrichedEntry[], sortBy: string, sortDir: string, today: string): EnrichedEntry[] {
  const desc = sortDir === "desc";
  const dirMult = desc ? -1 : 1;

  const compareNullable = <T>(a: T | null, b: T | null, cmp: (x: T, y: T) => number): number => {
    if (a === null && b === null) return 0;
    if (a === null) return 1; // nulls last
    if (b === null) return -1;
    return cmp(a, b) * dirMult;
  };

  const statusRank = (e: EnrichedEntry): number => {
    if (isEntryOverdue(e, today)) return 0;
    if (!e.payment_date) return 1;
    return 2;
  };

  return [...entries].sort((a, b) => {
    let diff = 0;
    switch (sortBy) {
      case "description":
        diff = a.description.localeCompare(b.description, "pt-BR") * dirMult;
        break;
      case "category":
        diff = a.category.description.localeCompare(b.category.description, "pt-BR") * dirMult;
        break;
      case "cost_center":
        diff = compareNullable(
          a.cost_center?.description ?? null,
          b.cost_center?.description ?? null,
          (x, y) => x.localeCompare(y, "pt-BR")
        );
        break;
      case "kind":
        diff = ((a.original_value < 0 ? 0 : 1) - (b.original_value < 0 ? 0 : 1)) * dirMult;
        break;
      case "original_value":
        diff = (a.original_value - b.original_value) * dirMult;
        break;
      case "received_value":
        diff = compareNullable(a.received_value, b.received_value, (x, y) => x - y);
        break;
      case "due_date":
        diff = a.due_date.localeCompare(b.due_date) * dirMult;
        break;
      case "payment_date":
        diff = compareNullable(a.payment_date, b.payment_date, (x, y) => x.localeCompare(y));
        break;
      case "status":
        diff = (statusRank(a) - statusRank(b)) * dirMult;
        break;
      default:
        diff = 0;
    }
    if (diff !== 0) return diff;
    return b.created_at.localeCompare(a.created_at);
  });
}

function buildEntriesPageContext(
  req: Request,
  opts?: {
    formValues?: FormValues;
    formErrors?: FormErrors;
    editingEntry?: EnrichedEntry | null;
    formVisible?: boolean;
    returnTo?: string;
  }
) {
  const editingEntry = opts?.editingEntry ?? null;
  const formValues = opts?.formValues ?? defaultFormValues(editingEntry);
  const formErrors = opts?.formErrors ?? {};
  const formVisible = opts?.formVisible ?? Boolean(editingEntry);
  const formAction = editingEntry ? `/entries/${editingEntry.id}/edit/` : "/entries/create/";

  const searchQuery = String(req.query.q ?? "").trim();
  const selectedCostCenter = String(req.query.cost_center ?? "").trim();
  const rawStatus = String(req.query.status ?? "all").trim();
  const selectedStatus: StatusFilter =
    rawStatus === "open" || rawStatus === "overdue" || rawStatus === "paid" ? rawStatus : "all";
  const rawKind = String(req.query.kind ?? "all").trim();
  const selectedKind: KindFilter = rawKind === "receber" || rawKind === "pagar" ? rawKind : "all";
  const rawMonth = String(req.query.month ?? "").trim();
  const selectedMonth = /^\d{4}-\d{2}$/.test(rawMonth) ? rawMonth : "";

  const rawSort = String(req.query.sort ?? DEFAULT_SORT_BY);
  const sortBy = SORTABLE_COLUMNS.has(rawSort) ? rawSort : DEFAULT_SORT_BY;
  const rawDir = String(req.query.dir ?? DEFAULT_SORT_DIRECTION);
  const sortDirection = rawDir === "asc" || rawDir === "desc" ? rawDir : DEFAULT_SORT_DIRECTION;
  const rawPage = Number(req.query.page ?? 1);

  const today = todayISO();
  const allEntries = store.getAllEntries();

  // Available months (YYYY-MM) sorted descending, always including current month and selected month
  const monthSet = new Set<string>([today.slice(0, 7)]);
  if (selectedMonth) monthSet.add(selectedMonth);
  for (const e of allEntries) {
    if (e.due_date && e.due_date.length >= 7) {
      monthSet.add(e.due_date.slice(0, 7));
    }
  }
  const availableMonths = Array.from(monthSet)
    .sort((a, b) => b.localeCompare(a))
    .map((value) => ({ value, label: formatMonthOptionLabel(value) }));

  // Base filters (everything except status)
  let baseFiltered = allEntries;
  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    baseFiltered = baseFiltered.filter(
      (e) =>
        e.description.toLowerCase().includes(q) ||
        e.category.description.toLowerCase().includes(q) ||
        (e.cost_center?.description.toLowerCase().includes(q) ?? false)
    );
  }
  if (selectedCostCenter) {
    const ccId = Number(selectedCostCenter);
    if (Number.isInteger(ccId)) {
      baseFiltered = baseFiltered.filter((e) => e.cost_center_id === ccId);
    }
  }
  if (selectedKind === "receber") {
    baseFiltered = baseFiltered.filter((e) => e.original_value >= 0);
  } else if (selectedKind === "pagar") {
    baseFiltered = baseFiltered.filter((e) => e.original_value < 0);
  }
  if (selectedMonth) {
    baseFiltered = baseFiltered.filter((e) => e.due_date.startsWith(selectedMonth));
  }

  // Counts on baseFiltered before status filter
  const statusCounts = {
    all: baseFiltered.length,
    open: baseFiltered.filter((e) => !e.payment_date).length,
    overdue: baseFiltered.filter((e) => isEntryOverdue(e, today)).length,
    paid: baseFiltered.filter((e) => Boolean(e.payment_date)).length,
  };

  // Apply status filter
  let filtered = baseFiltered;
  if (selectedStatus === "open") {
    filtered = baseFiltered.filter((e) => !e.payment_date);
  } else if (selectedStatus === "overdue") {
    filtered = baseFiltered.filter((e) => isEntryOverdue(e, today));
  } else if (selectedStatus === "paid") {
    filtered = baseFiltered.filter((e) => Boolean(e.payment_date));
  }

  const sorted = sortEntries(filtered, sortBy, sortDirection, today);
  const pageObj = paginate(sorted, rawPage, 10);
  const entriesWithMeta = pageObj.items.map((e) => ({
    ...e,
    is_overdue: isEntryOverdue(e, today),
  }));

  const filterParams = {
    q: searchQuery,
    cost_center: selectedCostCenter,
    status: selectedStatus !== "all" ? selectedStatus : "",
    kind: selectedKind !== "all" ? selectedKind : "",
    month: selectedMonth,
  };

  const statusLinks: Record<StatusFilter, string> = {
    all: buildQueryString({
      q: searchQuery,
      cost_center: selectedCostCenter,
      kind: selectedKind !== "all" ? selectedKind : "",
      month: selectedMonth,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
    open: buildQueryString({
      q: searchQuery,
      cost_center: selectedCostCenter,
      status: "open",
      kind: selectedKind !== "all" ? selectedKind : "",
      month: selectedMonth,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
    overdue: buildQueryString({
      q: searchQuery,
      cost_center: selectedCostCenter,
      status: "overdue",
      kind: selectedKind !== "all" ? selectedKind : "",
      month: selectedMonth,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
    paid: buildQueryString({
      q: searchQuery,
      cost_center: selectedCostCenter,
      status: "paid",
      kind: selectedKind !== "all" ? selectedKind : "",
      month: selectedMonth,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
  };

  const sortLinks: Record<string, string> = {};
  for (const column of SORTABLE_COLUMNS) {
    const nextDir = sortBy === column && sortDirection === "asc" ? "desc" : "asc";
    sortLinks[column] = buildQueryString({
      ...filterParams,
      sort: column,
      dir: nextDir,
      page: 1,
    });
  }

  const paginationLinks = {
    first: buildQueryString({
      ...filterParams,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
    previous: buildQueryString({
      ...filterParams,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.previousPageNumber,
    }),
    next: buildQueryString({
      ...filterParams,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.nextPageNumber,
    }),
    last: buildQueryString({
      ...filterParams,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.numPages,
    }),
    pages: pageObj.pageNumbers.map((num) => ({
      number: num,
      link: buildQueryString({
        ...filterParams,
        sort: sortBy,
        dir: sortDirection,
        page: num,
      }),
    })),
  };

  const currentQuery = buildQueryString({
    ...filterParams,
    sort: sortBy !== DEFAULT_SORT_BY ? sortBy : "",
    dir: sortDirection !== DEFAULT_SORT_DIRECTION ? sortDirection : "",
    page: pageObj.number > 1 ? pageObj.number : "",
  });
  const computedReturnUrl = currentQuery ? `/entries/?${currentQuery}` : "/entries/";
  const currentEntriesUrl = opts?.returnTo ? safeReturnPath(opts.returnTo, computedReturnUrl) : computedReturnUrl;
  const editQuerySuffix = currentQuery ? `?${currentQuery}` : "";
  const hasActiveFilters = Boolean(
    searchQuery || selectedCostCenter || selectedStatus !== "all" || selectedKind !== "all" || selectedMonth
  );

  return {
    title: "Lançamentos financeiros",
    entries: entriesWithMeta,
    page_obj: pageObj,
    total_filtered_count: sorted.length,
    search_query: searchQuery,
    selected_cost_center: selectedCostCenter,
    selected_status: selectedStatus,
    selected_kind: selectedKind,
    selected_month: selectedMonth,
    available_months: availableMonths,
    status_counts: statusCounts,
    status_links: statusLinks,
    has_active_filters: hasActiveFilters,
    current_entries_url: currentEntriesUrl,
    edit_query_suffix: editQuerySuffix,
    cost_centers: [...store.costCenters].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    categories: [...store.categories].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    payment_methods: PAYMENT_METHODS,
    editing_entry: editingEntry,
    form_values: formValues,
    form_errors: formErrors,
    form_action: formAction,
    form_visible: formVisible,
    sort_by: sortBy,
    sort_direction: sortDirection,
    sort_links: sortLinks,
    pagination_links: paginationLinks,
    ...computeTotals(sorted),
  };
}

// GET /entries/
entriesRouter.get("/", (req: Request, res: Response) => {
  res.render("entries/entry_list", buildEntriesPageContext(req));
});

// GET /entries/summary/
entriesRouter.get("/summary/", (_req: Request, res: Response) => {
  res.render("entries/partials/entry_summary", computeTotals(store.getAllEntries()));
});

// POST /entries/create/
entriesRouter.post(
  "/create/",
  upload.fields([
    { name: "fatura", maxCount: 1 },
    { name: "comprovante", maxCount: 1 },
  ]),
  (req: Request, res: Response) => {
    const returnTo = safeReturnPath(req.body.return_to, "/entries/");
    const parsed = parseEntryForm(req.body);
    if (!parsed.cleaned) {
      addFlash(req, "danger", "Corrija os erros antes de salvar.");
      res.status(400).render(
        "entries/entry_list",
        buildEntriesPageContext(req, {
          formValues: parsed.values,
          formErrors: parsed.errors,
          formVisible: true,
          returnTo,
        })
      );
      return;
    }

    const files = req.files as Record<string, Express.Multer.File[]> | undefined;
    const entry = store.createEntry({
      ...parsed.cleaned,
      fatura: files?.fatura?.[0]?.originalname ?? null,
      comprovante: files?.comprovante?.[0]?.originalname ?? null,
    });
    addFlash(req, "success", `Lançamento '${entry.description}' criado com sucesso.`);
    res.redirect(returnTo);
  }
);

// GET /entries/:id/edit/
entriesRouter.get("/:id/edit/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const raw = store.entries.find((e) => e.id === id);
  if (!raw) {
    res.status(404).send("Lançamento não encontrado.");
    return;
  }
  const editingEntry = store.enrichEntry(raw);
  res.render("entries/entry_list", buildEntriesPageContext(req, { editingEntry, formVisible: true }));
});

// POST /entries/:id/edit/
entriesRouter.post(
  "/:id/edit/",
  upload.fields([
    { name: "fatura", maxCount: 1 },
    { name: "comprovante", maxCount: 1 },
  ]),
  (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const raw = store.entries.find((e) => e.id === id);
    if (!raw) {
      res.status(404).send("Lançamento não encontrado.");
      return;
    }
    const editingEntry = store.enrichEntry(raw);
    const returnTo = safeReturnPath(req.body.return_to, "/entries/");
    const parsed = parseEntryForm(req.body);
    if (!parsed.cleaned) {
      addFlash(req, "danger", "Corrija os erros antes de salvar.");
      res.status(400).render(
        "entries/entry_list",
        buildEntriesPageContext(req, {
          formValues: parsed.values,
          formErrors: parsed.errors,
          editingEntry,
          formVisible: true,
          returnTo,
        })
      );
      return;
    }

    const files = req.files as Record<string, Express.Multer.File[]> | undefined;
    const updated = store.updateEntry(id, {
      ...parsed.cleaned,
      fatura: files?.fatura?.[0]?.originalname ?? raw.fatura,
      comprovante: files?.comprovante?.[0]?.originalname ?? raw.comprovante,
    });
    addFlash(req, "success", `Lançamento '${updated?.description}' atualizado.`);
    res.redirect(returnTo);
  }
);

// POST /entries/:id/clone/
entriesRouter.post("/:id/clone/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const raw = store.entries.find((e) => e.id === id);
  if (!raw) {
    res.status(404).send("Lançamento não encontrado.");
    return;
  }
  const cloned = store.createEntry({
    description: raw.description,
    category_id: raw.category_id,
    cost_center_id: raw.cost_center_id,
    forma_pagamento: raw.forma_pagamento,
    due_date: raw.due_date,
    original_value: raw.original_value,
    received_value: raw.received_value,
    payment_date: raw.payment_date,
    fatura: raw.fatura,
    comprovante: raw.comprovante,
  });
  addFlash(req, "success", `Lançamento '${raw.description}' clonado com sucesso.`);
  res.redirect(`/entries/${cloned.id}/edit/`);
});

// POST /entries/:id/toggle-paid/
entriesRouter.post("/:id/toggle-paid/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const raw = store.entries.find((e) => e.id === id);
  if (!raw) {
    res.status(404).send("Lançamento não encontrado.");
    return;
  }

  if (raw.payment_date) {
    store.updateEntry(id, { payment_date: null, received_value: null });
    addFlash(req, "info", `Lançamento '${raw.description}' marcado como em aberto.`);
  } else {
    store.updateEntry(id, {
      payment_date: todayISO(),
      received_value: raw.original_value,
    });
    addFlash(req, "success", `Lançamento '${raw.description}' marcado como liquidado.`);
  }

  const rawReturn = String(req.body.return_to ?? "");
  const safeReturn = rawReturn.startsWith("/") && !rawReturn.startsWith("//") ? rawReturn : "/";
  res.redirect(safeReturn);
});

// POST /entries/:id/delete/
entriesRouter.post("/:id/delete/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  if (!store.deleteEntry(id)) {
    res.status(404).send("Lançamento não encontrado.");
    return;
  }
  addFlash(req, "success", "Lançamento removido.");
  const rawReturn = String(req.body.return_to ?? "");
  const safeReturn = rawReturn.startsWith("/") && !rawReturn.startsWith("//") ? rawReturn : "/entries/";
  res.redirect(safeReturn);
});

// ==================== INBOX ====================

const INBOX_FILTERS = [
  { value: "pending", label: "Pendentes" },
  { value: "imported", label: "Importados" },
  { value: "discarded", label: "Descartados" },
  { value: "ai_error", label: "Com erro de IA" },
  { value: "all", label: "Todos" },
];

// GET /entries/inbox/
entriesRouter.get("/inbox/", (req: Request, res: Response) => {
  const rawFilter = String(req.query.filter ?? "pending");
  const validFilter = INBOX_FILTERS.some((f) => f.value === rawFilter) ? rawFilter : "pending";

  const allItems = store.inboxItems.map((i) => store.enrichInboxItem(i));
  const filterCounts: Record<string, number> = {
    pending: allItems.filter((i) => i.status === "pending").length,
    imported: allItems.filter((i) => i.status === "imported").length,
    discarded: allItems.filter((i) => i.status === "discarded").length,
    ai_error: allItems.filter((i) => i.ai_status === "error").length,
    all: allItems.length,
  };

  let items = allItems;
  if (validFilter === "pending") items = allItems.filter((i) => i.status === "pending");
  else if (validFilter === "imported") items = allItems.filter((i) => i.status === "imported");
  else if (validFilter === "discarded") items = allItems.filter((i) => i.status === "discarded");
  else if (validFilter === "ai_error") items = allItems.filter((i) => i.ai_status === "error");

  items.sort((a, b) => b.received_at.localeCompare(a.received_at));

  res.render("entries/inbox/list", {
    title: "Inbox",
    items: items.slice(0, 100),
    selected_filter: validFilter,
    filters: INBOX_FILTERS,
    filter_counts: filterCounts,
  });
});

function buildInboxDetailContext(
  itemId: number,
  opts?: {
    formValues?: FormValues;
    formErrors?: FormErrors;
    linkValues?: { entry: string; payment_date: string; received_value: string };
    linkErrors?: FormErrors;
    linkTabActive?: boolean;
  }
) {
  const raw = store.inboxItems.find((i) => i.id === itemId);
  if (!raw) return null;
  const item = store.enrichInboxItem(raw);
  const openEntries = store
    .getAllEntries()
    .filter((e) => !e.payment_date)
    .sort((a, b) => a.due_date.localeCompare(b.due_date));

  const similarEntries = store.findSimilarEntries(raw);
  const probableCandidate =
    item.amount !== null
      ? openEntries.find((e) => Math.abs(Math.abs(e.original_value) - Math.abs(item.amount!)) < 0.01)
      : undefined;

  const formValues: FormValues = opts?.formValues ?? {
    description: item.description || item.recipient_name || "",
    category: item.category_id ? String(item.category_id) : store.categories[0] ? String(store.categories[0].id) : "",
    cost_center: item.cost_center_id ? String(item.cost_center_id) : "",
    forma_pagamento: item.payment_method || "PIX",
    due_date: item.transaction_date || todayISO(),
    tipo_lancamento: item.transaction_type === "income" ? "receber" : "pagar",
    original_value: item.amount !== null ? Math.abs(item.amount).toFixed(2) : "",
    received_value: item.amount !== null ? Math.abs(item.amount).toFixed(2) : "",
    payment_date: item.transaction_date || todayISO(),
  };

  const linkValues = opts?.linkValues ?? {
    entry: probableCandidate ? String(probableCandidate.id) : "",
    payment_date: item.transaction_date || todayISO(),
    received_value: item.amount !== null ? Math.abs(item.amount).toFixed(2) : "",
  };

  return {
    title: "Revisar item da Inbox",
    item,
    categories: [...store.categories].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    cost_centers: [...store.costCenters].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    payment_methods: PAYMENT_METHODS,
    form_values: formValues,
    form_errors: opts?.formErrors ?? {},
    link_values: linkValues,
    link_errors: opts?.linkErrors ?? {},
    open_entries: openEntries,
    has_open_entries: openEntries.length > 0,
    link_is_default: opts?.linkTabActive ?? Boolean(probableCandidate),
    similar_entries: similarEntries,
  };
}

// GET /entries/inbox/:id/
entriesRouter.get("/inbox/:id/", (req: Request, res: Response) => {
  const ctx = buildInboxDetailContext(Number(req.params.id));
  if (!ctx) {
    res.status(404).send("Item da Inbox não encontrado.");
    return;
  }
  res.render("entries/inbox/detail", ctx);
});

// POST /entries/inbox/:id/draft/
entriesRouter.post("/inbox/:id/draft/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const item = store.inboxItems.find((i) => i.id === id);
  if (!item) {
    res.status(404).send("Item da Inbox não encontrado.");
    return;
  }
  if (item.status === "imported" || item.imported_entry_id !== null) {
    addFlash(req, "warning", "Item já importado não pode ser alterado.");
    res.redirect(`/entries/inbox/${id}/`);
    return;
  }

  const amountRaw = String(req.body.amount ?? "").trim().replace(",", ".");
  const parsedAmount = amountRaw ? Math.abs(round2(Number(amountRaw))) : null;
  const categoryId = req.body.category ? Number(req.body.category) : null;
  const costCenterId = req.body.cost_center ? Number(req.body.cost_center) : null;

  item.description = String(req.body.description ?? "").trim();
  item.recipient_name = String(req.body.recipient_name ?? "").trim();
  item.amount = parsedAmount !== null && !Number.isNaN(parsedAmount) ? parsedAmount : null;
  item.transaction_date = String(req.body.transaction_date ?? "").trim() || null;
  item.transaction_type =
    req.body.transaction_type === "income" || req.body.transaction_type === "expense"
      ? req.body.transaction_type
      : "";
  item.payment_method = PAYMENT_METHODS.includes(req.body.payment_method)
    ? req.body.payment_method
    : "";
  item.category_id = categoryId && Number.isInteger(categoryId) ? categoryId : null;
  item.cost_center_id = costCenterId && Number.isInteger(costCenterId) ? costCenterId : null;
  item.manually_edited_at = new Date().toISOString();
  item.updated_at = new Date().toISOString();

  addFlash(req, "success", "Sugestões atualizadas. A IA não sobrescreverá suas edições.");
  res.redirect(`/entries/inbox/${id}/`);
});

// POST /entries/inbox/:id/import/
entriesRouter.post(
  "/inbox/:id/import/",
  upload.fields([
    { name: "fatura", maxCount: 1 },
    { name: "comprovante", maxCount: 1 },
  ]),
  (req: Request, res: Response) => {
    const id = Number(req.params.id);
    const item = store.inboxItems.find((i) => i.id === id);
    if (!item) {
      res.status(404).send("Item da Inbox não encontrado.");
      return;
    }
    if (item.status === "imported" || item.imported_entry_id !== null) {
      addFlash(req, "warning", "Este item já foi importado anteriormente.");
      res.redirect(`/entries/inbox/${id}/`);
      return;
    }

    const parsed = parseEntryForm(req.body);
    if (!parsed.cleaned) {
      addFlash(req, "danger", "Corrija os erros antes de importar.");
      const ctx = buildInboxDetailContext(id, {
        formValues: parsed.values,
        formErrors: parsed.errors,
        linkTabActive: false,
      });
      res.status(400).render("entries/inbox/detail", ctx!);
      return;
    }

    const entry = store.createEntry({
      ...parsed.cleaned,
      fatura: null,
      comprovante: item.attachment,
    });
    item.status = "imported";
    item.imported_entry_id = entry.id;
    item.imported_at = new Date().toISOString();
    item.updated_at = new Date().toISOString();

    addFlash(req, "success", `Lançamento '${entry.description}' criado a partir da Inbox.`);
    res.redirect("/entries/inbox/");
  }
);

// POST /entries/inbox/:id/link/
entriesRouter.post("/inbox/:id/link/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const item = store.inboxItems.find((i) => i.id === id);
  if (!item) {
    res.status(404).send("Item da Inbox não encontrado.");
    return;
  }
  if (item.status === "imported" || item.imported_entry_id !== null) {
    addFlash(req, "warning", "Este item já foi importado.");
    res.redirect(`/entries/inbox/${id}/`);
    return;
  }

  const entryIdRaw = String(req.body.entry ?? "").trim();
  const paymentDate = String(req.body.payment_date ?? "").trim();
  const receivedRaw = String(req.body.received_value ?? "").trim().replace(",", ".");

  const linkErrors: FormErrors = {};
  const targetEntry = store.entries.find((e) => e.id === Number(entryIdRaw) && !e.payment_date);
  if (!targetEntry) {
    linkErrors.entry = ["Selecione um lançamento em aberto válido."];
  }
  if (!paymentDate || !/^\d{4}-\d{2}-\d{2}$/.test(paymentDate)) {
    linkErrors.payment_date = ["Informe uma data de pagamento válida."];
  }
  const receivedNum = Number(receivedRaw);
  if (!receivedRaw || Number.isNaN(receivedNum) || receivedNum === 0) {
    linkErrors.received_value = ["O valor recebido/pago não pode ser zero."];
  }

  if (Object.keys(linkErrors).length > 0 || !targetEntry) {
    addFlash(req, "danger", "Corrija os erros do vínculo antes de confirmar.");
    const ctx = buildInboxDetailContext(id, {
      linkValues: { entry: entryIdRaw, payment_date: paymentDate, received_value: receivedRaw },
      linkErrors,
      linkTabActive: true,
    });
    res.status(400).render("entries/inbox/detail", ctx!);
    return;
  }

  const sign = targetEntry.original_value >= 0 ? 1 : -1;
  store.updateEntry(targetEntry.id, {
    payment_date: paymentDate,
    received_value: round2(Math.abs(receivedNum) * sign),
    comprovante: item.attachment ?? targetEntry.comprovante,
  });

  item.status = "imported";
  item.imported_entry_id = targetEntry.id;
  item.imported_at = new Date().toISOString();
  item.updated_at = new Date().toISOString();

  addFlash(req, "success", `Lançamento '${targetEntry.description}' liquidado com o comprovante da Inbox.`);
  res.redirect("/entries/inbox/");
});

// POST /entries/inbox/:id/discard/
entriesRouter.post("/inbox/:id/discard/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const item = store.inboxItems.find((i) => i.id === id);
  if (!item) {
    res.status(404).send("Item da Inbox não encontrado.");
    return;
  }
  if (item.status === "imported" || item.imported_entry_id !== null) {
    addFlash(req, "warning", "Item já importado não pode ser descartado.");
    res.redirect(`/entries/inbox/${id}/`);
    return;
  }
  item.status = "discarded";
  item.updated_at = new Date().toISOString();
  addFlash(req, "success", "Item descartado. O comprovante foi preservado.");
  res.redirect("/entries/inbox/");
});

// POST /entries/inbox/:id/reprocess/
entriesRouter.post("/inbox/:id/reprocess/", async (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const item = store.inboxItems.find((i) => i.id === id);
  if (!item) {
    res.status(404).send("Item da Inbox não encontrado.");
    return;
  }
  if (item.status === "imported" || item.imported_entry_id !== null) {
    addFlash(req, "warning", "Item já importado não é reprocessado.");
    res.redirect(`/entries/inbox/${id}/`);
    return;
  }
  if (item.manually_edited_at !== null) {
    addFlash(req, "warning", "Este item já foi editado manualmente; a IA não sobrescreve suas alterações.");
    res.redirect(`/entries/inbox/${id}/`);
    return;
  }

  const activeAI = configStore.getActiveAI();
  item.ai_status = "processing";
  item.ai_error = "";
  item.updated_at = new Date().toISOString();

  const task = await taskRunner.enqueue({
    kind: "inbox_ai",
    title: `Inbox #${item.id} · ${item.description || item.original_filename || "texto"}`,
    provider: activeAI.provider,
    model: activeAI.model,
    handler: async () => {
      try {
        const result = await analyzeInboxTextWithAI({
          text: item.original_text || item.description,
          filename: item.original_filename || item.attachment || "",
          categories: store.categories,
        });
        if (result.suggestion.description) item.description = result.suggestion.description;
        if (result.suggestion.recipient_name) item.recipient_name = result.suggestion.recipient_name;
        if (result.suggestion.amount !== null) item.amount = result.suggestion.amount;
        if (result.suggestion.transaction_date) item.transaction_date = result.suggestion.transaction_date;
        if (result.suggestion.transaction_type) item.transaction_type = result.suggestion.transaction_type;
        if (result.suggestion.payment_method) item.payment_method = result.suggestion.payment_method;
        if (result.suggestion.category_id !== null) item.category_id = result.suggestion.category_id;
        item.ai_status = "processed";
        item.ai_provider = result.provider;
        item.ai_model = result.model;
        item.ai_confidence = result.suggestion.confidence;
        item.ai_error = "";
        item.updated_at = new Date().toISOString();
        return {
          summary: `Item #${item.id} analisado via ${AI_PROVIDERS[result.provider].label} (${result.model}).`,
          resultCount: 1,
        };
      } catch (err) {
        item.ai_status = "error";
        item.ai_error = err instanceof Error ? err.message : "Erro ao processar item com IA.";
        item.updated_at = new Date().toISOString();
        throw err;
      }
    },
  });

  if (task.status === "failed") {
    addFlash(req, "danger", task.error || "Falha ao reprocessar item da Inbox.");
  } else if (task.status === "succeeded") {
    addFlash(req, "success", task.summary);
  } else {
    addFlash(req, "info", "Reprocessamento da Inbox enfileirado em segundo plano.");
  }
  res.redirect(`/entries/inbox/${id}/`);
});
