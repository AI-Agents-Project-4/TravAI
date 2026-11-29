import { safeHttpUrl } from "@/lib/format";
import type { Warning, WarningKind } from "@/lib/types";

const LABELS: Record<WarningKind, string> = {
  safety: "Safety",
  stale_data: "Possibly out of date",
  estimate: "Estimate",
  over_budget: "Over budget",
};

const STYLES: Record<WarningKind, string> = {
  safety: "border-red-300 bg-red-50 text-red-900 dark:border-red-800 dark:bg-red-950/50 dark:text-red-100",
  over_budget: "border-red-300 bg-red-50 text-red-900 dark:border-red-800 dark:bg-red-950/50 dark:text-red-100",
  stale_data: "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100",
  estimate: "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100",
};

const warningKey = (w: Warning) => `${w.kind}:${w.message}`;

/** Same message from several plans shows once. */
export function uniqueWarnings(warnings: Warning[]): Warning[] {
  const seen = new Set<string>();
  return warnings.filter((w) => {
    const key = warningKey(w);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/**
 * Splits plan warnings for the comparison page. A warning every plan has
 * (safety, test data, an assumed start date) is `shared` and shows once. The
 * rest differ by plan (e.g. "3 prices are estimates" vs "5 prices…"), so they
 * belong on that plan's card, not repeated in one list at the top.
 */
export function splitPlanWarnings(
  plans: { id: string; warnings: Warning[] }[],
  skip: (w: Warning) => boolean = () => false,
): { shared: Warning[]; byPlan: Map<string, Warning[]> } {
  const perPlan = plans.map((p) => uniqueWarnings(p.warnings.filter((w) => !skip(w))));
  const counts = new Map<string, number>();
  for (const list of perPlan) for (const w of list) counts.set(warningKey(w), (counts.get(warningKey(w)) ?? 0) + 1);
  const inAll = (w: Warning) => counts.get(warningKey(w)) === plans.length;
  return {
    shared: uniqueWarnings(perPlan.flat().filter(inAll)),
    byPlan: new Map(plans.map((p, i) => [p.id, perPlan[i].filter((w) => !inAll(w))])),
  };
}

export function WarningList({ warnings, compact = false }: { warnings: Warning[]; compact?: boolean }) {
  if (warnings.length === 0) return null;
  const size = compact ? "px-3 py-2 text-xs" : "px-4 py-3 text-sm";
  return (
    <ul className="flex flex-col gap-2">
      {warnings.map((w) => {
        const href = w.source_url ? safeHttpUrl(w.source_url) : null;
        return (
          <li key={warningKey(w)} className={`rounded-lg border ${size} ${STYLES[w.kind]}`}>
            <strong className="font-semibold">{LABELS[w.kind]}: </strong>
            {w.message}
            {href && (
              <>
                {" "}
                <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="underline">
                  Source
                </a>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}
