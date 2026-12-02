const fmt = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const fmt3 = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});

export function money(n: unknown, digits: 2 | 3 = 2): string {
  if (n == null || Number.isNaN(Number(n))) return "—";
  return (digits === 3 ? fmt3 : fmt).format(Number(n));
}

/** 涨跌额：带正负号；无数据为 — */
export function signedMoney(n: unknown, digits: 2 | 3 = 2): string {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const v = Number(n);
  const body = (digits === 3 ? fmt3 : fmt).format(Math.abs(v));
  if (v > 0) return `+${body}`;
  if (v < 0) return `-${body}`;
  return body;
}

export function pct(n: unknown): string {
  if (n == null || Number.isNaN(Number(n))) return "—";
  const v = Number(n);
  return `${v > 0 ? "+" : ""}${fmt.format(v)}%`;
}

export function tone(n: unknown): "" | "up" | "down" {
  if (n == null || Number.isNaN(Number(n)) || Number(n) === 0) return "";
  return Number(n) > 0 ? "up" : "down";
}

export function actionClass(a: string | undefined): string {
  if (a === "卖出" || a === "减仓") return "sell";
  if (a === "加仓" || a === "买入") return "add";
  if (a === "观望") return "watch";
  return "hold";
}

export function dailyActionClass(action: string | undefined): string {
  const a = String(action || "");
  if (/卖|减仓/.test(a)) return "warn";
  if (/加仓|买入/.test(a)) return "ok";
  return "";
}

export function priceBandText(band?: { low?: number | null; high?: number | null } | null): string {
  if (!band || (band.low == null && band.high == null)) return "—";
  return `${band.low ?? "—"}–${band.high ?? "—"}`;
}
