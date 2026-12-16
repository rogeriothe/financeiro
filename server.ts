import "dotenv/config";
import express, { NextFunction, Request, Response } from "express";
import session from "express-session";
import path from "path";
import { fileURLToPath } from "url";
import {
  formatCurrency,
  formatDateBR,
  formatDateTimeBR,
  round2,
  shiftMonth,
  toISODate,
} from "./app/helpers.js";
import { cartaoRouter } from "./app/routes/cartao.js";
import { entriesRouter } from "./app/routes/entries.js";
import { tarefasApiRouter, tarefasPageRouter } from "./app/routes/tarefas.js";
import { store } from "./app/store.js";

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

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
app.set("trust proxy", 1);
app.set("view engine", "ejs");
app.set("views", path.join(__dirname, "views"));

app.use(express.urlencoded({ extended: true }));
app.use(express.json());
app.use("/static", express.static(path.join(__dirname, "public")));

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
    title: "Entrar | Financeiro",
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
      title: "Entrar | Financeiro",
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

// Dashboard
app.get("/", requireAuth, (req: Request, res: Response) => {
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

  const rows = Array.from(monthlyBuckets.values());
  const chartLabels = rows.map((r) => r.label);
  const receivedData = rows.map((r) => r.recebido);
  const paidData = rows.map((r) => r.pago);
  const totalReceived = round2(rows.reduce((sum, r) => sum + r.recebido, 0));
  const totalPaid = round2(rows.reduce((sum, r) => sum + r.pago, 0));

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
  });
});

// Mount domain routers
app.use("/entries", requireAuth, entriesRouter);
app.use("/cartao", requireAuth, cartaoRouter);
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
