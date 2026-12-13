import { useState } from "react";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  gateDisplayLabel,
  gateHelpText,
  gateLegendText,
  gateToneLabel,
} from "@/lib/liquidityGate";
import { cn } from "@/lib/utils";

type Props = {
  gate?: string | null;
  /** compact：只显示「黄（谨慎）」；full：显示「大环境风险 · 黄（谨慎）」 */
  mode?: "compact" | "full";
  className?: string;
};

/**
 * 大环境风险灯色徽章：悬浮 / 点击均可看说明。
 * 内部字段仍是 liquidity_gate 的绿/黄/红。
 */
export function LiquidityGatePill({ gate, mode = "full", className }: Props) {
  const [open, setOpen] = useState(false);
  const label = mode === "compact" ? gateToneLabel(gate) : gateDisplayLabel(gate);
  const help = `${gateHelpText(gate)}\n\n${gateLegendText()}`;

  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip open={open} onOpenChange={setOpen}>
        <TooltipTrigger asChild>
          <button
            type="button"
            className={cn(
              "pill whitespace-nowrap cursor-help border-0 align-middle",
              `gate-${gate || ""}`,
              className
            )}
            aria-label={`${label}。${gateHelpText(gate)}`}
            onClick={(e) => {
              e.preventDefault();
              setOpen((v) => !v);
            }}
          >
            {label}
          </button>
        </TooltipTrigger>
        <TooltipContent side="bottom" align="start" className="whitespace-pre-line">
          {help}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
