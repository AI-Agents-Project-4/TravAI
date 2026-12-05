import type { ComponentProps } from "react";

/**
 * A compact select (the plan editor's day pickers). The browser's own arrow
 * sits flush against the right edge at this size, so it's hidden and drawn
 * here instead, with the same spacing in every browser.
 */
export function SmallSelect({ className = "", ...props }: ComponentProps<"select">) {
  return (
    <span className="relative inline-flex">
      <select
        {...props}
        className={`appearance-none rounded-md border border-zinc-300 bg-white py-1 pr-7 pl-2 text-xs focus-visible:outline-2 focus-visible:outline-sky-600 dark:border-zinc-700 dark:bg-zinc-900 ${className}`}
      />
      <svg
        aria-hidden
        viewBox="0 0 12 12"
        className="pointer-events-none absolute top-1/2 right-2 size-3 -translate-y-1/2 text-zinc-500 dark:text-zinc-400"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M3 4.5 6 7.5 9 4.5" />
      </svg>
    </span>
  );
}
