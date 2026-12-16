import { clampDay, round2, shiftMonth, toISODate } from "./helpers.js";

export type PaymentMethod = "PIX" | "Espécie" | "Crédito" | "Débito";

export const PAYMENT_METHODS: PaymentMethod[] = ["PIX", "Espécie", "Crédito", "Débito"];

export interface Category {
  id: number;
  description: string;
}

export interface CostCenter {
  id: number;
  description: string;
}

export interface Entry {
  id: number;
  description: string;
  category_id: number;
  cost_center_id: number | null;
  forma_pagamento: PaymentMethod;
  due_date: string; // YYYY-MM-DD
  original_value: number; // positive = Recebimento, negative = Pagamento
  received_value: number | null;
  payment_date: string | null; // YYYY-MM-DD
  fatura: string | null;
  comprovante: string | null;
  created_at: string;
  updated_at: string;
}

export interface EnrichedEntry extends Entry {
  category: Category;
  cost_center: CostCenter | null;
  kind: "Recebimento" | "Pagamento";
  status: "Liquidado" | "Em aberto";
  original_value_abs: number;
  received_value_abs: number;
}

export type InboxSource = "telegram" | "web" | "email" | "csv" | "api" | "other";
export type InboxStatus = "pending" | "imported" | "discarded";
export type InboxAIStatus = "not_processed" | "pending" | "processing" | "processed" | "error";
export type InboxTransactionType = "" | "expense" | "income";

export const INBOX_SOURCE_LABELS: Record<InboxSource, string> = {
  telegram: "Telegram",
  web: "Upload web",
  email: "E-mail",
  csv: "CSV",
  api: "API",
  other: "Outra origem",
};

export const INBOX_AI_STATUS_LABELS: Record<InboxAIStatus, string> = {
  not_processed: "Não processado",
  pending: "Na fila",
  processing: "Processando",
  processed: "Processado",
  error: "Erro",
};

export interface InboxItem {
  id: number;
  source: InboxSource;
  status: InboxStatus;
  ai_status: InboxAIStatus;
  attachment: string | null;
  original_filename: string;
  mime_type: string;
  original_text: string;
  description: string;
  amount: number | null;
  transaction_date: string | null;
  transaction_type: InboxTransactionType;
  payment_method: "" | PaymentMethod;
  recipient_name: string;
  category_id: number | null;
  cost_center_id: number | null;
  ai_provider: string;
  ai_model: string;
  ai_confidence: number | null;
  ai_error: string;
  imported_entry_id: number | null;
  received_at: string;
  imported_at: string | null;
  manually_edited_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EnrichedInboxItem extends InboxItem {
  category: Category | null;
  cost_center: CostCenter | null;
  imported_entry: Entry | null;
  source_display: string;
  ai_status_display: string;
  is_pending: boolean;
  is_imported: boolean;
  is_manually_edited: boolean;
  attachment_is_image: boolean;
  signed_amount: number | null;
}

export interface Cartao {
  id: number;
  nome_apelido: string;
  dia_fechamento: number;
  dia_vencimento: number;
  limite_total: number;
  created_at: string;
  updated_at: string;
}

export interface EnrichedCartao extends Cartao {
  limite_utilizado: number;
  limite_disponivel: number;
}

export interface Gasto {
  id: number;
  cartao_id: number;
  categoria_id: number;
  cost_center_id: number | null;
  data_compra: string; // ISO datetime
  descricao: string;
  valor_total: number;
  parcela_atual: number;
  total_parcelas: number;
  observacao: string;
  created_at: string;
  updated_at: string;
}

export interface ParcelaProjetada {
  parcela: number;
  competencia: string; // MM/YYYY
  valor: number;
}

export interface EnrichedGasto extends Gasto {
  cartao: Cartao;
  categoria: Category;
  cost_center: CostCenter | null;
  valor_parcela: number;
  competencia_label: string;
  parcelas_projetadas: ParcelaProjetada[];
}

export interface ItemFatura {
  gasto: EnrichedGasto;
  numero_parcela: number;
  competencia: string;
  valor: number;
}

export interface ResumoFatura {
  cartao: Cartao;
  competencia: { ano: number; mes: number; label: string };
  data_inicio: string;
  data_fechamento: string;
  data_vencimento: string;
  itens: ItemFatura[];
  total: number;
}

export interface TaskList {
  id: number;
  name: string;
  created_at: string;
}

export interface Task {
  id: number;
  task_list: number;
  title: string;
  description: string;
  is_completed: boolean;
  order: number;
  created_at: string;
}

export type InvestmentMovementKind = "aporte" | "resgate" | "rendimento";

export const INVESTMENT_MOVEMENT_LABELS: Record<InvestmentMovementKind, string> = {
  aporte: "Aporte",
  resgate: "Resgate",
  rendimento: "Rendimento",
};

export interface InvestmentType {
  id: number;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface InvestmentMovement {
  id: number;
  investment_type_id: number;
  kind: InvestmentMovementKind;
  date: string; // YYYY-MM-DD
  amount: number; // positive for aporte/resgate; positive or negative for rendimento
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface EnrichedInvestmentMovement extends InvestmentMovement {
  investment_type: InvestmentType;
  kind_label: string;
}

export interface InvestmentTypeSummary extends InvestmentType {
  total_aportado: number;
  total_resgatado: number;
  capital_liquido: number;
  total_rendimentos: number;
  saldo_atual: number;
  rentabilidade_pct: number;
  movements_count: number;
}

// In-memory store (data resets when container restarts/sleeps)
class InMemoryStore {
  categories: Category[] = [];
  costCenters: CostCenter[] = [];
  entries: Entry[] = [];
  inboxItems: InboxItem[] = [];
  cartoes: Cartao[] = [];
  gastos: Gasto[] = [];
  taskLists: TaskList[] = [];
  tasks: Task[] = [];
  investmentTypes: InvestmentType[] = [];
  investmentMovements: InvestmentMovement[] = [];

  private nextIds = {
    category: 1,
    costCenter: 1,
    entry: 1,
    inboxItem: 1,
    cartao: 1,
    gasto: 1,
    taskList: 1,
    task: 1,
    investmentType: 1,
    investmentMovement: 1,
  };

  constructor() {
    this.seed();
  }

  private seed(): void {
    const now = new Date();
    const curYear = now.getFullYear();
    const curMonth = now.getMonth() + 1;

    const monthDate = (offset: number, day: number): string => {
      const [y, m] = shiftMonth(curYear, curMonth, offset);
      return toISODate(y, m, clampDay(y, m, day));
    };

    const monthDateTime = (offset: number, day: number, hour = 14, min = 30): string => {
      const [y, m] = shiftMonth(curYear, curMonth, offset);
      const d = clampDay(y, m, day);
      return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}T${String(hour).padStart(2, "0")}:${String(min).padStart(2, "0")}:00`;
    };

    // Categories (from sample_entries.json + common financial categories)
    const categoryNames = [
      "Mensalidades",
      "Serviços",
      "Treinamentos",
      "Alimentação",
      "Moradia",
      "Transporte",
      "Saúde",
      "Lazer",
    ];
    for (const description of categoryNames) {
      this.categories.push({ id: this.nextIds.category++, description });
    }

    // Cost Centers
    const costCenterNames = ["Pessoal", "Casa", "Escritório", "Projetos"];
    for (const description of costCenterNames) {
      this.costCenters.push({ id: this.nextIds.costCenter++, description });
    }

    // Seed Entries spanning the last 4 months + current month
    const seedEntries: Omit<Entry, "id" | "created_at" | "updated_at">[] = [
      {
        description: "Mensalidade consultoria",
        category_id: 1,
        cost_center_id: 3,
        forma_pagamento: "PIX",
        due_date: monthDate(-3, 10),
        original_value: 4200.0,
        received_value: 4200.0,
        payment_date: monthDate(-3, 9),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Aluguel e condomínio",
        category_id: 5,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(-3, 5),
        original_value: -2150.0,
        received_value: -2150.0,
        payment_date: monthDate(-3, 5),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Projeto portal financeiro",
        category_id: 2,
        cost_center_id: 4,
        forma_pagamento: "PIX",
        due_date: monthDate(-2, 12),
        original_value: 5600.0,
        received_value: 5600.0,
        payment_date: monthDate(-2, 12),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Fornecedor de internet",
        category_id: 2,
        cost_center_id: 2,
        forma_pagamento: "Débito",
        due_date: monthDate(-2, 15),
        original_value: -150.0,
        received_value: -150.0,
        payment_date: monthDate(-2, 15),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Aluguel e condomínio",
        category_id: 5,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(-2, 5),
        original_value: -2150.0,
        received_value: -2150.0,
        payment_date: monthDate(-2, 5),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Mensalidade clientes",
        category_id: 1,
        cost_center_id: 3,
        forma_pagamento: "PIX",
        due_date: monthDate(-1, 10),
        original_value: 4850.0,
        received_value: 4850.0,
        payment_date: monthDate(-1, 10),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Supermercado do mês",
        category_id: 4,
        cost_center_id: 2,
        forma_pagamento: "Débito",
        due_date: monthDate(-1, 18),
        original_value: -980.5,
        received_value: -980.5,
        payment_date: monthDate(-1, 18),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Aluguel e condomínio",
        category_id: 5,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(-1, 5),
        original_value: -2150.0,
        received_value: -2150.0,
        payment_date: monthDate(-1, 5),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Aluguel e condomínio",
        category_id: 5,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 5),
        original_value: -2150.0,
        received_value: -2150.0,
        payment_date: monthDate(0, 5),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Plano de saúde",
        category_id: 7,
        cost_center_id: 1,
        forma_pagamento: "Débito",
        due_date: monthDate(0, 8),
        original_value: -640.0,
        received_value: null,
        payment_date: null,
        fatura: null,
        comprovante: null,
      },
      {
        description: "Mensalidade atual",
        category_id: 1,
        cost_center_id: 3,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 10),
        original_value: 5200.0,
        received_value: 5200.0,
        payment_date: monthDate(0, 9),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Fornecedor de internet",
        category_id: 2,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 15),
        original_value: -150.0,
        received_value: -150.0,
        payment_date: monthDate(0, 14),
        fatura: null,
        comprovante: null,
      },
      {
        description: "Curso online",
        category_id: 3,
        cost_center_id: 1,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 20),
        original_value: -400.0,
        received_value: null,
        payment_date: null,
        fatura: null,
        comprovante: null,
      },
      {
        description: "Energia elétrica",
        category_id: 5,
        cost_center_id: 2,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 22),
        original_value: -285.4,
        received_value: null,
        payment_date: null,
        fatura: null,
        comprovante: null,
      },
      {
        description: "Consultoria projeto web",
        category_id: 2,
        cost_center_id: 4,
        forma_pagamento: "PIX",
        due_date: monthDate(0, 26),
        original_value: 1850.0,
        received_value: null,
        payment_date: null,
        fatura: null,
        comprovante: null,
      },
    ];

    const nowIso = now.toISOString();
    for (const item of seedEntries) {
      this.entries.push({
        id: this.nextIds.entry++,
        ...item,
        created_at: nowIso,
        updated_at: nowIso,
      });
    }

    // Seed Inbox Items
    this.inboxItems.push(
      {
        id: this.nextIds.inboxItem++,
        source: "telegram",
        status: "pending",
        ai_status: "processed",
        attachment: null,
        original_filename: "",
        mime_type: "",
        original_text: "PIX enviado R$ 285,40 para Companhia de Energia - conta de luz",
        description: "Energia elétrica",
        amount: 285.4,
        transaction_date: monthDate(0, 15),
        transaction_type: "expense",
        payment_method: "PIX",
        recipient_name: "Companhia de Energia",
        category_id: 5,
        cost_center_id: 2,
        ai_provider: "gemini",
        ai_model: "gemini-2.5-flash",
        ai_confidence: 0.94,
        ai_error: "",
        imported_entry_id: null,
        received_at: nowIso,
        imported_at: null,
        manually_edited_at: null,
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.inboxItem++,
        source: "web",
        status: "pending",
        ai_status: "not_processed",
        attachment: null,
        original_filename: "",
        mime_type: "",
        original_text: "Almoço com cliente no restaurante central R$ 118,90 no débito",
        description: "Almoço com cliente",
        amount: 118.9,
        transaction_date: monthDate(0, 12),
        transaction_type: "expense",
        payment_method: "Débito",
        recipient_name: "Restaurante Central",
        category_id: 4,
        cost_center_id: 3,
        ai_provider: "",
        ai_model: "",
        ai_confidence: null,
        ai_error: "",
        imported_entry_id: null,
        received_at: nowIso,
        imported_at: null,
        manually_edited_at: null,
        created_at: nowIso,
        updated_at: nowIso,
      }
    );

    // Seed Cartões
    this.cartoes.push(
      {
        id: this.nextIds.cartao++,
        nome_apelido: "Nubank",
        dia_fechamento: 5,
        dia_vencimento: 12,
        limite_total: 8000.0,
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.cartao++,
        nome_apelido: "Itaú Platinum",
        dia_fechamento: 15,
        dia_vencimento: 22,
        limite_total: 12000.0,
        created_at: nowIso,
        updated_at: nowIso,
      }
    );

    // Seed Gastos no cartão
    this.gastos.push(
      {
        id: this.nextIds.gasto++,
        cartao_id: 1,
        categoria_id: 4,
        cost_center_id: 2,
        data_compra: monthDateTime(0, 3, 18, 15),
        descricao: "Mercado Bairro",
        valor_total: 420.8,
        parcela_atual: 1,
        total_parcelas: 1,
        observacao: "Compras da semana",
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.gasto++,
        cartao_id: 1,
        categoria_id: 3,
        cost_center_id: 1,
        data_compra: monthDateTime(-1, 20, 11, 0),
        descricao: "Monitor 27 polegadas",
        valor_total: 1800.0,
        parcela_atual: 1,
        total_parcelas: 6,
        observacao: "Parcelado em 6x sem juros",
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.gasto++,
        cartao_id: 2,
        categoria_id: 6,
        cost_center_id: 1,
        data_compra: monthDateTime(0, 10, 9, 45),
        descricao: "Passagem aérea",
        valor_total: 1350.0,
        parcela_atual: 1,
        total_parcelas: 3,
        observacao: "Viagem a trabalho",
        created_at: nowIso,
        updated_at: nowIso,
      }
    );

    // Seed TaskLists & Tasks
    this.taskLists.push(
      { id: this.nextIds.taskList++, name: "A Fazer", created_at: nowIso },
      { id: this.nextIds.taskList++, name: "Em Andamento", created_at: nowIso },
      { id: this.nextIds.taskList++, name: "Concluído", created_at: nowIso }
    );

    this.tasks.push(
      {
        id: this.nextIds.task++,
        task_list: 1,
        title: "Revisar comprovantes da Inbox",
        description: "Validar lançamentos recebidos e liquidar contas abertas",
        is_completed: false,
        order: 0,
        created_at: nowIso,
      },
      {
        id: this.nextIds.task++,
        task_list: 1,
        title: "Conferir fatura do Nubank",
        description: "Verificar parcelas do mês atual",
        is_completed: false,
        order: 1,
        created_at: nowIso,
      },
      {
        id: this.nextIds.task++,
        task_list: 2,
        title: "Conciliar despesas do escritório",
        description: "",
        is_completed: false,
        order: 0,
        created_at: nowIso,
      },
      {
        id: this.nextIds.task++,
        task_list: 3,
        title: "Pagar internet",
        description: "Comprovante salvo",
        is_completed: true,
        order: 0,
        created_at: nowIso,
      }
    );

    // Seed Investment Types & Movements
    this.investmentTypes.push(
      {
        id: this.nextIds.investmentType++,
        name: "Tesouro Selic 2029",
        description: "Reserva de emergência com liquidez diária e baixo risco",
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.investmentType++,
        name: "CDB 100% CDI",
        description: "Renda fixa bancária para objetivos de médio prazo",
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: this.nextIds.investmentType++,
        name: "Fundos Imobiliários (FIIs)",
        description: "Carteira de FIIs de logística e recebíveis para renda mensal",
        created_at: nowIso,
        updated_at: nowIso,
      }
    );

    const seedMovements: Omit<InvestmentMovement, "id" | "created_at" | "updated_at">[] = [
      { investment_type_id: 1, kind: "aporte", date: monthDate(-4, 5), amount: 8000.0, notes: "Aporte inicial reserva" },
      { investment_type_id: 2, kind: "aporte", date: monthDate(-4, 10), amount: 5000.0, notes: "Aplicação CDB banco digital" },
      { investment_type_id: 1, kind: "rendimento", date: monthDate(-3, 28), amount: 74.2, notes: "Rendimento mensal Selic" },
      { investment_type_id: 2, kind: "rendimento", date: monthDate(-3, 28), amount: 46.8, notes: "Juros mensais CDI" },
      { investment_type_id: 3, kind: "aporte", date: monthDate(-3, 12), amount: 3500.0, notes: "Compra de cotas iniciais" },
      { investment_type_id: 1, kind: "aporte", date: monthDate(-2, 6), amount: 1500.0, notes: "Reforço mensal" },
      { investment_type_id: 1, kind: "rendimento", date: monthDate(-2, 28), amount: 89.4, notes: "Rendimento mensal Selic" },
      { investment_type_id: 2, kind: "rendimento", date: monthDate(-2, 28), amount: 49.1, notes: "Juros mensais CDI" },
      { investment_type_id: 3, kind: "rendimento", date: monthDate(-2, 15), amount: 34.5, notes: "Proventos mensais FIIs" },
      { investment_type_id: 2, kind: "resgate", date: monthDate(-1, 14), amount: 1000.0, notes: "Resgate parcial para despesa prevista" },
      { investment_type_id: 3, kind: "aporte", date: monthDate(-1, 18), amount: 1500.0, notes: "Novas cotas FIIs" },
      { investment_type_id: 1, kind: "rendimento", date: monthDate(-1, 28), amount: 93.1, notes: "Rendimento mensal Selic" },
      { investment_type_id: 2, kind: "rendimento", date: monthDate(-1, 28), amount: 41.2, notes: "Juros mensais CDI" },
      { investment_type_id: 3, kind: "rendimento", date: monthDate(-1, 15), amount: 48.9, notes: "Dividendos FIIs" },
      { investment_type_id: 1, kind: "aporte", date: monthDate(0, 5), amount: 1200.0, notes: "Aporte mensal programado" },
      { investment_type_id: 1, kind: "rendimento", date: monthDate(0, 15), amount: 102.6, notes: "Rendimento acumulado no mês" },
      { investment_type_id: 2, kind: "rendimento", date: monthDate(0, 15), amount: 39.8, notes: "Rendimento CDI" },
      { investment_type_id: 3, kind: "rendimento", date: monthDate(0, 15), amount: 52.4, notes: "Proventos do mês" },
    ];

    for (const mov of seedMovements) {
      this.investmentMovements.push({
        id: this.nextIds.investmentMovement++,
        ...mov,
        created_at: nowIso,
        updated_at: nowIso,
      });
    }
  }

  getCategory(id: number | null): Category | null {
    if (id === null) return null;
    return this.categories.find((c) => c.id === id) ?? null;
  }

  getCostCenter(id: number | null): CostCenter | null {
    if (id === null) return null;
    return this.costCenters.find((c) => c.id === id) ?? null;
  }

  enrichEntry(entry: Entry): EnrichedEntry {
    const category = this.getCategory(entry.category_id) ?? { id: 0, description: "Sem categoria" };
    const cost_center = this.getCostCenter(entry.cost_center_id);
    return {
      ...entry,
      category,
      cost_center,
      kind: entry.original_value >= 0 ? "Recebimento" : "Pagamento",
      status: entry.payment_date ? "Liquidado" : "Em aberto",
      original_value_abs: Math.abs(entry.original_value),
      received_value_abs: Math.abs(entry.received_value ?? 0),
    };
  }

  getAllEntries(): EnrichedEntry[] {
    return this.entries.map((e) => this.enrichEntry(e));
  }

  createEntry(data: Omit<Entry, "id" | "created_at" | "updated_at">): Entry {
    const nowIso = new Date().toISOString();
    const entry: Entry = {
      id: this.nextIds.entry++,
      ...data,
      created_at: nowIso,
      updated_at: nowIso,
    };
    this.entries.push(entry);
    return entry;
  }

  updateEntry(id: number, patch: Partial<Omit<Entry, "id" | "created_at">>): Entry | null {
    const entry = this.entries.find((e) => e.id === id);
    if (!entry) return null;
    Object.assign(entry, patch, { updated_at: new Date().toISOString() });
    return entry;
  }

  deleteEntry(id: number): boolean {
    const idx = this.entries.findIndex((e) => e.id === id);
    if (idx === -1) return false;
    this.entries.splice(idx, 1);
    return true;
  }

  // Inbox helpers
  enrichInboxItem(item: InboxItem): EnrichedInboxItem {
    const imported_entry = item.imported_entry_id
      ? this.entries.find((e) => e.id === item.imported_entry_id) ?? null
      : null;
    const is_imported = item.status === "imported" || item.imported_entry_id !== null;
    const attachment_is_image = item.mime_type
      ? item.mime_type.startsWith("image/")
      : Boolean(item.attachment) && !item.attachment!.toLowerCase().endsWith(".pdf");
    const signed_amount =
      item.amount === null
        ? null
        : item.transaction_type === "income"
          ? Math.abs(item.amount)
          : -Math.abs(item.amount);
    return {
      ...item,
      category: this.getCategory(item.category_id),
      cost_center: this.getCostCenter(item.cost_center_id),
      imported_entry,
      source_display: INBOX_SOURCE_LABELS[item.source] ?? item.source,
      ai_status_display: INBOX_AI_STATUS_LABELS[item.ai_status] ?? item.ai_status,
      is_pending: item.status === "pending",
      is_imported,
      is_manually_edited: item.manually_edited_at !== null,
      attachment_is_image,
      signed_amount,
    };
  }

  getInboxPendingCount(): number {
    return this.inboxItems.filter((i) => i.status === "pending").length;
  }

  findSimilarEntries(item: InboxItem): EnrichedEntry[] {
    if (item.amount === null) return [];
    const targetAbs = Math.abs(item.amount);
    return this.entries
      .filter((e) => Math.abs(Math.abs(e.original_value) - targetAbs) < 0.01)
      .slice(0, 5)
      .map((e) => this.enrichEntry(e));
  }

  // Cartao & Gasto helpers (exact port of src/cartao/models.py)
  enrichCartao(cartao: Cartao): EnrichedCartao {
    const limite_utilizado = round2(
      this.gastos
        .filter((g) => g.cartao_id === cartao.id)
        .reduce((sum, g) => sum + g.valor_total, 0)
    );
    const limite_disponivel = round2(cartao.limite_total - limite_utilizado);
    return {
      ...cartao,
      limite_utilizado,
      limite_disponivel,
    };
  }

  createCartao(data: Omit<Cartao, "id" | "created_at" | "updated_at">): Cartao {
    const nowIso = new Date().toISOString();
    const cartao: Cartao = {
      id: this.nextIds.cartao++,
      ...data,
      created_at: nowIso,
      updated_at: nowIso,
    };
    this.cartoes.push(cartao);
    return cartao;
  }

  updateCartao(id: number, patch: Partial<Omit<Cartao, "id" | "created_at">>): Cartao | null {
    const cartao = this.cartoes.find((c) => c.id === id);
    if (!cartao) return null;
    Object.assign(cartao, patch, { updated_at: new Date().toISOString() });
    return cartao;
  }

  deleteCartao(id: number): { deleted: boolean; error?: string } {
    const hasGastos = this.gastos.some((g) => g.cartao_id === id);
    if (hasGastos) {
      return {
        deleted: false,
        error: "Não é possível excluir um cartão que possui gastos vinculados.",
      };
    }
    const idx = this.cartoes.findIndex((c) => c.id === id);
    if (idx === -1) return { deleted: false, error: "Cartão não encontrado." };
    this.cartoes.splice(idx, 1);
    return { deleted: true };
  }

  competenciaInicial(gasto: Gasto, cartao: Cartao): { ano: number; mes: number } {
    const d = new Date(gasto.data_compra);
    let year = d.getFullYear();
    let month = d.getMonth() + 1;
    const day = d.getDate();
    if (day > cartao.dia_fechamento) {
      [year, month] = shiftMonth(year, month, 1);
    }
    return { ano: year, mes: month };
  }

  parcelasProjetadas(gasto: Gasto, cartao: Cartao): ParcelaProjetada[] {
    const base = this.competenciaInicial(gasto, cartao);
    const valorParcela = round2(gasto.valor_total / gasto.total_parcelas);
    const parcelas: ParcelaProjetada[] = [];
    for (let parcela = gasto.parcela_atual; parcela <= gasto.total_parcelas; parcela++) {
      const [y, m] = shiftMonth(base.ano, base.mes, parcela - 1);
      parcelas.push({
        parcela,
        competencia: `${String(m).padStart(2, "0")}/${y}`,
        valor: valorParcela,
      });
    }
    return parcelas;
  }

  enrichGasto(gasto: Gasto): EnrichedGasto {
    const cartao = this.cartoes.find((c) => c.id === gasto.cartao_id) ?? {
      id: 0,
      nome_apelido: "Cartão removido",
      dia_fechamento: 1,
      dia_vencimento: 10,
      limite_total: 0,
      created_at: "",
      updated_at: "",
    };
    const categoria = this.getCategory(gasto.categoria_id) ?? { id: 0, description: "Sem categoria" };
    const cost_center = this.getCostCenter(gasto.cost_center_id);
    const parcelas = this.parcelasProjetadas(gasto, cartao);
    return {
      ...gasto,
      cartao,
      categoria,
      cost_center,
      valor_parcela: round2(gasto.valor_total / gasto.total_parcelas),
      competencia_label: parcelas[0]?.competencia ?? "",
      parcelas_projetadas: parcelas,
    };
  }

  createGasto(data: Omit<Gasto, "id" | "created_at" | "updated_at">): Gasto {
    const nowIso = new Date().toISOString();
    const gasto: Gasto = {
      id: this.nextIds.gasto++,
      ...data,
      created_at: nowIso,
      updated_at: nowIso,
    };
    this.gastos.push(gasto);
    return gasto;
  }

  updateGasto(id: number, patch: Partial<Omit<Gasto, "id" | "created_at">>): Gasto | null {
    const gasto = this.gastos.find((g) => g.id === id);
    if (!gasto) return null;
    Object.assign(gasto, patch, { updated_at: new Date().toISOString() });
    return gasto;
  }

  deleteGasto(id: number): boolean {
    const idx = this.gastos.findIndex((g) => g.id === id);
    if (idx === -1) return false;
    this.gastos.splice(idx, 1);
    return true;
  }

  competenciasDisponiveis(): string[] {
    const set = new Set<string>();
    for (const gasto of this.gastos) {
      const enriched = this.enrichGasto(gasto);
      for (const p of enriched.parcelas_projetadas) {
        set.add(p.competencia);
      }
    }
    return Array.from(set).sort((a, b) => {
      const [ma, ya] = a.split("/").map(Number);
      const [mb, yb] = b.split("/").map(Number);
      return ya !== yb ? ya - yb : ma - mb;
    });
  }

  faturaResumo(cartao: Cartao, ano: number, mes: number): ResumoFatura {
    const label = `${String(mes).padStart(2, "0")}/${ano}`;
    const fechamentoAtual = toISODate(ano, mes, clampDay(ano, mes, cartao.dia_fechamento));
    const [anoAnt, mesAnt] = shiftMonth(ano, mes, -1);
    const fechamentoAntDate = new Date(anoAnt, mesAnt - 1, clampDay(anoAnt, mesAnt, cartao.dia_fechamento));
    fechamentoAntDate.setDate(fechamentoAntDate.getDate() + 1);
    const dataInicio = toISODate(
      fechamentoAntDate.getFullYear(),
      fechamentoAntDate.getMonth() + 1,
      fechamentoAntDate.getDate()
    );
    const dataVencimento = toISODate(ano, mes, clampDay(ano, mes, cartao.dia_vencimento));

    const itens: ItemFatura[] = [];
    for (const gasto of this.gastos.filter((g) => g.cartao_id === cartao.id)) {
      const enriched = this.enrichGasto(gasto);
      for (const p of enriched.parcelas_projetadas) {
        if (p.competencia === label) {
          itens.push({
            gasto: enriched,
            numero_parcela: p.parcela,
            competencia: label,
            valor: p.valor,
          });
        }
      }
    }
    itens.sort((a, b) => {
      if (a.gasto.data_compra !== b.gasto.data_compra) {
        return a.gasto.data_compra.localeCompare(b.gasto.data_compra);
      }
      if (a.numero_parcela !== b.numero_parcela) {
        return a.numero_parcela - b.numero_parcela;
      }
      return a.gasto.id - b.gasto.id;
    });

    const total = round2(itens.reduce((sum, item) => sum + item.valor, 0));
    return {
      cartao,
      competencia: { ano, mes, label },
      data_inicio: dataInicio,
      data_fechamento: fechamentoAtual,
      data_vencimento: dataVencimento,
      itens,
      total,
    };
  }

  // TaskLists & Tasks
  createTaskList(name: string): TaskList {
    const list: TaskList = {
      id: this.nextIds.taskList++,
      name,
      created_at: new Date().toISOString(),
    };
    this.taskLists.push(list);
    return list;
  }

  updateTaskList(id: number, name: string): TaskList | null {
    const list = this.taskLists.find((l) => l.id === id);
    if (!list) return null;
    list.name = name;
    return list;
  }

  deleteTaskList(id: number): boolean {
    const idx = this.taskLists.findIndex((l) => l.id === id);
    if (idx === -1) return false;
    this.taskLists.splice(idx, 1);
    this.tasks = this.tasks.filter((t) => t.task_list !== id);
    return true;
  }

  createTask(taskListId: number, title: string, description = ""): Task | null {
    const list = this.taskLists.find((l) => l.id === taskListId);
    if (!list) return null;
    const listTasks = this.tasks.filter((t) => t.task_list === taskListId);
    const maxOrder = listTasks.reduce((max, t) => Math.max(max, t.order), -1);
    const task: Task = {
      id: this.nextIds.task++,
      task_list: taskListId,
      title,
      description,
      is_completed: false,
      order: maxOrder + 1,
      created_at: new Date().toISOString(),
    };
    this.tasks.push(task);
    return task;
  }

  updateTask(
    id: number,
    patch: { title?: string; description?: string; is_completed?: boolean }
  ): Task | null {
    const task = this.tasks.find((t) => t.id === id);
    if (!task) return null;
    if (patch.title !== undefined) task.title = patch.title;
    if (patch.description !== undefined) task.description = patch.description;
    if (patch.is_completed !== undefined) task.is_completed = patch.is_completed;
    return task;
  }

  deleteTask(id: number): boolean {
    const idx = this.tasks.findIndex((t) => t.id === id);
    if (idx === -1) return false;
    this.tasks.splice(idx, 1);
    return true;
  }

  reorderTask(taskId: number, newListId: number, newOrder: number): boolean {
    const task = this.tasks.find((t) => t.id === taskId);
    const list = this.taskLists.find((l) => l.id === newListId);
    if (!task || !list) return false;

    const oldListId = task.task_list;
    task.task_list = newListId;

    const targetTasks = this.tasks
      .filter((t) => t.task_list === newListId && t.id !== taskId)
      .sort((a, b) => a.order - b.order);

    const clampedIndex = Math.max(0, Math.min(newOrder, targetTasks.length));
    targetTasks.splice(clampedIndex, 0, task);
    targetTasks.forEach((t, index) => {
      t.order = index;
    });

    if (oldListId !== newListId) {
      const oldTasks = this.tasks
        .filter((t) => t.task_list === oldListId)
        .sort((a, b) => a.order - b.order);
      oldTasks.forEach((t, index) => {
        t.order = index;
      });
    }
    return true;
  }

  // ==================== INVESTMENTS ====================

  getInvestmentType(id: number): InvestmentType | null {
    return this.investmentTypes.find((t) => t.id === id) ?? null;
  }

  createInvestmentType(data: { name: string; description: string }): InvestmentType {
    const nowIso = new Date().toISOString();
    const created: InvestmentType = {
      id: this.nextIds.investmentType++,
      name: data.name,
      description: data.description,
      created_at: nowIso,
      updated_at: nowIso,
    };
    this.investmentTypes.push(created);
    return created;
  }

  updateInvestmentType(id: number, patch: { name: string; description: string }): InvestmentType | null {
    const existing = this.investmentTypes.find((t) => t.id === id);
    if (!existing) return null;
    existing.name = patch.name;
    existing.description = patch.description;
    existing.updated_at = new Date().toISOString();
    return existing;
  }

  deleteInvestmentType(id: number): { deleted: boolean; error?: string } {
    const hasMovements = this.investmentMovements.some((m) => m.investment_type_id === id);
    if (hasMovements) {
      return {
        deleted: false,
        error: "Não é possível excluir um tipo de investimento que possui movimentações registradas.",
      };
    }
    const idx = this.investmentTypes.findIndex((t) => t.id === id);
    if (idx === -1) return { deleted: false, error: "Tipo de investimento não encontrado." };
    this.investmentTypes.splice(idx, 1);
    return { deleted: true };
  }

  summarizeInvestmentType(invType: InvestmentType): InvestmentTypeSummary {
    const movs = this.investmentMovements.filter((m) => m.investment_type_id === invType.id);
    let total_aportado = 0;
    let total_resgatado = 0;
    let total_rendimentos = 0;

    for (const m of movs) {
      if (m.kind === "aporte") total_aportado += m.amount;
      else if (m.kind === "resgate") total_resgatado += m.amount;
      else if (m.kind === "rendimento") total_rendimentos += m.amount;
    }

    total_aportado = round2(total_aportado);
    total_resgatado = round2(total_resgatado);
    total_rendimentos = round2(total_rendimentos);
    const capital_liquido = round2(total_aportado - total_resgatado);
    const saldo_atual = round2(capital_liquido + total_rendimentos);
    const rentabilidade_pct = total_aportado > 0 ? round2((total_rendimentos / total_aportado) * 100) : 0;

    return {
      ...invType,
      total_aportado,
      total_resgatado,
      capital_liquido,
      total_rendimentos,
      saldo_atual,
      rentabilidade_pct,
      movements_count: movs.length,
    };
  }

  getAllInvestmentSummaries(): InvestmentTypeSummary[] {
    return [...this.investmentTypes]
      .sort((a, b) => a.name.localeCompare(b.name, "pt-BR"))
      .map((t) => this.summarizeInvestmentType(t));
  }

  enrichInvestmentMovement(mov: InvestmentMovement): EnrichedInvestmentMovement {
    const investment_type = this.getInvestmentType(mov.investment_type_id) ?? {
      id: 0,
      name: "Investimento removido",
      description: "",
      created_at: "",
      updated_at: "",
    };
    return {
      ...mov,
      investment_type,
      kind_label: INVESTMENT_MOVEMENT_LABELS[mov.kind] ?? mov.kind,
    };
  }

  getAllInvestmentMovements(): EnrichedInvestmentMovement[] {
    return this.investmentMovements.map((m) => this.enrichInvestmentMovement(m));
  }

  createInvestmentMovement(
    data: Omit<InvestmentMovement, "id" | "created_at" | "updated_at">
  ): InvestmentMovement {
    const nowIso = new Date().toISOString();
    const created: InvestmentMovement = {
      id: this.nextIds.investmentMovement++,
      ...data,
      created_at: nowIso,
      updated_at: nowIso,
    };
    this.investmentMovements.push(created);
    return created;
  }

  updateInvestmentMovement(
    id: number,
    patch: Partial<Omit<InvestmentMovement, "id" | "created_at">>
  ): InvestmentMovement | null {
    const existing = this.investmentMovements.find((m) => m.id === id);
    if (!existing) return null;
    Object.assign(existing, patch, { updated_at: new Date().toISOString() });
    return existing;
  }

  deleteInvestmentMovement(id: number): boolean {
    const idx = this.investmentMovements.findIndex((m) => m.id === id);
    if (idx === -1) return false;
    this.investmentMovements.splice(idx, 1);
    return true;
  }
}

export const store = new InMemoryStore();
