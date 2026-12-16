import "dotenv/config";
import express, { NextFunction, Request, Response } from "express";
import session from "express-session";
import path from "path";
import { fileURLToPath } from "url";
import {
  buildQueryString,
  formatCurrency,
  formatDateBR,
  formatDateTimeBR,
  lastDayOfMonth,
  round2,
  shiftMonth,
  toISODate,
  todayISO,
} from "./app/helpers.js";
import { cartaoRouter } from "./app/routes/cartao.js";
import { configuracoesRouter } from "./app/routes/configuracoes.js";
import { entriesRouter } from "./app/routes/entries.js";
import { investimentosRouter } from "./app/routes/investimentos.js";
import { tarefasApiRouter, tarefasPageRouter } from "./app/routes/tarefas.js";
import { EnrichedEntry, PAYMENT_METHODS, store } from "./app/store.js";

export interface FlashMessage {
  tags: "success" | "danger" | "warning" | "info";
  text: string;
}

declare module "express-session" {
  interface SessionData {
    user?: { username: string; first_name: string };
    loggedOut?: boolean;
    messages?: FlashMessage[];
  }
}

const MONTH_NAMES_PT = [
  "Janeiro",
  "Fevereiro",
  "Março",
  "Abril",
  "Maio",
  "Junho",
  "Julho",
  "Agosto",
  "Setembro",
  "Outubro",
  "Novembro",
  "Dezembro",
];

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
app.set("trust proxy", 1);
app.set("view engine", "ejs");
app.set("views", path.join(__dirname, "views"));

app.use(express.urlencoded({ extended: true }));
app.use(express.json());
app.use("/static", express.static(path.join(__dirname, "public")));
app.use("/src/assets/images", express.static(path.join(__dirname, "src/assets/images")));

app.use(
  session({
    secret: process.env.SESSION_SECRET || "financeiro-dev-session-secret",
    resave: false,
    saveUninitialized: true,
    cookie: {
      httpOnly: true,
      sameSite: "lax",
    },
  })
);

// Auto-authenticate demo user on first visit unless user explicitly signed out
app.use((req: Request, res: Response, next: NextFunction) => {
  if (!req.session.user && !req.session.loggedOut) {
    req.session.user = { username: "admin", first_name: "Admin" };
  }

  const messages = req.session.messages ?? [];
  req.session.messages = [];

  res.locals.user = req.session.user ?? null;
  res.locals.messages = messages;
  res.locals.current_path = req.path;
  res.locals.inbox_pending_count = store.getInboxPendingCount();
  res.locals.formatCurrency = formatCurrency;
  res.locals.formatDateBR = formatDateBR;
  res.locals.formatDateTimeBR = formatDateTimeBR;
  next();
});

function requireAuth(req: Request, res: Response, next: NextFunction): void {
  if (!req.session.user) {
    res.redirect(`/login/?next=${encodeURIComponent(req.originalUrl)}`);
    return;
  }
  next();
}

// Auth routes
app.get("/login/", (req: Request, res: Response) => {
  if (req.session.user) {
    res.redirect("/");
    return;
  }
  res.render("login", {
    title: "Entrar | Maneki-neko",
    nextUrl: String(req.query.next ?? "/"),
    username: "",
    error: null,
  });
});

app.post("/login/", (req: Request, res: Response) => {
  const username = String(req.body.username ?? "").trim();
  const password = String(req.body.password ?? "").trim();
  const rawNext = String(req.body.next ?? "/");
  const nextUrl = rawNext.startsWith("/") && !rawNext.startsWith("//") ? rawNext : "/";

  if (!username || !password) {
    res.status(400).render("login", {
      title: "Entrar | Maneki-neko",
      nextUrl,
      username,
      error: "Informe usuário e senha para continuar.",
    });
    return;
  }

  req.session.user = {
    username,
    first_name: username.charAt(0).toUpperCase() + username.slice(1),
  };
  req.session.loggedOut = false;
  res.redirect(nextUrl);
});

app.get("/logout/", (req: Request, res: Response) => {
  req.session.user = undefined;
  req.session.loggedOut = true;
  res.redirect("/login/");
});

interface CalendarEntry extends EnrichedEntry {
  calendar_state: "paid" | "overdue" | "open";
}

interface CalendarCell {
  isoDate: string;
  dayNumber: number;
  inCurrentMonth: boolean;
  isToday: boolean;
  entries: CalendarEntry[];
}

function renderAgenda(req: Request, res: Response): void {
  const now = new Date();
  const todayStr = todayISO();

  const rawYear = Number(req.query.year);
  const rawMonth = Number(req.query.month);
  const year = Number.isInteger(rawYear) && rawYear >= 1970 && rawYear <= 2100 ? rawYear : now.getFullYear();
  const month = Number.isInteger(rawMonth) && rawMonth >= 1 && rawMonth <= 12 ? rawMonth : now.getMonth() + 1;

  const selectedCostCenter = String(req.query.cost_center ?? "").trim();
  const rawStatus = String(req.query.status ?? "all").trim();
  const selectedStatus = rawStatus === "paid" || rawStatus === "open" ? rawStatus : "all";

  let costCenterId: number | null = null;
  if (selectedCostCenter) {
    const parsed = Number(selectedCostCenter);
    if (Number.isInteger(parsed)) {
      costCenterId = parsed;
    }
  }

  const allEntries = store.getAllEntries().filter((entry) => {
    if (costCenterId !== null && entry.cost_center_id !== costCenterId) return false;
    if (selectedStatus === "paid" && !entry.payment_date) return false;
    if (selectedStatus === "open" && entry.payment_date) return false;
    return true;
  });

  // Group entries by due_date (YYYY-MM-DD)
  const entriesByDate = new Map<string, CalendarEntry[]>();
  for (const entry of allEntries) {
    const calendar_state: "paid" | "overdue" | "open" = entry.payment_date
      ? "paid"
      : entry.due_date < todayStr
        ? "overdue"
        : "open";
    const list = entriesByDate.get(entry.due_date) ?? [];
    list.push({ ...entry, calendar_state });
    entriesByDate.set(entry.due_date, list);
  }

  // Sort entries within each day: open/overdue first, then by absolute value desc
  for (const list of entriesByDate.values()) {
    list.sort((a, b) => {
      const rank = { overdue: 0, open: 1, paid: 2 };
      if (rank[a.calendar_state] !== rank[b.calendar_state]) {
        return rank[a.calendar_state] - rank[b.calendar_state];
      }
      return b.original_value_abs - a.original_value_abs;
    });
  }

  // Build Google Calendar-style Sunday-to-Saturday month grid
  const firstDayOfWeek = new Date(year, month - 1, 1).getDay(); // 0=Dom .. 6=Sáb
  const daysInMonth = lastDayOfMonth(year, month);
  const [prevYear, prevMonth] = shiftMonth(year, month, -1);
  const [nextYear, nextMonth] = shiftMonth(year, month, 1);
  const daysInPrevMonth = lastDayOfMonth(prevYear, prevMonth);

  const totalCells = Math.ceil((firstDayOfWeek + daysInMonth) / 7) * 7;
  const cells: CalendarCell[] = [];

  for (let i = 0; i < totalCells; i++) {
    let cellYear = year;
    let cellMonth = month;
    let dayNum = i - firstDayOfWeek + 1;
    let inCurrentMonth = true;

    if (dayNum <= 0) {
      cellYear = prevYear;
      cellMonth = prevMonth;
      dayNum = daysInPrevMonth + dayNum;
      inCurrentMonth = false;
    } else if (dayNum > daysInMonth) {
      cellYear = nextYear;
      cellMonth = nextMonth;
      dayNum = dayNum - daysInMonth;
      inCurrentMonth = false;
    }

    const isoDate = toISODate(cellYear, cellMonth, dayNum);
    cells.push({
      isoDate,
      dayNumber: dayNum,
      inCurrentMonth,
      isToday: isoDate === todayStr,
      entries: entriesByDate.get(isoDate) ?? [],
    });
  }

  const weeks: CalendarCell[][] = [];
  for (let w = 0; w < cells.length; w += 7) {
    weeks.push(cells.slice(w, w + 7));
  }

  // Monthly metrics (for entries belonging strictly to the displayed month)
  const monthPrefix = `${year}-${String(month).padStart(2, "0")}-`;
  let paidCount = 0;
  let openCount = 0;
  let overdueCount = 0;
  let totalPaidMonth = 0;
  let totalOpenMonth = 0;
  let monthBalance = 0;

  for (const entry of allEntries) {
    if (!entry.due_date.startsWith(monthPrefix)) continue;
    monthBalance += entry.payment_date && entry.received_value !== null ? entry.received_value : entry.original_value;
    if (entry.payment_date) {
      paidCount++;
      totalPaidMonth += Math.abs(entry.received_value ?? entry.original_value);
    } else {
      openCount++;
      if (entry.due_date < todayStr) overdueCount++;
      totalOpenMonth += Math.abs(entry.original_value);
    }
  }

  const filterParams = {
    cost_center: selectedCostCenter || undefined,
    status: selectedStatus !== "all" ? selectedStatus : undefined,
  };

  const currentAgendaUrl =
    "/" +
    (buildQueryString({ year, month, ...filterParams })
      ? `?${buildQueryString({ year, month, ...filterParams })}`
      : "");

  const prevUrl = `/?${buildQueryString({ year: prevYear, month: prevMonth, ...filterParams })}`;
  const nextUrl = `/?${buildQueryString({ year: nextYear, month: nextMonth, ...filterParams })}`;
  const todayUrl = `/?${buildQueryString({
    year: now.getFullYear(),
    month: now.getMonth() + 1,
    ...filterParams,
  })}`;

  const statusLinks = {
    all: `/?${buildQueryString({ year, month, cost_center: selectedCostCenter || undefined })}`,
    paid: `/?${buildQueryString({ year, month, cost_center: selectedCostCenter || undefined, status: "paid" })}`,
    open: `/?${buildQueryString({ year, month, cost_center: selectedCostCenter || undefined, status: "open" })}`,
  };

  // Serialize visible entries for client-side modal inspection
  const calendarEntriesMap: Record<number, CalendarEntry> = {};
  for (const cell of cells) {
    for (const e of cell.entries) {
      calendarEntriesMap[e.id] = e;
    }
  }

  res.render("agenda", {
    title: `Agenda · ${MONTH_NAMES_PT[month - 1]} ${year}`,
    year,
    month,
    month_label: `${MONTH_NAMES_PT[month - 1]} ${year}`,
    weeks,
    today_iso: todayStr,
    prev_url: prevUrl,
    next_url: nextUrl,
    today_url: todayUrl,
    current_agenda_url: currentAgendaUrl,
    status_links: statusLinks,
    selected_cost_center: selectedCostCenter,
    selected_status: selectedStatus,
    cost_centers: [...store.costCenters].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    categories: [...store.categories].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    payment_methods: PAYMENT_METHODS,
    paid_count: paidCount,
    open_count: openCount,
    overdue_count: overdueCount,
    total_paid_month: round2(totalPaidMonth),
    total_open_month: round2(totalOpenMonth),
    month_balance: round2(monthBalance),
    calendar_entries_json: JSON.stringify(calendarEntriesMap),
  });
}

// Home -> Agenda view
app.get("/", requireAuth, renderAgenda);
app.get("/agenda/", requireAuth, renderAgenda);

// Dashboard
app.get("/dashboard/", requireAuth, (req: Request, res: Response) => {
  const now = new Date();
  const curYear = now.getFullYear();
  const curMonth = now.getMonth() + 1;

  const monthlyBuckets = new Map<string, { label: string; recebido: number; pago: number }>();
  let minDate = "";

  for (let offset = -11; offset <= 0; offset++) {
    const [year, month] = shiftMonth(curYear, curMonth, offset);
    const label = `${String(month).padStart(2, "0")}/${year}`;
    if (!minDate) minDate = toISODate(year, month, 1);
    monthlyBuckets.set(label, { label, recebido: 0, pago: 0 });
  }

  let selectedCostCenter = String(req.query.cost_center ?? "").trim();
  let costCenterId: number | null = null;
  if (selectedCostCenter) {
    const parsed = Number(selectedCostCenter);
    if (Number.isInteger(parsed)) {
      costCenterId = parsed;
    } else {
      selectedCostCenter = "";
    }
  }

  for (const entry of store.entries) {
    if (!entry.payment_date || entry.received_value === null) continue;
    if (entry.payment_date < minDate) continue;
    if (costCenterId !== null && entry.cost_center_id !== costCenterId) continue;

    const [yStr, mStr] = entry.payment_date.split("-");
    const label = `${mStr}/${yStr}`;
    const bucket = monthlyBuckets.get(label);
    if (!bucket) continue;

    if (entry.received_value >= 0) {
      bucket.recebido = round2(bucket.recebido + entry.received_value);
    } else {
      bucket.pago = round2(bucket.pago + Math.abs(entry.received_value));
    }
  }

  const rows = Array.from(monthlyBuckets.values()).map((r) => ({
    ...r,
    saldo: round2(r.recebido - r.pago),
  }));
  const chartLabels = rows.map((r) => r.label);
  const receivedData = rows.map((r) => r.recebido);
  const paidData = rows.map((r) => r.pago);
  const totalReceived = round2(rows.reduce((sum, r) => sum + r.recebido, 0));
  const totalPaid = round2(rows.reduce((sum, r) => sum + r.pago, 0));
  const netBalance = round2(totalReceived - totalPaid);

  res.render("dashboard", {
    title: "Dashboard",
    cost_centers: [...store.costCenters].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    selected_cost_center: selectedCostCenter,
    chart_labels_json: JSON.stringify(chartLabels),
    received_data_json: JSON.stringify(receivedData),
    paid_data_json: JSON.stringify(paidData),
    chart_rows: rows,
    total_received: totalReceived,
    total_paid: totalPaid,
    net_balance: netBalance,
  });
});

// Mount domain routers
app.use("/entries", requireAuth, entriesRouter);
app.use("/investimentos", requireAuth, investimentosRouter);
app.use("/cartao", requireAuth, cartaoRouter);
app.use("/configuracoes", requireAuth, configuracoesRouter);
app.use("/tarefas", requireAuth, tarefasPageRouter);
app.use("/api/tarefas", requireAuth, tarefasApiRouter);

// Admin route stub
app.all("/admin/*", (_req: Request, res: Response) => {
  res.status(501).json({ error: "Not yet migrated" });
});

const PORT = Number(process.env.PORT) || 3000;
app.listen(PORT, "0.0.0.0", () => {
  console.log(`Financeiro server running on http://0.0.0.0:${PORT}`);
});
