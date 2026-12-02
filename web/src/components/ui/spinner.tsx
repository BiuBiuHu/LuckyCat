import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

type SpinnerProps = {
  className?: string;
  size?: number;
  label?: string;
};

export function Spinner({ className, size = 18, label }: SpinnerProps) {
  return (
    <span
      className={cn("inline-flex items-center gap-2 text-muted-foreground", className)}
      role="status"
      aria-live="polite"
      aria-label={label || "加载中"}
    >
      <Loader2 className="animate-spin shrink-0" size={size} strokeWidth={2.25} />
      {label ? <span className="text-sm font-medium">{label}</span> : null}
    </span>
  );
}
