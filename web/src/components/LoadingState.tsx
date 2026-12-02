import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/utils";

type Props = {
  loading?: boolean;
  error?: string;
  loadingLabel?: string;
  emptyLabel?: string;
  onRetry?: () => void;
  className?: string;
  /** 侧栏/窄面板：仍居中，高度较小 */
  compact?: boolean;
  /** overlay：盖住主内容区（首屏）；panel：主区居中占位 */
  variant?: "panel" | "overlay";
};

/** 列表/面板通用：loading / 失败重试 / 空态（默认主区居中）。 */
export function LoadingState({
  loading,
  error,
  loadingLabel = "加载中…",
  emptyLabel,
  onRetry,
  className,
  compact,
  variant = "panel",
}: Props) {
  const shell = cn(
    "loading-state",
    compact && "loading-state-compact",
    variant === "overlay" && "loading-state-overlay",
    className
  );

  if (loading) {
    return (
      <div className={shell} role="status" aria-live="polite">
        <Spinner
          size={compact ? 18 : 28}
          label={loadingLabel}
          className="loading-state-spinner"
        />
      </div>
    );
  }
  if (error) {
    return (
      <div className={cn(shell, "loading-state-error")}>
        <p>{error}</p>
        {onRetry ? (
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            重试
          </Button>
        ) : null}
      </div>
    );
  }
  if (emptyLabel) {
    return <div className={cn(shell, "loading-state-empty")}>{emptyLabel}</div>;
  }
  return null;
}
