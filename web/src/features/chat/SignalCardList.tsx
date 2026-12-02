import type { SignalCard } from "./types";

type Props = {
  cards: Record<string, SignalCard>;
  order: string[];
};

export function SignalCardList({ cards, order }: Props) {
  const codes = order.length ? order.filter((code) => cards[code]) : Object.keys(cards);
  if (!codes.length) return null;
  return (
    <div className="signal-cards">
      {codes.map((code) => {
        const card = cards[code];
        const action = card.action || "—";
        return (
          <article key={code} className={`signal-card act-${action}`}>
            <header>
              <strong>{card.name || code}</strong>
              <span className="code">{code}</span>
              <em>{card.depth === "lite" ? "精简" : "完整"}</em>
            </header>
            <div className="signal-action">
              {action} · {card.confidence || "—"}
            </div>
            {card.one_liner ? <p>{card.one_liner}</p> : null}
          </article>
        );
      })}
    </div>
  );
}
