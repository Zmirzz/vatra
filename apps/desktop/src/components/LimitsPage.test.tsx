import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { setLanguage } from "../copy";
import { useLimits, useLimitsKeeper } from "../hub/limits";
import { ClientProvider } from "../rpc/context";
import { FakeService } from "../rpc/fake";
import { initialState, useAppStore } from "../state/store";
import { LimitsPage } from "./LimitsPage";
import { UsageMeter } from "./UsageMeter";

let service: FakeService;
const soon = Math.floor(Date.now() / 1000);
const claude = { id: "claude", name: "Claude", refreshable: true, plan: "pro", updated: soon, windows: [{ key: "five_hour", left: 0.58, resets_at: soon + 7200 }, { key: "seven_day", left: 0.13, resets_at: soon + 86_400 * 2 }, { key: "model:Opus", left: 0.5 }] };
const codex = { id: "codex", name: "ChatGPT", refreshable: true, plan: "plus", updated: soon, windows: [{ key: "five_hour", left: 0.01, resets_at: soon + 600 }] };
const ui = (node: React.ReactNode) => render(<ClientProvider client={service.client}>{node}</ClientProvider>);
beforeEach(() => {
  setLanguage("en"); useAppStore.setState(initialState()); useLimits.setState({ providers: [], loaded: false, busy: [], failed: {} });
  service = new FakeService(); service.open();
  service.results["limits.get"] = { providers: [claude, codex] };
  service.results["limits.refresh"] = { providers: [claude, codex] };
});

test("opening the page asks each account for its numbers of this moment", async () => {
  ui(<LimitsPage />);
  const card = await screen.findByRole("article", { name: "Claude" });
  expect(within(card).getByText("Pro")).toBeTruthy();
  expect(within(card).getByRole("progressbar", { name: "Weekly limit" }).getAttribute("aria-valuenow")).toBe("13");
  expect(within(card).getByText("Weekly limit, Opus")).toBeTruthy();
  expect(within(card).getByText(/Starts over in 2 h 0 min/)).toBeTruthy();
  await waitFor(() => expect(service.calls("limits.refresh")).toEqual([{ provider: "claude" }, { provider: "codex" }]));
});

test("a reading that fails says why and keeps the last numbers", async () => {
  service.results["limits.get"] = { providers: [codex] };
  service.failures["limits.refresh"] = { code: -32602, message: "Codex took too long to answer." };
  ui(<LimitsPage />);
  expect(await screen.findByText("Codex took too long to answer.")).toBeTruthy();
  expect(screen.getByText(/last known numbers/)).toBeTruthy();
  expect(screen.getByRole("progressbar")).toBeTruthy();
});

test("Claude's logs are counted only after the person says yes", async () => {
  const day = new Date(); const key = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
  service.results["limits.history"] = { length: 30, providers: [{ id: "claude", name: "Claude", allowed: false, days: null }] };
  ui(<LimitsPage />);
  const button = await screen.findByRole("button", { name: "Count my tokens" });
  expect(service.calls("limits.allow_history")).toEqual([]);
  service.results["limits.history"] = { length: 30, providers: [{ id: "claude", name: "Claude", allowed: true, days: { [key]: 1_500_000 } }] };
  await userEvent.click(button);
  expect(service.calls("limits.allow_history")).toEqual([{ allowed: true }]);
  expect(await screen.findByText("1.5M tokens")).toBeTruthy();
});

test("the list always shows the limit that will stop each account first, and opens the page", async () => {
  useLimits.setState({ providers: [claude, codex], loaded: true });
  ui(<UsageMeter />);
  await userEvent.click(screen.getByRole("button", { name: "Usage: Claude 13% left, ChatGPT 1% left" }));
  expect(useAppStore.getState().settingsPage).toBe("limits");
});

test("the numbers are read when the app opens, and not at all without an online assistant", async () => {
  const Keeper = () => { useLimitsKeeper(); return null; };
  useAppStore.setState({ status: "connected", agents: ["local:qwen"] });
  ui(<Keeper />);
  expect(service.calls("limits.get")).toEqual([]);
  act(() => useAppStore.setState({ agents: ["local:qwen", "claude"] }));
  await waitFor(() => expect(service.calls("limits.refresh")).toHaveLength(2));
});
