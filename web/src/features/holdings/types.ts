export type Evidence = {
  type?: string;
  text?: string;
  source?: string;
};

export type Signal = {
  action?: string;
  confidence?: string;
  liquidity_gate?: string;
  one_liner?: string;
  price_band?: { low?: number | null; high?: number | null };
  take_profit?: number | null;
  stop_loss?: number | null;
  sizing?: string;
  evidence?: Evidence[];
  invalid_if?: string[];
  exit_rules?: string[];
  add_rules?: string[];
  entry_rules?: string[];
  disclaimer?: string;
};

export type HoldingRow = {
  code?: string;
  name?: string;
  cost?: number | null;
  last?: number | null;
  chg?: number | null;
  chg_pct?: number | null;
  quote_time?: string | null;
  quote_error?: string | null;
  shares?: number | null;
  weight_pct?: number | null;
  max_weight_pct?: number | null;
  pnl_vs_cost?: number | null;
  pnl_pct_vs_cost?: number | null;
  day_pnl?: number | null;
  day_pnl_pct?: number | null;
  is_etf?: boolean;
  followed?: boolean;
  in_portfolio?: boolean;
  kind?: string;
  note?: string | null;
  signal?: Signal;
};

export type QuotesMeta = {
  fetched_at?: string | null;
  provider?: string | null;
  errors?: Record<string, string>;
};

export type DashboardData = {
  as_of?: string;
  signals_as_of?: string;
  fetched_at?: string;
  quote_provider?: string | null;
  quotes_meta?: QuotesMeta;
  liquidity_gate?: string;
  disclaimer?: string;
  cash_cny?: number | null;
  cash_filled?: boolean;
  cash_updated_at?: string | null;
  board_counts?: { sell?: number; add?: number; hold?: number };
  totals?: {
    market_value?: number | null;
    cash_cny?: number | null;
    cash_effective?: number | null;
    total_assets?: number | null;
    weight_basis?: string | null;
    cost_value?: number | null;
    pnl_vs_cost?: number | null;
    pnl_vs_cost_pct?: number | null;
    day_pnl?: number | null;
    day_pnl_pct?: number | null;
  };
  rows?: HoldingRow[];
  followed_rows?: HoldingRow[];
};
