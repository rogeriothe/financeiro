export function formatCurrency(value: number | null | undefined, withCommas = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "0,00";
  }
  const fixed = value.toFixed(2);
  if (!withCommas) {
    return fixed.replace(".", ",");
  }
  const [intPart, decPart] = fixed.split(".");
  const sign = intPart.startsWith("-") ? "-" : "";
  const digits = sign ? intPart.slice(1) : intPart;
  const formattedInt = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${sign}${formattedInt},${decPart}`;
}

export function formatDateBR(isoDate: string | null | undefined): string {
  if (!isoDate) return "";
  const datePart = isoDate.slice(0, 10);
  const parts = datePart.split("-");
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

export function formatDateTimeBR(isoDateTime: string | null | undefined): string {
  if (!isoDateTime) return "";
  const d = new Date(isoDateTime);
  if (Number.isNaN(d.getTime())) return isoDateTime;
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const min = String(d.getMinutes()).padStart(2, "0");
  return `${dd}/${mm}/${yyyy} ${hh}:${min}`;
}

export function formatDateTimeLocalInput(isoDateTime: string | null | undefined): string {
  if (!isoDateTime) return "";
  const d = new Date(isoDateTime);
  if (Number.isNaN(d.getTime())) return "";
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const min = String(d.getMinutes()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T${hh}:${min}`;
}

export function todayISO(): string {
  const now = new Date();
  const yyyy = now.getFullYear();
  const mm = String(now.getMonth() + 1).padStart(2, "0");
  const dd = String(now.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

export function shiftMonth(year: number, month: number, offset: number): [number, number] {
  const zeroIndex = year * 12 + (month - 1) + offset;
  return [Math.floor(zeroIndex / 12), ((zeroIndex % 12) + 12) % 12 + 1];
}

export function lastDayOfMonth(year: number, month: number): number {
  return new Date(year, month, 0).getDate();
}

export function clampDay(year: number, month: number, day: number): number {
  return Math.min(day, lastDayOfMonth(year, month));
}

export function toISODate(year: number, month: number, day: number): string {
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

export function buildQueryString(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value !== null && value !== undefined) {
      search.set(key, String(value));
    }
  }
  return search.toString();
}

export function round2(value: number): number {
  return Math.round((value + Number.EPSILON) * 100) / 100;
}

export interface PaginationResult<T> {
  items: T[];
  number: number;
  numPages: number;
  hasPrevious: boolean;
  hasNext: boolean;
  previousPageNumber: number;
  nextPageNumber: number;
  pageNumbers: number[];
}

export function paginate<T>(allItems: T[], rawPage: number, perPage = 10): PaginationResult<T> {
  const totalPages = Math.max(1, Math.ceil(allItems.length / perPage));
  const currentPage = Math.min(Math.max(1, Number.isFinite(rawPage) ? rawPage : 1), totalPages);
  const startIndex = (currentPage - 1) * perPage;
  const items = allItems.slice(startIndex, startIndex + perPage);
  const startPage = Math.max(1, currentPage - 3);
  const endPage = Math.min(totalPages, currentPage + 3);
  const pageNumbers: number[] = [];
  for (let p = startPage; p <= endPage; p++) {
    pageNumbers.push(p);
  }
  return {
    items,
    number: currentPage,
    numPages: totalPages,
    hasPrevious: currentPage > 1,
    hasNext: currentPage < totalPages,
    previousPageNumber: Math.max(1, currentPage - 1),
    nextPageNumber: Math.min(totalPages, currentPage + 1),
    pageNumbers,
  };
}
