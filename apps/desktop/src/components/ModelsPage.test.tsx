import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { ClientProvider } from "../rpc/context";
import { FakeService } from "../rpc/fake";
import { setLanguage } from "../copy";
import { initialState, useAppStore } from "../state/store";
import { MemorySquares } from "./LocalAi";
import { ModelsPage } from "./ModelsPage";

const GIB = 1024 ** 3;
let service: FakeService;
const hardware = { cpu: { name: "CPU", cores: 10, threads: 16 }, ram: { total: 32 * GIB, available: 16 * GIB }, gpus: [{ name: "RTX 5060", backend: "Vulkan0", total: 8 * GIB, free: 7 * GIB, source: "llama", integrated: false }], diskFree: 100 * GIB };
const local = { slug: "qwen3-4b-q4_k_m", agent: "local:qwen3-4b-q4_k_m", repo: "unsloth/Qwen3-4B-Instruct-2507-GGUF", variant: "Q4_K_M", sizeBytes: 2.3 * GIB, running: false, missing: false };
const estimate = (fit: string) => ({ needed: 9 * GIB, weights: 5 * GIB, kv: 3 * GIB, overhead: GIB, ctx: 32768, fit, notes: [] });

function setup(results: Record<string, unknown> = {}) {
  Object.assign(service.results, {
    "hardware.get": hardware,
    "llama.status": { installed: true, install: { server: "llama-server.exe", build: 12019, caps: { fit: true } } },
    "models.installed": [local],
    "models.labels": [{ agent: local.agent, label: "complete", reasons: [], estimated: true, checkedAt: null, llamaBuild: null, stale: false, results: null }],
    ...results,
  });
  render(<ClientProvider client={service.client}><ModelsPage /></ClientProvider>);
}

beforeEach(() => { setLanguage("en"); useAppStore.setState(initialState()); service = new FakeService(); service.open(); });

test("shows the estimate word without a check", async () => {
  setup();
  const card = (await screen.findByText("Qwen3 4B", { selector: "b" })).closest("li") as HTMLElement;
  expect(within(card).getByText("Complete")).toBeTruthy();
  expect(within(card).getByText("Estimate")).toBeTruthy();
  expect(within(card).getByText(/Should handle tools, MCP and agents/)).toBeTruthy();
  expect(within(card).queryByText("Tools, MCP and agents work.")).toBeNull();
  expect(within(card).queryByText(/Short check/)).toBeNull();
  expect(await screen.findByText(/llama.cpp 12019/)).toBeTruthy();
});

test("measured label shows date, build, reasons and what the check didn't prove", async () => {
  setup({ "models.labels": [{ agent: local.agent, label: "partial", reasons: ["toolsUnreliable", "slow"], estimated: false, checkedAt: 1_700_000_000, llamaBuild: 12019, stale: true, results: { speed: { promptTps: 500, genTps: 3.2, seconds: 4 }, tools: { passed: 1, of: 2 }, toolFailures: [] } }] });
  const card = (await screen.findByText("Qwen3 4B", { selector: "b" })).closest("li") as HTMLElement;
  expect(within(card).getByText("Partial")).toBeTruthy();
  expect(within(card).queryByText("Estimate")).toBeNull();
  expect(within(card).getByText(/with llama.cpp build 12019/)).toBeTruthy();
  expect(within(card).getByText(/one of two tries failed/)).toBeTruthy();
  expect(within(card).getByText("Short check: one tool, one MCP call. Long tasks, subagents and skills weren't tested.")).toBeTruthy();
  expect(within(card).getByText(/Check again/)).toBeTruthy();
  expect(within(card).getByText("3.2 tokens a second")).toBeTruthy();
});

const small = { family: "Qwen3", repo: "unsloth/Qwen3-8B-GGUF", variant: "Q4_K_M", size: 5 * GIB, estimate: { ...estimate("split") }, alternatives: [], unlockVramGib: 12, lowQuality: false, note: "Small and quick." };

test("a suggestion says in plain words how it will run here, and one press downloads it", async () => {
  setup({ "models.suggest": [small] });
  const card = (await screen.findByRole("heading", { name: "Qwen3 8B" })).closest("li") as HTMLElement;
  expect(within(card).getByText("Best for this computer")).toBeTruthy();
  expect(within(card).getByText("Medium")).toBeTruthy();
  expect(within(card).getByRole("img", { name: /Takes 9.0 GB while it works. Doesn't fit on the graphics card/ })).toBeTruthy();
  await userEvent.click(within(card).getByRole("button", { name: "Download 5.0 GB" }));
  expect(service.calls("models.download")).toEqual([{ repo: small.repo, variant: "Q4_K_M", mmproj: false }]);
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(await screen.findByText("Qwen3 8B is ready.")).toBeTruthy();
});

test("stopping a download is not reported as an error", async () => {
  service.failures["models.download"] = { code: -32000, message: "the download was cancelled" };
  setup({ "models.suggest": [small] });
  await userEvent.click(await screen.findByRole("button", { name: "Download 5.0 GB" }));
  await waitFor(() => expect((screen.getByRole("button", { name: "Download 5.0 GB" }) as HTMLButtonElement).disabled).toBe(false));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a model that is already here isn't offered for download again", async () => {
  setup({ "models.suggest": [{ ...small, repo: local.repo }] });
  const card = (await screen.findByRole("heading", { name: "Qwen3 4B" })).closest("li") as HTMLElement;
  expect(await within(card).findByText("On your computer")).toBeTruthy();
  expect(within(card).queryByRole("button", { name: /Download/ })).toBeNull();
});

test("without the program that runs models, one press asks once and then goes on to the model by itself", async () => {
  setup({
    "models.suggest": [small], "llama.status": { installed: false, installCommand: "winget install ggml.llamacpp" },
    "deps.status": { winget: true, packages: [{ id: "ggml.llamacpp", name: "llama.cpp", purpose: "localModels", command: "winget install", installed: false }] },
  });
  await userEvent.click(await screen.findByRole("button", { name: "Download 5.0 GB" }));
  const dialog = await screen.findByRole("dialog", { name: "Install llama.cpp?" });
  expect(service.calls("deps.install")).toEqual([]);
  expect(service.calls("models.download")).toEqual([]);
  service.results["llama.status"] = { installed: true, install: { server: "x", build: 1, caps: { fit: true } } };
  await userEvent.click(within(dialog).getByRole("button", { name: "Install" }));
  await userEvent.click(await within(dialog).findByRole("button", { name: "Close" }));
  await waitFor(() => expect(service.calls("models.download")).toHaveLength(1));
});

test("the memory squares follow what the service worked out, also when rounding would say otherwise", () => {
  const used = (fit: "gpu" | "split" | "cpuOnly", needed: number, zone: string) => {
    const view = render(<MemorySquares memory={{ fast: 7 * GIB, slow: 13 * GIB }} estimate={{ ...estimate(fit), needed: needed * GIB, fit }} />);
    const count = view.container.querySelectorAll(`.memory-${zone} i[data-used="true"]`).length;
    view.unmount();
    return count;
  };
  expect(used("gpu", 7.6, "slow")).toBe(0);
  expect(used("split", 7.1, "slow")).toBe(1);
  expect(used("cpuOnly", 4, "fast")).toBe(0);
});

test("a variant that is too large can still be downloaded, with a warning", async () => {
  setup({
    "models.search": [{ id: "big/Model-GGUF", downloads: 1200, likes: 3, gated: false }],
    "models.files": { repo: "big/Model-GGUF", gated: false, ctx: 32768, label: "complete", reasons: ["notEnoughMemory"], variants: [{ name: "Q8_0", size: 40 * GIB, mmproj: [], estimate: estimate("tooLarge"), lowQuality: false }] },
  });
  await userEvent.type(await screen.findByRole("textbox", { name: "Search Hugging Face" }), "big");
  await userEvent.click(screen.getByRole("button", { name: "Search" }));
  await userEvent.click(await screen.findByRole("button", { name: /big\/Model-GGUF/ }));
  expect(await screen.findByText(/Probably too large for this computer. You can still try it./)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Download" }) as HTMLButtonElement).disabled).toBe(false);
});

test("checking an API model asks about cost first", async () => {
  setup({ "models.installed": [], "models.labels": [{ agent: "api", label: "notChecked", reasons: [], estimated: true, checkedAt: null, llamaBuild: null, stale: false, results: null }] });
  await userEvent.click(await screen.findByRole("button", { name: "Check" }));
  expect(service.calls("models.check")).toEqual([]);
  const dialog = screen.getByRole("alertdialog", { name: "This check may cost money" });
  expect(within(dialog).getByText(/may charge/)).toBeTruthy();
  await userEvent.click(within(dialog).getByRole("button", { name: "Continue" }));
  expect(service.calls("models.check")).toEqual([{ agent: "api", consentCost: true }]);
});

test("a local check runs without a cost question", async () => {
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Check" }));
  expect(service.calls("models.check")).toEqual([{ agent: local.agent, consentCost: false }]);
});

test("Romanian labels", async () => {
  setLanguage("ro");
  setup();
  expect(await screen.findByText("Complet")).toBeTruthy();
  expect(screen.getByText("Estimare")).toBeTruthy();
});
