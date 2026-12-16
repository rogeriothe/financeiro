import { Request, Response, Router } from "express";
import multer from "multer";
import { AI_PROVIDERS, configStore } from "../configStore.js";
import { buildQueryString, formatDateTimeLocalInput, paginate, round2 } from "../helpers.js";
import { extractCreditCardInvoiceFromPdf } from "../services/aiInvoice.js";
import { Cartao, EnrichedGasto, store } from "../store.js";
import { taskRunner } from "../tasks.js";

const upload = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: 15 * 1024 * 1024 },
});
export const cartaoRouter = Router();

const DEFAULT_SORT_BY = "data_compra";
const DEFAULT_SORT_DIRECTION = "desc";
const SORTABLE_COLUMNS = new Set([
  "data_compra",
  "descricao",
  "cartao",
  "categoria",
  "cost_center",
  "competencia",
  "parcela_atual",
  "valor_total",
]);

type FormErrors = Record<string, string[]>;

function addFlash(req: Request, tags: "success" | "danger" | "warning" | "info", text: string): void {
  if (!req.session.messages) req.session.messages = [];
  req.session.messages.push({ tags, text });
}

function competenciaPadrao(): string {
  const now = new Date();
  return `${String(now.getMonth() + 1).padStart(2, "0")}/${now.getFullYear()}`;
}

// ==================== CARTÕES ====================

interface CartaoFormValues {
  nome_apelido: string;
  dia_fechamento: string;
  dia_vencimento: string;
  limite_total: string;
}

function defaultCartaoFormValues(cartao?: Cartao | null): CartaoFormValues {
  if (cartao) {
    return {
      nome_apelido: cartao.nome_apelido,
      dia_fechamento: String(cartao.dia_fechamento),
      dia_vencimento: String(cartao.dia_vencimento),
      limite_total: cartao.limite_total.toFixed(2),
    };
  }
  return { nome_apelido: "", dia_fechamento: "", dia_vencimento: "", limite_total: "" };
}

function parseCartaoForm(body: Record<string, unknown>, editingId?: number) {
  const nome_apelido = String(body.nome_apelido ?? "").trim();
  const dia_fechamento = String(body.dia_fechamento ?? "").trim();
  const dia_vencimento = String(body.dia_vencimento ?? "").trim();
  const limite_total = String(body.limite_total ?? "").trim().replace(",", ".");

  const values: CartaoFormValues = { nome_apelido, dia_fechamento, dia_vencimento, limite_total };
  const errors: FormErrors = {};
  const pushErr = (f: string, m: string) => {
    if (!errors[f]) errors[f] = [];
    errors[f].push(m);
  };

  if (!nome_apelido) {
    pushErr("nome_apelido", "Este campo é obrigatório.");
  } else if (
    store.cartoes.some(
      (c) => c.nome_apelido.toLowerCase() === nome_apelido.toLowerCase() && c.id !== editingId
    )
  ) {
    pushErr("nome_apelido", "Já existe um cartão com este nome/apelido.");
  }

  const fech = Number(dia_fechamento);
  if (!Number.isInteger(fech) || fech < 1 || fech > 31) {
    pushErr("dia_fechamento", "Informe um dia entre 1 e 31.");
  }
  const venc = Number(dia_vencimento);
  if (!Number.isInteger(venc) || venc < 1 || venc > 31) {
    pushErr("dia_vencimento", "Informe um dia entre 1 e 31.");
  }
  const lim = Number(limite_total);
  if (!limite_total || Number.isNaN(lim) || lim <= 0) {
    pushErr("limite_total", "O limite total deve ser maior que zero.");
  }

  if (Object.keys(errors).length > 0) {
    return { values, errors };
  }

  return {
    values,
    errors,
    cleaned: {
      nome_apelido,
      dia_fechamento: fech,
      dia_vencimento: venc,
      limite_total: round2(lim),
    },
  };
}

function safeReturnPath(raw: unknown, fallback: string): string {
  const value = String(raw ?? "").trim();
  if (value.startsWith("/") && !value.startsWith("//")) {
    return value;
  }
  return fallback;
}

function buildCartaoContext(opts?: {
  formValues?: CartaoFormValues;
  formErrors?: FormErrors;
  editingCartao?: Cartao | null;
  formVisible?: boolean;
}) {
  const editingCartao = opts?.editingCartao ?? null;
  const formVisible = opts?.formVisible ?? Boolean(editingCartao);
  const cartoes = [...store.cartoes]
    .sort((a, b) => a.nome_apelido.localeCompare(b.nome_apelido, "pt-BR"))
    .map((c) => {
      const enriched = store.enrichCartao(c);
      const limite_utilizado = round2(Math.max(0, enriched.limite_total - enriched.limite_disponivel));
      const uso_pct =
        enriched.limite_total > 0
          ? Math.min(100, Math.round((limite_utilizado / enriched.limite_total) * 100))
          : 0;
      return {
        ...enriched,
        limite_utilizado,
        uso_pct,
      };
    });

  const total_limite = round2(cartoes.reduce((s, c) => s + c.limite_total, 0));
  const total_utilizado = round2(cartoes.reduce((s, c) => s + c.limite_utilizado, 0));
  const total_disponivel = round2(cartoes.reduce((s, c) => s + c.limite_disponivel, 0));
  const total_uso_pct =
    total_limite > 0 ? Math.min(100, Math.round((total_utilizado / total_limite) * 100)) : 0;

  return {
    title: "Cartões",
    cartoes,
    total_limite,
    total_utilizado,
    total_disponivel,
    total_uso_pct,
    editing_cartao: editingCartao,
    form_visible: formVisible,
    form_values: opts?.formValues ?? defaultCartaoFormValues(editingCartao),
    form_errors: opts?.formErrors ?? {},
    form_action: editingCartao ? `/cartao/cartoes/${editingCartao.id}/edit/` : "/cartao/cartoes/create/",
  };
}

cartaoRouter.get("/cartoes/", (_req: Request, res: Response) => {
  res.render("cartao/cartao_list", buildCartaoContext());
});

cartaoRouter.post("/cartoes/create/", (req: Request, res: Response) => {
  const parsed = parseCartaoForm(req.body);
  if (!parsed.cleaned) {
    addFlash(req, "danger", "Corrija os erros do cartão antes de salvar.");
    res.status(400).render(
      "cartao/cartao_list",
      buildCartaoContext({ formValues: parsed.values, formErrors: parsed.errors, formVisible: true })
    );
    return;
  }
  const cartao = store.createCartao(parsed.cleaned);
  addFlash(req, "success", `Cartão '${cartao.nome_apelido}' criado com sucesso.`);
  res.redirect("/cartao/cartoes/");
});

cartaoRouter.get("/cartoes/:id/edit/", (req: Request, res: Response) => {
  const cartao = store.cartoes.find((c) => c.id === Number(req.params.id));
  if (!cartao) {
    res.status(404).send("Cartão não encontrado.");
    return;
  }
  res.render("cartao/cartao_list", buildCartaoContext({ editingCartao: cartao, formVisible: true }));
});

cartaoRouter.post("/cartoes/:id/edit/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const cartao = store.cartoes.find((c) => c.id === id);
  if (!cartao) {
    res.status(404).send("Cartão não encontrado.");
    return;
  }
  const parsed = parseCartaoForm(req.body, id);
  if (!parsed.cleaned) {
    addFlash(req, "danger", "Corrija os erros do cartão antes de salvar.");
    res.status(400).render(
      "cartao/cartao_list",
      buildCartaoContext({
        formValues: parsed.values,
        formErrors: parsed.errors,
        editingCartao: cartao,
        formVisible: true,
      })
    );
    return;
  }
  const updated = store.updateCartao(id, parsed.cleaned);
  addFlash(req, "success", `Cartão '${updated?.nome_apelido}' atualizado.`);
  res.redirect("/cartao/cartoes/");
});

cartaoRouter.post("/cartoes/:id/delete/", (req: Request, res: Response) => {
  const result = store.deleteCartao(Number(req.params.id));
  if (!result.deleted) {
    addFlash(req, "danger", result.error || "Não foi possível excluir o cartão.");
  } else {
    addFlash(req, "success", "Cartão removido.");
  }
  res.redirect("/cartao/cartoes/");
});

// ==================== FATURAS ====================

cartaoRouter.get("/faturas/", (req: Request, res: Response) => {
  const cartoes = [...store.cartoes].sort((a, b) => a.nome_apelido.localeCompare(b.nome_apelido, "pt-BR"));
  const competencias = store.competenciasDisponiveis();
  const hasExplicitCartao = typeof req.query.cartao !== "undefined";
  let selectedCartao = String(req.query.cartao ?? "").trim();
  if (!hasExplicitCartao && cartoes.length > 0) {
    selectedCartao = String(cartoes[0].id);
  }
  const selectedCompetencia = String(req.query.competencia ?? competenciaPadrao()).trim();

  let selectedCard: Cartao | null = null;
  let fatura = null;

  if (selectedCartao) {
    const cardId = Number(selectedCartao);
    const found = store.cartoes.find((c) => c.id === cardId);
    const match = /^(\d{2})\/(\d{4})$/.exec(selectedCompetencia);
    if (found && match) {
      selectedCard = found;
      const mes = Number(match[1]);
      const ano = Number(match[2]);
      if (mes >= 1 && mes <= 12) {
        fatura = store.faturaResumo(found, ano, mes);
      }
    } else {
      selectedCartao = "";
    }
  }

  res.render("cartao/fatura_list", {
    title: "Faturas",
    cartoes,
    competencias,
    selected_cartao: selectedCartao,
    selected_competencia: selectedCompetencia,
    selected_card: selectedCard,
    fatura,
  });
});

// ==================== GASTOS ====================

interface GastoFormValues {
  cartao: string;
  categoria: string;
  cost_center: string;
  data_compra: string;
  descricao: string;
  valor_total: string;
  parcela_atual: string;
  total_parcelas: string;
  observacao: string;
}

function defaultGastoFormValues(gasto?: EnrichedGasto | null): GastoFormValues {
  if (gasto) {
    return {
      cartao: String(gasto.cartao_id),
      categoria: String(gasto.categoria_id),
      cost_center: gasto.cost_center_id ? String(gasto.cost_center_id) : "",
      data_compra: formatDateTimeLocalInput(gasto.data_compra),
      descricao: gasto.descricao,
      valor_total: gasto.valor_total.toFixed(2),
      parcela_atual: String(gasto.parcela_atual),
      total_parcelas: String(gasto.total_parcelas),
      observacao: gasto.observacao,
    };
  }
  return {
    cartao: store.cartoes[0] ? String(store.cartoes[0].id) : "",
    categoria: store.categories[0] ? String(store.categories[0].id) : "",
    cost_center: "",
    data_compra: formatDateTimeLocalInput(new Date().toISOString()),
    descricao: "",
    valor_total: "",
    parcela_atual: "1",
    total_parcelas: "1",
    observacao: "",
  };
}

function parseGastoForm(body: Record<string, unknown>) {
  const cartao = String(body.cartao ?? "").trim();
  const categoria = String(body.categoria ?? "").trim();
  const cost_center = String(body.cost_center ?? "").trim();
  const data_compra = String(body.data_compra ?? "").trim();
  const descricao = String(body.descricao ?? "").trim();
  const valor_total = String(body.valor_total ?? "").trim().replace(",", ".");
  const parcela_atual = String(body.parcela_atual ?? "1").trim();
  const total_parcelas = String(body.total_parcelas ?? "1").trim();
  const observacao = String(body.observacao ?? "").trim();

  const values: GastoFormValues = {
    cartao,
    categoria,
    cost_center,
    data_compra,
    descricao,
    valor_total,
    parcela_atual,
    total_parcelas,
    observacao,
  };
  const errors: FormErrors = {};
  const pushErr = (f: string, m: string) => {
    if (!errors[f]) errors[f] = [];
    errors[f].push(m);
  };

  const cartaoId = Number(cartao);
  if (!cartao || !store.cartoes.some((c) => c.id === cartaoId)) {
    pushErr("cartao", "Selecione um cartão válido.");
  }
  const categoriaId = Number(categoria);
  if (!categoria || !store.getCategory(categoriaId)) {
    pushErr("categoria", "Selecione uma categoria válida.");
  }
  let costCenterId: number | null = null;
  if (cost_center) {
    const ccId = Number(cost_center);
    if (!store.getCostCenter(ccId)) {
      pushErr("cost_center", "Centro de custo inválido.");
    } else {
      costCenterId = ccId;
    }
  }
  if (!data_compra || Number.isNaN(new Date(data_compra).getTime())) {
    pushErr("data_compra", "Informe uma data e hora válidas.");
  }
  if (!descricao) {
    pushErr("descricao", "Este campo é obrigatório.");
  }
  const valorNum = Number(valor_total);
  if (!valor_total || Number.isNaN(valorNum) || valorNum <= 0) {
    pushErr("valor_total", "O valor total deve ser maior que zero.");
  }
  const pAtual = Number(parcela_atual);
  const pTotal = Number(total_parcelas);
  if (!Number.isInteger(pTotal) || pTotal < 1) {
    pushErr("total_parcelas", "Informe ao menos uma parcela.");
  }
  if (!Number.isInteger(pAtual) || pAtual < 1) {
    pushErr("parcela_atual", "A parcela atual deve ser maior ou igual a 1.");
  } else if (Number.isInteger(pTotal) && pAtual > pTotal) {
    pushErr("parcela_atual", "A parcela atual não pode ser maior que o total de parcelas.");
  }

  if (Object.keys(errors).length > 0) {
    return { values, errors };
  }

  return {
    values,
    errors,
    cleaned: {
      cartao_id: cartaoId,
      categoria_id: categoriaId,
      cost_center_id: costCenterId,
      data_compra: data_compra.length === 16 ? `${data_compra}:00` : data_compra,
      descricao,
      valor_total: round2(valorNum),
      parcela_atual: pAtual,
      total_parcelas: pTotal,
      observacao,
    },
  };
}

function buildGastoContext(
  req: Request,
  opts?: {
    formValues?: GastoFormValues;
    formErrors?: FormErrors;
    editingGasto?: EnrichedGasto | null;
    formVisible?: boolean;
    returnTo?: string;
  }
) {
  const editingGasto = opts?.editingGasto ?? null;
  const formVisible = opts?.formVisible ?? Boolean(editingGasto);

  const searchQuery = String(req.query.q ?? "").trim();
  const selectedCartao = String(req.query.cartao ?? "").trim();
  const selectedCategoria = String(req.query.categoria ?? "").trim();
  const selectedCompetencia = String(req.query.competencia ?? "").trim();
  const rawSort = String(req.query.sort ?? DEFAULT_SORT_BY);
  const sortBy = SORTABLE_COLUMNS.has(rawSort) ? rawSort : DEFAULT_SORT_BY;
  const rawDir = String(req.query.dir ?? DEFAULT_SORT_DIRECTION);
  const sortDirection = rawDir === "asc" || rawDir === "desc" ? rawDir : DEFAULT_SORT_DIRECTION;
  const rawPage = Number(req.query.page ?? 1);

  let gastos = store.gastos.map((g) => store.enrichGasto(g));

  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    gastos = gastos.filter(
      (g) =>
        g.descricao.toLowerCase().includes(q) ||
        g.categoria.description.toLowerCase().includes(q) ||
        (g.cost_center?.description.toLowerCase().includes(q) ?? false)
    );
  }
  if (selectedCartao) {
    const cid = Number(selectedCartao);
    if (Number.isInteger(cid)) gastos = gastos.filter((g) => g.cartao_id === cid);
  }
  if (selectedCategoria) {
    const catId = Number(selectedCategoria);
    if (Number.isInteger(catId)) gastos = gastos.filter((g) => g.categoria_id === catId);
  }
  if (selectedCompetencia) {
    gastos = gastos.filter((g) =>
      g.parcelas_projetadas.some((p) => p.competencia === selectedCompetencia)
    );
  }

  const dirMult = sortDirection === "desc" ? -1 : 1;
  gastos.sort((a, b) => {
    let diff = 0;
    switch (sortBy) {
      case "data_compra":
        diff = a.data_compra.localeCompare(b.data_compra) * dirMult;
        break;
      case "descricao":
        diff = a.descricao.localeCompare(b.descricao, "pt-BR") * dirMult;
        break;
      case "cartao":
        diff = a.cartao.nome_apelido.localeCompare(b.cartao.nome_apelido, "pt-BR") * dirMult;
        break;
      case "categoria":
        diff = a.categoria.description.localeCompare(b.categoria.description, "pt-BR") * dirMult;
        break;
      case "cost_center":
        diff = (a.cost_center?.description ?? "").localeCompare(b.cost_center?.description ?? "", "pt-BR") * dirMult;
        break;
      case "competencia":
        diff = a.competencia_label.localeCompare(b.competencia_label) * dirMult;
        break;
      case "parcela_atual":
        diff = (a.parcela_atual - b.parcela_atual) * dirMult;
        break;
      case "valor_total":
        diff = (a.valor_total - b.valor_total) * dirMult;
        break;
      default:
        diff = 0;
    }
    return diff !== 0 ? diff : b.data_compra.localeCompare(a.data_compra);
  });

  const pageObj = paginate(gastos, rawPage, 10);
  const totalGastos = round2(pageObj.items.reduce((sum, g) => sum + g.valor_total, 0));
  const totalFilteredValor = round2(gastos.reduce((sum, g) => sum + g.valor_total, 0));
  const limiteTotal = round2(store.cartoes.reduce((sum, c) => sum + c.limite_total, 0));
  const limiteUtilizado = round2(store.gastos.reduce((sum, g) => sum + g.valor_total, 0));
  const limiteUsoPct =
    limiteTotal > 0 ? Math.min(100, Math.round((limiteUtilizado / limiteTotal) * 100)) : 0;

  const sortLinks: Record<string, string> = {};
  for (const col of SORTABLE_COLUMNS) {
    const nextDir = sortBy === col && sortDirection === "desc" ? "asc" : "desc";
    sortLinks[col] = buildQueryString({
      q: searchQuery,
      cartao: selectedCartao,
      categoria: selectedCategoria,
      competencia: selectedCompetencia,
      sort: col,
      dir: nextDir,
    });
  }

  const paginationLinks = {
    first: buildQueryString({
      q: searchQuery,
      cartao: selectedCartao,
      categoria: selectedCategoria,
      competencia: selectedCompetencia,
      sort: sortBy,
      dir: sortDirection,
      page: 1,
    }),
    previous: buildQueryString({
      q: searchQuery,
      cartao: selectedCartao,
      categoria: selectedCategoria,
      competencia: selectedCompetencia,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.previousPageNumber,
    }),
    next: buildQueryString({
      q: searchQuery,
      cartao: selectedCartao,
      categoria: selectedCategoria,
      competencia: selectedCompetencia,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.nextPageNumber,
    }),
    last: buildQueryString({
      q: searchQuery,
      cartao: selectedCartao,
      categoria: selectedCategoria,
      competencia: selectedCompetencia,
      sort: sortBy,
      dir: sortDirection,
      page: pageObj.numPages,
    }),
    pages: pageObj.pageNumbers.map((num) => ({
      number: num,
      link: buildQueryString({
        q: searchQuery,
        cartao: selectedCartao,
        categoria: selectedCategoria,
        competencia: selectedCompetencia,
        sort: sortBy,
        dir: sortDirection,
        page: num,
      }),
    })),
  };

  const currentQuery = buildQueryString({
    q: searchQuery,
    cartao: selectedCartao,
    categoria: selectedCategoria,
    competencia: selectedCompetencia,
    sort: sortBy !== DEFAULT_SORT_BY ? sortBy : "",
    dir: sortDirection !== DEFAULT_SORT_DIRECTION ? sortDirection : "",
    page: pageObj.number > 1 ? pageObj.number : "",
  });
  const computedReturnUrl = currentQuery ? `/cartao/gastos/?${currentQuery}` : "/cartao/gastos/";
  const currentGastosUrl = opts?.returnTo ? safeReturnPath(opts.returnTo, computedReturnUrl) : computedReturnUrl;
  const editQuerySuffix = currentQuery ? `?${currentQuery}` : "";
  const hasActiveFilters = Boolean(searchQuery || selectedCartao || selectedCategoria || selectedCompetencia);

  const rawImportTaskId = Number(req.query.import_task ?? 0);
  const activeImportTask =
    Number.isInteger(rawImportTaskId) && rawImportTaskId > 0
      ? taskRunner.getTask(rawImportTaskId) ?? null
      : null;
  const activeAI = configStore.getActiveAI();

  return {
    title: "Gastos do cartão",
    gastos: pageObj.items,
    page_obj: pageObj,
    total_filtered_count: gastos.length,
    total_filtered_valor: totalFilteredValor,
    has_active_filters: hasActiveFilters,
    current_gastos_url: currentGastosUrl,
    edit_query_suffix: editQuerySuffix,
    active_import_task: activeImportTask,
    active_ai: {
      provider: activeAI.provider,
      provider_label: AI_PROVIDERS[activeAI.provider].label,
      model: activeAI.model,
      key_configured: configStore.getProviderSecretStatus(activeAI.provider).configured,
    },
    editing_gasto: editingGasto,
    form_visible: formVisible,
    form_values: opts?.formValues ?? defaultGastoFormValues(editingGasto),
    form_errors: opts?.formErrors ?? {},
    form_action: editingGasto ? `/cartao/gastos/${editingGasto.id}/edit/` : "/cartao/gastos/create/",
    cartoes: [...store.cartoes].sort((a, b) => a.nome_apelido.localeCompare(b.nome_apelido, "pt-BR")),
    categorias: [...store.categories].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    cost_centers: [...store.costCenters].sort((a, b) => a.description.localeCompare(b.description, "pt-BR")),
    selected_cartao: selectedCartao,
    selected_categoria: selectedCategoria,
    selected_competencia: selectedCompetencia,
    competencias: store.competenciasDisponiveis(),
    total_gastos: totalGastos,
    limite_total: limiteTotal,
    limite_utilizado: limiteUtilizado,
    limite_uso_pct: limiteUsoPct,
    search_query: searchQuery,
    sort_by: sortBy,
    sort_direction: sortDirection,
    sort_links: sortLinks,
    pagination_links: paginationLinks,
  };
}

cartaoRouter.get("/gastos/", (req: Request, res: Response) => {
  res.render("cartao/gasto_list", buildGastoContext(req));
});

cartaoRouter.post("/gastos/create/", (req: Request, res: Response) => {
  const returnTo = safeReturnPath(req.body.return_to, "/cartao/gastos/");
  const parsed = parseGastoForm(req.body);
  if (!parsed.cleaned) {
    addFlash(req, "danger", "Corrija os erros do gasto antes de salvar.");
    res.status(400).render(
      "cartao/gasto_list",
      buildGastoContext(req, {
        formValues: parsed.values,
        formErrors: parsed.errors,
        formVisible: true,
        returnTo,
      })
    );
    return;
  }
  const gasto = store.createGasto(parsed.cleaned);
  addFlash(req, "success", `Gasto '${gasto.descricao}' criado com sucesso.`);
  res.redirect(returnTo);
});

cartaoRouter.post("/gastos/import/", (req: Request, res: Response) => {
  upload.single("pdf_file")(req, res, async (uploadErr) => {
    if (uploadErr) {
      addFlash(req, "danger", "Arquivo inválido ou maior que o limite permitido de 15 MB.");
      res.redirect("/cartao/gastos/");
      return;
    }

    const file = req.file;
    const cartaoId = Number(req.body.cartao);
    const targetCard = store.cartoes.find((c) => c.id === cartaoId);
    const isPdfName = Boolean(file?.originalname.toLowerCase().endsWith(".pdf"));
    const hasPdfMagic = Boolean(file && file.buffer.subarray(0, 5).toString("ascii") === "%PDF-");

    if (!file || !targetCard || (!isPdfName && file.mimetype !== "application/pdf") || !hasPdfMagic) {
      addFlash(req, "danger", "Selecione um cartão e envie um arquivo PDF válido.");
      res.redirect("/cartao/gastos/");
      return;
    }

    const activeAI = configStore.getActiveAI();
    const pdfBuffer = Buffer.from(file.buffer);
    const filename = file.originalname;

    const task = await taskRunner.enqueue({
      kind: "pdf_import",
      title: `${targetCard.nome_apelido} · ${filename}`,
      provider: activeAI.provider,
      model: activeAI.model,
      handler: async () => {
        const extracted = await extractCreditCardInvoiceFromPdf({
          pdfBuffer,
          filename,
          categories: store.categories,
        });

        for (const item of extracted.items) {
          store.createGasto({
            cartao_id: targetCard.id,
            categoria_id: item.categoria_id,
            cost_center_id: null,
            data_compra: item.data_compra,
            descricao: item.descricao,
            valor_total: item.valor_total,
            parcela_atual: item.parcela_atual,
            total_parcelas: item.total_parcelas,
            observacao: item.observacao,
          });
        }

        const n = extracted.items.length;
        return {
          summary: `${n} ${n === 1 ? "gasto importado" : "gastos importados"} para ${targetCard.nome_apelido} via ${AI_PROVIDERS[extracted.provider].label} (${extracted.model}).`,
          resultCount: n,
        };
      },
    });

    if (task.status === "failed") {
      addFlash(req, "danger", task.error || "Não foi possível importar a fatura PDF.");
    } else if (task.status === "succeeded") {
      addFlash(req, "success", task.summary);
    } else {
      addFlash(
        req,
        "info",
        `Importação de '${filename}' enfileirada em segundo plano (${AI_PROVIDERS[activeAI.provider].label}).`
      );
    }

    res.redirect(`/cartao/gastos/?import_task=${task.id}`);
  });
});

cartaoRouter.get("/gastos/:id/edit/", (req: Request, res: Response) => {
  const raw = store.gastos.find((g) => g.id === Number(req.params.id));
  if (!raw) {
    res.status(404).send("Gasto não encontrado.");
    return;
  }
  const editingGasto = store.enrichGasto(raw);
  res.render("cartao/gasto_list", buildGastoContext(req, { editingGasto, formVisible: true }));
});

cartaoRouter.post("/gastos/:id/edit/", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const raw = store.gastos.find((g) => g.id === id);
  if (!raw) {
    res.status(404).send("Gasto não encontrado.");
    return;
  }
  const editingGasto = store.enrichGasto(raw);
  const returnTo = safeReturnPath(req.body.return_to, "/cartao/gastos/");
  const parsed = parseGastoForm(req.body);
  if (!parsed.cleaned) {
    addFlash(req, "danger", "Corrija os erros do gasto antes de salvar.");
    res.status(400).render(
      "cartao/gasto_list",
      buildGastoContext(req, {
        formValues: parsed.values,
        formErrors: parsed.errors,
        editingGasto,
        formVisible: true,
        returnTo,
      })
    );
    return;
  }
  const updated = store.updateGasto(id, parsed.cleaned);
  addFlash(req, "success", `Gasto '${updated?.descricao}' atualizado.`);
  res.redirect(returnTo);
});

cartaoRouter.post("/gastos/:id/delete/", (req: Request, res: Response) => {
  if (!store.deleteGasto(Number(req.params.id))) {
    res.status(404).send("Gasto não encontrado.");
    return;
  }
  addFlash(req, "success", "Gasto removido.");
  const returnTo = safeReturnPath(req.body.return_to, "/cartao/gastos/");
  res.redirect(returnTo);
});
