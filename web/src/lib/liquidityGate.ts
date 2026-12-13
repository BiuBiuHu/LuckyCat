/** 面向用户的大环境风险（流动性门控）文案；内部字段名仍为 liquidity_gate。 */

export const GATE_SECTION_LABEL = "大环境风险";

const GATE_TONE: Record<string, { short: string; help: string }> = {
  绿: {
    short: "绿（正常）",
    help: "环境正常，可按信号操作。",
  },
  黄: {
    short: "黄（谨慎）",
    help: "偏谨慎，以持有观察为主，少加仓。",
  },
  红: {
    short: "红（风险高）",
    help: "风险高，不建议加仓，但需要卖出的仍然提示。",
  },
  数据不足: {
    short: "数据不足",
    help: "暂无可靠大环境数据，按偏谨慎处理；卖出提醒仍会给出。",
  },
};

function normalizeGate(gate?: string | null): string {
  const g = String(gate || "").trim();
  if (!g || g === "—" || g === "-") return "";
  return g;
}

/** 徽章短文案，例如「黄（谨慎）」；配合区块标题「大环境风险」使用。 */
export function gateToneLabel(gate?: string | null): string {
  const g = normalizeGate(gate);
  if (!g) return "—";
  return GATE_TONE[g]?.short || g;
}

/** 完整用户标签，例如「大环境风险 · 黄（谨慎）」。 */
export function gateDisplayLabel(gate?: string | null): string {
  const g = normalizeGate(gate);
  if (!g) return `${GATE_SECTION_LABEL} · —`;
  const short = GATE_TONE[g]?.short || g;
  return `${GATE_SECTION_LABEL} · ${short}`;
}

export function gateHelpText(gate?: string | null): string {
  const g = normalizeGate(gate);
  if (!g) {
    return "暂无大环境灯色。绿=环境正常，可按信号操作；黄=偏谨慎，以持有观察为主，少加仓；红=风险高，不建议加仓，但需要卖出的仍然提示。";
  }
  return (
    GATE_TONE[g]?.help ||
    `当前灯色：${g}。绿=环境正常；黄=偏谨慎少加仓；红=不建议加仓，卖出仍提示。`
  );
}

export function gateLegendText(): string {
  return "绿=环境正常，可按信号操作；黄=偏谨慎，以持有观察为主，少加仓；红=风险高，不建议加仓，但需要卖出的仍然提示。";
}
