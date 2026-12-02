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
  compact?: boolean;
};

/** 列表/面板通用：loading / 失败重试 / 空态。 */
export function LoadingState({
  loading,
  error,
  loadingLabel = "加载中…",
  emptyLabel,
  onRetry,
  className,
  compact,
}: Props) {
  if (loading) {
    return (
      <div className={cn("loading-state", compact && "loading-state-compact", className)}>
        <Spinner size={compact ? 16 : 20} label={loadingLabel} />
      </div>
    );
  }
  if (error) {
    return (
      <div className={cn("loading-state loading-state-error", compact && "loading-state-compact", className)}>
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
    return (
      <div className={cn("loading-state loading-state-empty", compact && "loading-state-compact", className)}>
        {emptyLabel}
      </div>
    );
  }
  return null;
}
