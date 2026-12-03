import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { HoldingRow } from "./types";

type Props = {
  open: boolean;
  /** 传入则是修改这只持仓；不传是新增 */
  row: HoldingRow | null;
  onClose: () => void;
  onSaved: (message: string) => void;
};

/** 新增 / 修改 / 删除一只持仓。只是纸面记录，不会下单。 */
export function PositionDialog({ open, row, onClose, onSaved }: Props) {
  const editing = !!row?.code;
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [shares, setShares] = useState("");
  const [cost, setCost] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setCode(row?.code || "");
    setName(row?.name || "");
    setShares(row?.shares != null ? String(row.shares) : "");
    setCost(row?.cost != null ? String(row.cost) : "");
    setError("");
  }, [open, row]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const sharesN = Number(shares);
    const costN = Number(cost);
    if (!Number.isFinite(sharesN) || sharesN <= 0) {
      setError("股数须为大于 0 的数字");
      return;
    }
    if (!Number.isFinite(costN) || costN <= 0) {
      setError("成本价须为大于 0 的数字");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api("/api/portfolio/positions", {
        method: "PUT",
        body: JSON.stringify({
          code: code.trim(),
          name: name.trim() || null,
          shares: sharesN,
          cost: costN,
        }),
      });
      onSaved(editing ? "持仓已更新" : "持仓已添加");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (busy || !row?.code) return;
    if (!window.confirm(`从持仓里删除 ${row.name || row.code}？已有的信号和对话不受影响。`)) return;
    setBusy(true);
    setError("");
    try {
      await api(`/api/portfolio/positions/${encodeURIComponent(row.code)}`, { method: "DELETE" });
      onSaved("持仓已删除");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <form onSubmit={(e) => void save(e)}>
          <DialogHeader>
            <DialogTitle>{editing ? "修改持仓" : "添加持仓"}</DialogTitle>
            <DialogDescription>
              这里只是记录你手里的持仓，用来算盈亏和出信号，不会下单。
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 py-3">
            <div className="grid gap-1.5">
              <Label htmlFor="pos-code">代码</Label>
              <Input
                id="pos-code"
                placeholder="如 600519 或 513310.SH"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                disabled={busy || editing}
                required
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="pos-name">名称（可选，留空自动取）</Label>
              <Input
                id="pos-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                disabled={busy}
                maxLength={40}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="grid gap-1.5">
                <Label htmlFor="pos-shares">股数 / 份额</Label>
                <Input
                  id="pos-shares"
                  inputMode="decimal"
                  value={shares}
                  onChange={(e) => setShares(e.target.value)}
                  disabled={busy}
                  required
                />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="pos-cost">成本价（元）</Label>
                <Input
                  id="pos-cost"
                  inputMode="decimal"
                  value={cost}
                  onChange={(e) => setCost(e.target.value)}
                  disabled={busy}
                  required
                />
              </div>
            </div>
            {error ? <div className="login-error">{error}</div> : null}
          </div>
          <DialogFooter>
            {editing ? (
              <Button
                type="button"
                variant="destructive"
                disabled={busy}
                onClick={() => void remove()}
                className="sm:mr-auto"
              >
                删除
              </Button>
            ) : null}
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              取消
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? "保存中…" : "保存"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
