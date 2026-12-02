/** Highway shields, drawn as our own SVG (no real shield artwork): Interstate (blue, red band), US (white), state road (gray label). */
import { useId } from "react";
import { parseShield } from "./guidance.ts";

const SHIELD = "M52.5 3 C41 8.5 22 9 6 6 C3.5 31 9 58 52.5 78 C96 58 101.5 31 99 6 C83 9 64 8.5 52.5 3 Z";
const INNER = "M52.5 9 C41 14 25 14.5 11 12 C9.5 34 14 55 52.5 72 C91 55 95.5 34 94 12 C80 14.5 64 14 52.5 9 Z";

export function Shield({ highway, className }: { highway: string; className?: string }) {
  const id = useId();
  const s = parseShield(highway);
  if (s.kind === "other" || s.kind === "sr") {
    const label = s.kind === "sr" ? `SR ${s.num}` : s.kind === "other" ? s.label : highway;
    return (
      <svg className={className} viewBox="0 0 105 81" role="img" aria-label={highway} data-shield={s.kind}>
        <rect x="3" y="14" width="99" height="53" rx="14" fill="#d3d3d3" stroke="#ffffff" strokeWidth="5" />
        <text x="52.5" y="49" textAnchor="middle" fontSize={label.length > 6 ? 20 : 27} fontWeight="700" fill="#1c1c1e" fontFamily="system-ui, sans-serif">
          {label}
        </text>
      </svg>
    );
  }
  const interstate = s.kind === "interstate";
  const size = s.num.length > 2 ? 29 : 37;
  return (
    <svg className={className} viewBox="0 0 105 81" role="img" aria-label={highway} data-shield={s.kind}>
      <path d={SHIELD} fill={interstate ? "#ffffff" : "#ffffff"} stroke={interstate ? "none" : "#000000"} strokeWidth={interstate ? 0 : 5} />
      {interstate ? (
        <>
          <clipPath id={`${id}c`}>
            <path d={INNER} />
          </clipPath>
          <path d={INNER} fill="#137cfe" />
          <rect x="0" y="0" width="105" height="29" fill="#ff4e5b" clipPath={`url(#${id}c)`} />
        </>
      ) : null}
      <text x="52.5" y={interstate ? 56 : 52} textAnchor="middle" fontSize={size} fontWeight="700" fill={interstate ? "#ffffff" : "#000000"} fontFamily="system-ui, sans-serif">
        {s.num}
      </text>
    </svg>
  );
}
