import type { SVGProps } from "react";

/**
 * Signature 2:1 Google Red (#D93025) solid right-pointing locating arrow.
 * Used in the PDF page left margin and active clause navigation tree.
 */
export function RedLocatingArrow({
  width = 22,
  height = 11,
  muted = false,
  className = "",
  ...rest
}: SVGProps<SVGSVGElement> & { muted?: boolean }) {
  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 24 12"
      fill="none"
      aria-hidden="true"
      className={`shrink-0 select-none ${muted ? "opacity-35" : "opacity-100"} ${className}`}
      {...rest}
    >
      <path d="M0 3.2H14.5V0L24 6L14.5 12V8.8H0V3.2Z" fill="#D93025" />
    </svg>
  );
}

export function BuildingIcon({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className={`shrink-0 ${className}`}>
      <path d="M4 3a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v4h3a1 1 0 0 1 1 1v9h1a.75.75 0 0 1 0 1.5H3a.75.75 0 0 1 0-1.5h1V3Zm2 1.5v1.5h1.5V4.5H6Zm0 3v1.5h1.5V7.5H6Zm0 3v1.5h1.5V10.5H6Zm3-6v1.5h1.5V4.5H9Zm0 3v1.5h1.5V7.5H9Zm0 3v1.5h1.5V10.5H9Zm3 1.5v5h2.5v-5H12Z" />
    </svg>
  );
}


export function SearchIcon({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className={`shrink-0 ${className}`}>
      <path
        fillRule="evenodd"
        d="M9 3.5a5.5 5.5 0 1 0 3.47 9.77l3.63 3.63a.75.75 0 1 0 1.06-1.06l-3.63-3.63A5.5 5.5 0 0 0 9 3.5ZM5 9a4 4 0 1 1 8 0 4 4 0 0 1-8 0Z"
        clipRule="evenodd"
      />
    </svg>
  );
}

export function ChevronIcon({
  direction = "down",
  className = "h-3.5 w-3.5",
}: {
  direction?: "up" | "down" | "left" | "right";
  className?: string;
}) {
  const rot =
    direction === "up"
      ? "rotate-180"
      : direction === "left"
        ? "rotate-90"
        : direction === "right"
          ? "-rotate-90"
          : "";
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className={`shrink-0 transition-transform ${rot} ${className}`}>
      <path
        fillRule="evenodd"
        d="M5.22 7.72a.75.75 0 0 1 1.06 0L10 11.44l3.72-3.72a.75.75 0 1 1 1.06 1.06l-4.25 4.25a.75.75 0 0 1-1.06 0L5.22 8.78a.75.75 0 0 1 0-1.06Z"
        clipRule="evenodd"
      />
    </svg>
  );
}

export function SidebarIcon({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className={`shrink-0 ${className}`}>
      <path
        fillRule="evenodd"
        d="M3.5 4A1.5 1.5 0 0 0 2 5.5v9A1.5 1.5 0 0 0 3.5 16h13a1.5 1.5 0 0 0 1.5-1.5v-9A1.5 1.5 0 0 0 16.5 4h-13ZM7 5.5H3.5v9H7v-9Zm1.5 9h8v-9h-8v9Z"
        clipRule="evenodd"
      />
    </svg>
  );
}

export function AlertTriangleIcon({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true" className={`shrink-0 ${className}`}>
      <path
        fillRule="evenodd"
        d="M8.49 2.9a1.75 1.75 0 0 1 3.02 0l6.25 10.83A1.75 1.75 0 0 1 16.25 16H3.75a1.75 1.75 0 0 1-1.51-2.27L8.49 2.9ZM10 6.5a.75.75 0 0 1 .75.75v3.25a.75.75 0 0 1-1.5 0V7.25A.75.75 0 0 1 10 6.5Zm0 7.25a.88.88 0 1 0 0-1.76.88.88 0 0 0 0 1.76Z"
        clipRule="evenodd"
      />
    </svg>
  );
}
