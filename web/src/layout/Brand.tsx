import { Link } from "../router.tsx";

export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="brand-mark">
      <rect width="32" height="32" rx="8" fill="#0b1b33" />
      <path d="M6 22 L14 14 L18 18 L26 9" fill="none" stroke="#5ab0ff" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="26" cy="9" r="3" fill="#ffffff" />
      <circle cx="6" cy="22" r="2.2" fill="#5ab0ff" />
    </svg>
  );
}

export function Brand() {
  return (
    <Link to="/" className="brand" aria-label="AeroLink home">
      <BrandMark />
      <span className="brand-name">AeroLink</span>
    </Link>
  );
}
