"use client";

// Dependency-free SVG chart for grouped report results (bar, line, pie).

import { pick, useI18n } from "@/lib/i18n";
import { indianNumber, type ReportResult } from "@/lib/reports";

const COLORS = ["#1f4e79", "#c0504d", "#4f9a5a", "#d89b2b", "#7f5ba6", "#2a9d9f"];

export function ReportChart({ chart }: { chart: NonNullable<ReportResult["chart"]> }) {
  const { lang } = useI18n();
  const labels = chart.labels.slice(0, 40);
  const series = chart.series.map((s) => ({ ...s, nums: s.data.slice(0, 40).map((v) => (v === null ? 0 : Number(v))) }));
  if (!labels.length || !series.length) return null;

  if (chart.type === "pie") {
    const nums = series[0].nums.map((n) => Math.max(0, n));
    const total = nums.reduce((a, b) => a + b, 0) || 1;
    const start = (i: number) => -Math.PI / 2 + (nums.slice(0, i).reduce((a, b) => a + b, 0) / total) * Math.PI * 2;
    const slices = nums.map((n, i) => {
      const a0 = start(i);
      const a1 = start(i + 1);
      const large = a1 - a0 > Math.PI ? 1 : 0;
      const p = (a: number) => `${100 + 90 * Math.cos(a)} ${100 + 90 * Math.sin(a)}`;
      const d = n >= total ? "M 100 10 A 90 90 0 1 1 99.99 10 Z" : `M 100 100 L ${p(a0)} A 90 90 0 ${large} 1 ${p(a1)} Z`;
      return <path key={i} d={d} fill={COLORS[i % COLORS.length]} stroke="white" strokeWidth={1} />;
    });
    return (
      <div className="flex flex-wrap items-center gap-6" data-testid="report-chart">
        <svg viewBox="0 0 200 200" className="h-56 w-56" role="img" aria-label={pick(series[0], "label", lang)}>
          {slices}
        </svg>
        <ul className="text-sm">
          {labels.map((l, i) => (
            <li key={i} className="flex items-center gap-2">
              <span className="inline-block h-3 w-3 rounded-sm" style={{ background: COLORS[i % COLORS.length] }} />
              {l} — <span className="tabular">{indianNumber(series[0].data[i], 0) || "0"}</span>
            </li>
          ))}
        </ul>
      </div>
    );
  }

  const W = 640;
  const H = 260;
  const pad = { l: 64, r: 12, t: 12, b: 64 };
  const max = Math.max(1, ...series.flatMap((s) => s.nums));
  const min = Math.min(0, ...series.flatMap((s) => s.nums));
  const y = (v: number) => pad.t + (H - pad.t - pad.b) * (1 - (v - min) / (max - min || 1));
  const band = (W - pad.l - pad.r) / labels.length;
  const barW = Math.max(2, (band * 0.8) / series.length);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => min + (max - min) * f);
  return (
    <div data-testid="report-chart">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={series.map((s) => pick(s, "label", lang)).join(", ")}>
        {ticks.map((v, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} stroke="currentColor" opacity={0.1} />
            <text x={pad.l - 6} y={y(v) + 4} textAnchor="end" fontSize={10} fill="currentColor" opacity={0.7}>
              {indianNumber(Math.round(v), 0)}
            </text>
          </g>
        ))}
        {series.map((s, si) =>
          chart.type === "line" ? (
            <polyline
              key={s.key}
              fill="none"
              stroke={COLORS[si % COLORS.length]}
              strokeWidth={2}
              points={s.nums.map((n, i) => `${pad.l + band * i + band / 2},${y(n)}`).join(" ")}
            />
          ) : (
            s.nums.map((n, i) => (
              <rect
                key={`${s.key}-${i}`}
                x={pad.l + band * i + band * 0.1 + barW * si}
                y={Math.min(y(n), y(0))}
                width={barW}
                height={Math.abs(y(0) - y(n))}
                fill={COLORS[si % COLORS.length]}
              >
                <title>{`${labels[i]}: ${s.data[i] ?? ""}`}</title>
              </rect>
            ))
          ),
        )}
        {labels.map((l, i) => (
          <text
            key={i}
            x={pad.l + band * i + band / 2}
            y={H - pad.b + 14}
            fontSize={10}
            textAnchor="end"
            fill="currentColor"
            transform={`rotate(-30 ${pad.l + band * i + band / 2} ${H - pad.b + 14})`}
          >
            {l.length > 18 ? l.slice(0, 17) + "…" : l}
          </text>
        ))}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs">
        {series.map((s, si) => (
          <span key={s.key} className="flex items-center gap-1">
            <span className="inline-block h-3 w-3 rounded-sm" style={{ background: COLORS[si % COLORS.length] }} />
            {pick(s, "label", lang)}
          </span>
        ))}
      </div>
    </div>
  );
}
