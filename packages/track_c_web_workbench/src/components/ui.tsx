import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "secondary" | "tonal" | "danger" | "ghost";

const VARIANT: Record<Variant, string> = {
  primary:
    "bg-[#0B57D0] text-white border border-transparent hover:bg-[#0842A0] disabled:bg-[#0B57D0]/40 disabled:text-white/80",
  secondary:
    "bg-white text-[#1F1F1F] border border-[#C4C7C5] hover:bg-[#F0F4F9] disabled:bg-[#F8FAFD] disabled:text-[#747775]",
  tonal:
    "bg-[#D3E3FD] text-[#041E49] border border-transparent hover:bg-[#C2D7FA] disabled:opacity-50",
  danger:
    "bg-[#B3261E] text-white border border-transparent hover:bg-[#8C1D18] disabled:bg-[#B3261E]/40",
  ghost:
    "bg-transparent text-[#0B57D0] border border-transparent hover:bg-[#F0F4F9] disabled:text-[#747775]",
};

export function Button({
  variant = "secondary",
  className = "",
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-1 rounded-md px-2.5 py-1 text-[12.5px] font-medium leading-4 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0B57D0]/30 disabled:cursor-not-allowed ${VARIANT[variant]} ${className}`}
      {...rest}
    />
  );
}

export function Card({
  title,
  actions,
  children,
  className = "",
}: {
  title: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`min-w-0 rounded-lg border border-[#E1E3E1] bg-white ${className}`}>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E1E3E1] px-3.5 py-2">
        <h2 className="text-[13.5px] font-semibold text-[#1F1F1F]">{title}</h2>
        {actions ? <div className="flex flex-wrap items-center gap-1.5">{actions}</div> : null}
      </header>
      <div className="p-3.5">{children}</div>
    </section>
  );
}

type Tone = "error" | "info" | "success" | "warn";

const TONE: Record<Tone, string> = {
  error: "border-[#F2B8B5] bg-[#FCE8E6] text-[#B3261E]",
  info: "border-[#D3E3FD] bg-[#F0F4F9] text-[#041E49]",
  success: "border-[#CEEAD6] bg-[#E6F4EA] text-[#137333]",
  warn: "border-[#F9AB00] bg-[#FEF7E0] text-[#B06000]",
};

export function Notice({ tone = "info", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`rounded-md border px-3 py-2 text-[12.5px] ${TONE[tone]}`}>
      {children}
    </div>
  );
}

type BadgeTone = Tone | "neutral" | "superseded";

const BADGE: Record<BadgeTone, string> = {
  ...TONE,
  neutral: "border-[#E1E3E1] bg-[#F1F3F4] text-[#444746]",
  superseded: "border-[#E1E3E1] bg-[#F1F3F4] text-[#5F6368] line-through",
};

export function Badge({
  tone = "neutral",
  className = "",
  children,
}: {
  tone?: BadgeTone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] font-medium leading-tight ${BADGE[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

export const inputCls =
  "w-full rounded-md border border-[#C4C7C5] bg-white px-2.5 py-1.5 text-[12.5px] text-[#1F1F1F] placeholder:text-[#747775] focus:border-[#0B57D0] focus:outline-none focus:ring-2 focus:ring-[#0B57D0]/20";
