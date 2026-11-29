import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import type { Option, Plan } from "@/lib/types";
import { Price } from "./Price";
import { failureReason, Infeasible, PlanComparison, ProgressSteps, TimedOut } from "./TripView";

const usd = (amount: number) => ({ amount, currency: "USD" });
const flight: Option = {
  id: "f",
  kind: "flight",
  title: "Round trip DEN – Tokyo",
  price: usd(1450),
  price_is_estimate: false,
  source_url: "https://example.com/f",
  fetched_at: "2026-11-21T00:00:00Z",
};
const plan = (id: string, title: string, total: number): Plan => ({
  id,
  trip_id: "t1",
  title,
  summary: "",
  flight_option_id: "f",
  days: [{ day: 1, items: [] }],
  cost_breakdown: [{ category: "flight", total: usd(1450) }],
  total: usd(total),
  budget: usd(5000),
  warnings: [{ kind: "safety", message: "Advisory in effect." }],
  saved: false,
});

describe("PlanComparison", () => {
  test("shows three plans against the budget, links to each, and a shared warning once", () => {
    render(
      <PlanComparison
        plans={[plan("a", "Temples and history", 4200), plan("b", "Food and nightlife", 4999.5), plan("c", "Day trips", 5100)]}
        options={[flight]}
      />,
    );
    expect(screen.getAllByRole("article")).toHaveLength(3);
    expect(screen.getByText("$800 under your $5,000 budget")).toBeDefined();
    expect(screen.getByText("$0 under your $5,000 budget")).toBeDefined(); // $0.50 left rounds down
    expect(screen.getByText("$100 over your $5,000 budget")).toBeDefined();
    expect(screen.getByRole("link", { name: /view and edit temples and history/i }).getAttribute("href")).toBe("/plans/a");
    expect(screen.getAllByText("Advisory in effect.")).toHaveLength(1);
  });

  test("warnings that differ by plan go on that plan's card, not repeated at the top", () => {
    const withEstimate = (p: Plan, count: number): Plan => ({
      ...p,
      warnings: [
        ...p.warnings,
        { kind: "estimate", message: `${count} prices are estimates, rounded up.` },
        { kind: "over_budget", message: "Your locked items go over." },
      ],
    });
    render(
      <PlanComparison
        plans={[
          withEstimate(plan("a", "Temples and history", 4200), 3),
          withEstimate(plan("b", "Food and nightlife", 4500), 5),
          plan("c", "Day trips", 4800),
        ]}
        options={[flight]}
      />,
    );
    const [a, b, c] = screen.getAllByRole("article");
    expect(within(a).getByText("3 prices are estimates, rounded up.")).toBeDefined();
    expect(within(b).getByText("5 prices are estimates, rounded up.")).toBeDefined();
    expect(within(c).queryByText(/prices are estimates/)).toBeNull();
    expect(screen.getAllByText(/prices are estimates/)).toHaveLength(2);
    // Shared by all three: once, above the cards.
    expect(screen.getAllByText("Advisory in effect.")).toHaveLength(1);
    expect(within(a).queryByText("Advisory in effect.")).toBeNull();
    // Cards already show over/under budget.
    expect(screen.queryByText("Your locked items go over.")).toBeNull();
  });
});

describe("failureReason", () => {
  const at = "2026-11-29T00:00:00Z";

  test("a failed trip shows the reason from its last step", () => {
    const steps = [
      { message: "Looking for flights", at },
      { message: "No flights found from DEN.", at },
    ];
    expect(failureReason({ status: "failed", steps })).toBe("No flights found from DEN.");
  });

  test("a failed trip with no steps gets a generic message", () => {
    expect(failureReason({ status: "failed", steps: [] })).toBe("Research failed for this trip.");
  });

  test("a trip that hasn't failed has no failure", () => {
    expect(failureReason({ status: "researching", steps: [{ message: "Found 4 flights", at }] })).toBeNull();
    expect(failureReason(null)).toBeNull();
  });
});

describe("Infeasible", () => {
  test("says so honestly with the minimum cost", () => {
    render(<Infeasible reason="Flights alone cost more." minCost={usd(9800)} budget={usd(500)} />);
    expect(screen.getByRole("heading", { name: /doesn't fit the budget/i })).toBeDefined();
    expect(screen.getByText("$9,800")).toBeDefined();
    expect(screen.getByRole("link", { name: "Change the trip" }).getAttribute("href")).toBe("/");
  });
});

describe("Price", () => {
  test("a javascript: source URL from a scraped page is not rendered as a link", () => {
    render(<Price option={{ ...flight, source_url: "javascript:alert(1)" }} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("source link unavailable")).toBeDefined();
  });
});

describe("slow research", () => {
  const progress = { status: "researching" as const, steps: [{ message: "Found 4 flights", at: "2026-11-22T00:00:00Z" }] };

  test("normal progress shows the steps and no slow notice", () => {
    render(<ProgressSteps progress={progress} />);
    expect(screen.getByText("Found 4 flights")).toBeDefined();
    expect(screen.queryByText(/taking longer than usual/)).toBeNull();
  });

  test("stalled shows a notice and a way out, and keeps the steps", () => {
    render(<ProgressSteps progress={progress} stalled connectionError="offline" />);
    expect(screen.getByText(/taking longer than usual/)).toBeDefined();
    expect(screen.getByText(/Trouble reaching the server \(offline\)/)).toBeDefined();
    expect(screen.getByRole("link", { name: /start over/i }).getAttribute("href")).toBe("/");
    expect(screen.getByText("Found 4 flights")).toBeDefined();
  });

  test("timed out offers check again and start over", () => {
    const onRetry = vi.fn();
    render(<TimedOut onRetry={onRetry} />);
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(onRetry).toHaveBeenCalledOnce();
    expect(screen.getByRole("link", { name: "Start over" }).getAttribute("href")).toBe("/");
  });
});
