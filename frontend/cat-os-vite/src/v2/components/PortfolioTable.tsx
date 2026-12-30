import type { ReactNode } from "react";
import type { DemoOrderRow } from "@/adapters/strategy-instances-adapter";

export const actionStyle = "rounded-md border border-border px-3 py-1.5 text-t2 hover:bg-secondary disabled:opacity-50";

export function PortfolioTable({ columns, rows, empty }: {
  columns: string[];
  rows: ReactNode[][];
  empty: string;
}) {
  if (!rows.length) return <p className="text-t2 text-muted-foreground">{empty}</p>;
  return (
    <div className="v2-scroll max-h-64 overflow-auto rounded-lg border border-border">
      <table className="w-full whitespace-nowrap text-right text-t2 tabular-nums">
        <thead className="sticky top-0 bg-secondary text-muted-foreground">
          <tr>{columns.map(c => <th className="px-3 py-2 font-medium first:text-left" key={c}>{c}</th>)}</tr>
        </thead>
        <tbody>{rows.map((row, index) => (
          <tr key={index} className="border-t border-border">
            {row.map((cell, i) => <td key={i} className="px-3 py-2 first:text-left">{cell ?? "—"}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export function RecentOrders({ orders }: { orders: DemoOrderRow[] }) {
  return (
    <PortfolioTable
      columns={["時間 UTC", "商品", "方向", "狀態", "委託量", "成交量", "均價", "費用 USDT", "客戶單號"]}
      rows={orders.map(o => [o.ts_utc, o.inst_id, o.side, o.state, o.requested_qty, o.filled_qty, o.avg_px, o.fee_usdt, o.cl_ord_id])}
      empty="帳本尚無委託紀錄"
    />
  );
}
