import { Request, Response, Router } from "express";
import {
  buildQueryString,
  lastDayOfMonth,
  paginate,
  round2,
  shiftMonth,
  toISODate,
  todayISO,
} from "../helpers.js";
import { InvestmentMovementKind, store } from "../store.js";

export const investimentosRouter = Router();

const VALID_KINDS = new Set<InvestmentMovementKind>(["aporte", "resgate", "rendimento"]);

const DOUGHNUT_PALETTE = [
  "#1d4ed8",
  "#15803d",
  "#b45309",
  "#0f766e",
  "#6d28d9",
  "#be123c",
  "#0369a1",
  "#4d7c0f",
];

function addFlash(req: Request, tags: "success" | "danger" | "warning" | "info", text: string): void {
  if (!req.session.messages) req.session.messages = [];
  req.session.messages.push({ tags, text });
}

function buildSafeReturnUrl(raw: unknown): string {
  const str = String(raw ?? "");
  return str.startsWith("/investimentos") && !str.startsWith("//") ? str : "/investimentos/";
}

// GET /investimentos/
investimentosRouter.get("/", (req: Request, res: Response) => {
  const selectedTypeRaw = String(req.query.tipo ?? "").trim();
  const selectedKindRaw = String(req.query.operacao ?? "all").trim();
  const searchQuery = String(req.query.q ?? "").trim();
  const rawPage = Number(req.query.page ?? 1);

  const selectedTypeId = selectedTypeRaw && Number.isInteger(Number(selectedTypeRaw))
    ? Number(selectedTypeRaw)
    : null;
  const selectedType = selectedTypeId !== null && store.getInvestmentType(selectedTypeId)
    ? String(selectedTypeId)
    : "";
  const activeTypeId = selectedType ? Number(selectedType) : null;

  const selectedKind = VALID_KINDS.has(selectedKindRaw as InvestmentMovementKind)
    ? (selectedKindRaw as InvestmentMovementKind)
    : "all";

  const allSummaries = store.getAllInvestmentSummaries();
  const scopedSummaries = activeTypeId !== null
    ? allSummaries.filter((s) => s.id === activeTypeId)
    : allSummaries;

  const totalAportado = round2(scopedSummaries.reduce((sum, s) => sum + s.total_aportado, 0));
  const totalResgatado = round2(scopedSummaries.reduce((sum, s) => sum + s.total_resgatado, 0));
  const totalCapitalLiquido = round2(totalAportado - totalResgatado);
  const totalRendimentos = round2(scopedSummaries.reduce((sum, s) => sum + s.total_rendimentos, 0));
  const saldoTotal = round2(totalCapitalLiquido + totalRendimentos);
  const rentabilidadeGeralPct = totalAportado > 0 ? round2((totalRendimentos / totalAportado) * 100) : 0;

  // Monthly Evolution Chart (last 12 months cumulative)
  const now = new Date();
  const curYear = now.getFullYear();
  const curMonth = now.getMonth() + 1;
  const scopedMovements = store.investmentMovements.filter(
    (m) => activeTypeId === null || m.investment_type_id === activeTypeId
  );

  const evolutionLabels: string[] = [];
  const evolutionCapital: number[] = [];
  const evolutionPatrimonio: number[] = [];

  for (let offset = -11; offset <= 0; offset++) {
    const [y, m] = shiftMonth(curYear, curMonth, offset);
    const cutoff = toISODate(y, m, lastDayOfMonth(y, m));
    const label = `${String(m).padStart(2, "0")}/${y}`;

    let cap = 0;
    let rend = 0;
    for (const mov of scopedMovements) {
      if (mov.date > cutoff) continue;
      if (mov.kind === "aporte") cap += mov.amount;
      else if (mov.kind === "resgate") cap -= mov.amount;
      else if (mov.kind === "rendimento") rend += mov.amount;
    }

    evolutionLabels.push(label);
    evolutionCapital.push(round2(cap));
    evolutionPatrimonio.push(round2(cap + rend));
  }

  // Distribution by Investment Type (positive balances)
  const positiveSummaries = [...allSummaries]
    .filter((s) => s.saldo_atual > 0)
    .sort((a, b) => b.saldo_atual - a.saldo_atual);
  const totalPositiveBalance = round2(
    positiveSummaries.reduce((sum, s) => sum + s.saldo_atual, 0)
  );

  const distributionItems = positiveSummaries.map((s, idx) => ({
    id: s.id,
    name: s.name,
    saldo: s.saldo_atual,
    pct: totalPositiveBalance > 0 ? round2((s.saldo_atual / totalPositiveBalance) * 100) : 0,
    color: DOUGHNUT_PALETTE[idx % DOUGHNUT_PALETTE.length],
  }));

  // Filtered movements ledger
  let movements = store.getAllInvestmentMovements();
  if (activeTypeId !== null) {
    movements = movements.filter((m) => m.investment_type_id === activeTypeId);
  }
  if (selectedKind !== "all") {
    movements = movements.filter((m) => m.kind === selectedKind);
  }
  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    movements = movements.filter(
      (m) =>
        m.investment_type.name.toLowerCase().includes(q) ||
        m.notes.toLowerCase().includes(q) ||
        m.kind_label.toLowerCase().includes(q)
    );
  }

  movements.sort((a, b) => {
    if (a.date !== b.date) return b.date.localeCompare(a.date);
    return b.id - a.id;
  });

  const pageObj = paginate(movements, rawPage, 10);

  const kindLinks = {
    all: `/investimentos/?${buildQueryString({ tipo: selectedType || undefined, q: searchQuery || undefined })}`,
    aporte: `/investimentos/?${buildQueryString({ tipo: selectedType || undefined, operacao: "aporte", q: searchQuery || undefined })}`,
    resgate: `/investimentos/?${buildQueryString({ tipo: selectedType || undefined, operacao: "resgate", q: searchQuery || undefined })}`,
    rendimento: `/investimentos/?${buildQueryString({ tipo: selectedType || undefined, operacao: "rendimento", q: searchQuery || undefined })}`,
  };

  const paginationLinks = {
    first: buildQueryString({
      tipo: selectedType || undefined,
      operacao: selectedKind !== "all" ? selectedKind : undefined,
      q: searchQuery || undefined,
      page: 1,
    }),
    previous: buildQueryString({
      tipo: selectedType || undefined,
      operacao: selectedKind !== "all" ? selectedKind : undefined,
      q: searchQuery || undefined,
      page: pageObj.previousPageNumber,
    }),
    next: buildQueryString({
      tipo: selectedType || undefined,
      operacao: selectedKind !== "all" ? selectedKind : undefined,
      q: searchQuery || undefined,
      page: pageObj.nextPageNumber,
    }),
    last: buildQueryString({
      tipo: selectedType || undefined,
      operacao: selectedKind !== "all" ? selectedKind : undefined,
      q: searchQuery || undefined,
      page: pageObj.numPages,
    }),
    pages: pageObj.pageNumbers.map((num) => ({
      number: num,
      link: buildQueryString({
        tipo: selectedType || undefined,
        operacao: selectedKind !== "all" ? selectedKind : undefined,
        q: searchQuery || undefined,
        page: num,
      }),
    })),
  };

  const currentUrl =
    "/investimentos/" +
    (buildQueryString({
      tipo: selectedType || undefined,
      operacao: selectedKind !== "all" ? selectedKind : undefined,
      q: searchQuery || undefined,
      page: pageObj.number > 1 ? pageObj.number : undefined,
    })
      ? `?${buildQueryString({
          tipo: selectedType || undefined,
          operacao: selectedKind !== "all" ? selectedKind : undefined,
          q: searchQuery || undefined,
          page: pageObj.number > 1 ? pageObj.number : undefined,
        })}`
      : "");

  const typesMap: Record<number, { id: number; name: string; description: string }> = {};
  for (const t of allSummaries) {
    typesMap[t.id] = { id: t.id, name: t.name, description: t.description };
  }

  const movementsMap: Record<
    number,
    { id: number; investment_type_id: number; kind: InvestmentMovementKind; date: string; amount: number; notes: string }
  > = {};
  for (const m of pageObj.items) {
    movementsMap[m.id] = {
      id: m.id,
      investment_type_id: m.investment_type_id,
      kind: m.kind,
      date: m.date,
      amount: m.amount,
      notes: m.notes,
    };
  }

  res.render("investimentos/index", {
    title: "Investimentos",
    today_iso: todayISO(),
    current_url: currentUrl,
    summaries: allSummaries,
    selected_type: selectedType,
    selected_kind: selectedKind,
    search_query: searchQuery,
    kind_links: kindLinks,
    total_aportado: totalAportado,
    total_resgatado: totalResgatado,
    total_capital_liquido: totalCapitalLiquido,
    total_rendimentos: totalRendimentos,
    saldo_total: saldoTotal,
    rentabilidade_geral_pct: rentabilidadeGeralPct,
    movements: pageObj.items,
    total_movements_count: movements.length,
    page_obj: pageObj,
    pagination_links: paginationLinks,
    distribution_items: distributionItems,
    evolution_labels_json: JSON.stringify(evolutionLabels),
    evolution_capital_json: JSON.stringify(evolutionCapital),
    evolution_patrimonio_json: JSON.stringify(evolutionPatrimonio),
    distribution_labels_json: JSON.stringify(distributionItems.map((d) => d.name)),
    distribution_values_json: JSON.stringify(distributionItems.map((d) => d.saldo)),
    distribution_colors_json: JSON.stringify(distributionItems.map((d) => d.color)),
    types_map_json: JSON.stringify(typesMap),
    movements_map_json: JSON.stringify(movementsMap),
  });
});

// POST /investimentos/tipos/create/
investimentosRouter.post("/tipos/create/", (req: Request, res: Response) => {
  const name = String(req.body.name ?? "").trim();
  const description = String(req.body.description ?? "").trim();
  const returnUrl = buildSafeReturnUrl(req.body.return_to);

  if (!name) {
    addFlash(req, "danger", "Informe o nome do tipo de investimento.");
    res.redirect(returnUrl);
    return;
  }

  if (store.investmentTypes.some((t) => t.name.toLowerCase() === name.toLowerCase())) {
    addFlash(req, "danger", `Já existe um tipo de investimento chamado '${name}'.`);
    res.redirect(returnUrl);
    return;
  }

  const created = store.createInvestmentType({ name, description });
  addFlash(req, "success", `Investimento '${created.name}' cadastrado com sucesso.`);
  res.redirect(returnUrl);
});

// POST /investimentos/tipos/:id/edit/
investimentosRouter.post("/tipos/:id/edit/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const name = String(req.body.name ?? "").trim();
  const description = String(req.body.description ?? "").trim();
  const returnUrl = buildSafeReturnUrl(req.body.return_to);

  if (!store.getInvestmentType(id)) {
    addFlash(req, "danger", "Tipo de investimento não encontrado.");
    res.redirect(returnUrl);
    return;
  }

  if (!name) {
    addFlash(req, "danger", "O nome do tipo de investimento é obrigatório.");
    res.redirect(returnUrl);
    return;
  }

  if (store.investmentTypes.some((t) => t.name.toLowerCase() === name.toLowerCase() && t.id !== id)) {
    addFlash(req, "danger", `Já existe outro tipo de investimento chamado '${name}'.`);
    res.redirect(returnUrl);
    return;
  }

  const updated = store.updateInvestmentType(id, { name, description });
  addFlash(req, "success", `Investimento '${updated?.name}' atualizado.`);
  res.redirect(returnUrl);
});

// POST /investimentos/tipos/:id/delete/
investimentosRouter.post("/tipos/:id/delete/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const returnUrl = buildSafeReturnUrl(req.body.return_to);
  const result = store.deleteInvestmentType(id);

  if (!result.deleted) {
    addFlash(req, "danger", result.error || "Não foi possível excluir o investimento.");
  } else {
    addFlash(req, "success", "Tipo de investimento removido.");
  }
  res.redirect(returnUrl);
});

// POST /investimentos/movs/create/
investimentosRouter.post("/movs/create/", (req: Request, res: Response) => {
  const typeId = Number(req.body.investment_type_id);
  const kind = String(req.body.kind ?? "").trim() as InvestmentMovementKind;
  const date = String(req.body.date ?? "").trim();
  const amountRaw = String(req.body.amount ?? "").trim().replace(",", ".");
  const notes = String(req.body.notes ?? "").trim();
  const returnUrl = buildSafeReturnUrl(req.body.return_to);

  const invType = store.getInvestmentType(typeId);
  if (!invType) {
    addFlash(req, "danger", "Selecione um tipo de investimento válido.");
    res.redirect(returnUrl);
    return;
  }

  if (!VALID_KINDS.has(kind)) {
    addFlash(req, "danger", "Selecione uma operação válida (Aporte, Resgate ou Rendimento).");
    res.redirect(returnUrl);
    return;
  }

  if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    addFlash(req, "danger", "Informe uma data válida.");
    res.redirect(returnUrl);
    return;
  }

  const parsedAmount = Number(amountRaw);
  if (!amountRaw || Number.isNaN(parsedAmount) || parsedAmount === 0) {
    addFlash(req, "danger", "Informe um valor diferente de zero.");
    res.redirect(returnUrl);
    return;
  }

  const normalizedAmount =
    kind === "rendimento" ? round2(parsedAmount) : round2(Math.abs(parsedAmount));

  store.createInvestmentMovement({
    investment_type_id: typeId,
    kind,
    date,
    amount: normalizedAmount,
    notes,
  });

  const label = kind === "aporte" ? "Aporte" : kind === "resgate" ? "Resgate" : "Rendimento";
  addFlash(req, "success", `${label} registrado em '${invType.name}'.`);
  res.redirect(returnUrl);
});

// POST /investimentos/movs/:id/edit/
investimentosRouter.post("/movs/:id/edit/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const typeId = Number(req.body.investment_type_id);
  const kind = String(req.body.kind ?? "").trim() as InvestmentMovementKind;
  const date = String(req.body.date ?? "").trim();
  const amountRaw = String(req.body.amount ?? "").trim().replace(",", ".");
  const notes = String(req.body.notes ?? "").trim();
  const returnUrl = buildSafeReturnUrl(req.body.return_to);

  if (!store.investmentMovements.some((m) => m.id === id)) {
    addFlash(req, "danger", "Movimentação não encontrada.");
    res.redirect(returnUrl);
    return;
  }

  if (!store.getInvestmentType(typeId) || !VALID_KINDS.has(kind)) {
    addFlash(req, "danger", "Dados de investimento ou operação inválidos.");
    res.redirect(returnUrl);
    return;
  }

  if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    addFlash(req, "danger", "Informe uma data válida.");
    res.redirect(returnUrl);
    return;
  }

  const parsedAmount = Number(amountRaw);
  if (!amountRaw || Number.isNaN(parsedAmount) || parsedAmount === 0) {
    addFlash(req, "danger", "Informe um valor diferente de zero.");
    res.redirect(returnUrl);
    return;
  }

  const normalizedAmount =
    kind === "rendimento" ? round2(parsedAmount) : round2(Math.abs(parsedAmount));

  store.updateInvestmentMovement(id, {
    investment_type_id: typeId,
    kind,
    date,
    amount: normalizedAmount,
    notes,
  });

  addFlash(req, "success", "Movimentação atualizada.");
  res.redirect(returnUrl);
});

// POST /investimentos/movs/:id/delete/
investimentosRouter.post("/movs/:id/delete/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const returnUrl = buildSafeReturnUrl(req.body.return_to);
  if (!store.deleteInvestmentMovement(id)) {
    addFlash(req, "danger", "Movimentação não encontrada.");
  } else {
    addFlash(req, "success", "Movimentação removida.");
  }
  res.redirect(returnUrl);
});
