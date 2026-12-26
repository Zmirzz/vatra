import {render, screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {beforeEach, expect, test, vi} from "vitest";
import {useVoice, useVoiceKeeper, type VoiceStatus} from "../hub/voice";
import {ClientProvider} from "../rpc/context";
import {FakeService} from "../rpc/fake";
import {initialState, useAppStore} from "../state/store";
import {VoiceButton, VoiceDialog} from "./VoiceControl";

const status = (more: Partial<VoiceStatus> = {}): VoiceStatus => ({
  supported: true, installed: true, phase: "off", choices: [{agent: "fast", model: "small-1", local: false}], agent: null, ...more,
});
let service: FakeService;

function Page() { useVoiceKeeper(); return <><VoiceButton /><VoiceDialog /></>; }
const show = (first: VoiceStatus) => {
  service.results["voice.status"] = first;
  render(<ClientProvider client={service.client}><Page /></ClientProvider>);
};

beforeEach(() => {
  useAppStore.setState({...initialState(), status: "connected"});
  useVoice.setState({status: null, open: false, line: null, error: null});
  service = new FakeService();
  service.open();
});

test("the first press explains it, and nothing is installed before the person agrees", async () => {
  show(status({installed: false}));
  service.results["voice.install"] = status();
  await userEvent.click(await screen.findByRole("button", {name: "Voice control"}));
  expect(screen.getByRole("dialog").textContent).toContain("English only");
  expect(service.calls("voice.install")).toEqual([]);
  await userEvent.click(screen.getByRole("button", {name: "Set up"}));
  expect(service.calls("voice.install")).toEqual([{consent: true}]);
  expect(await screen.findByRole("button", {name: "Turn on"})).toBeTruthy();
});

test("once an AI is chosen, one press turns it on and the next one off", async () => {
  show(status({agent: "fast"}));
  service.results["voice.start"] = status({agent: "fast", phase: "on"});
  service.results["voice.stop"] = status({agent: "fast"});
  await userEvent.click(await screen.findByRole("button", {name: "Voice control"}));
  expect(service.calls("voice.start")).toEqual([{agent: "fast", model: null}]);
  await userEvent.click(await screen.findByRole("button", {name: /Voice control\s*On/, pressed: true}));
  expect(service.calls("voice.stop").length).toBe(1);
});

test("an AI that was removed is chosen again instead of started", async () => {
  show(status({agent: "gone"}));
  await userEvent.click(await screen.findByRole("button", {name: "Voice control"}));
  expect(service.calls("voice.start")).toEqual([]);
  expect(screen.getByRole("combobox", {name: "AI that does the work"})).toBeTruthy();
});

test("without a usable AI it says so and leads to the settings", async () => {
  show(status({choices: []}));
  await userEvent.click(await screen.findByRole("button", {name: "Voice control"}));
  await userEvent.click(screen.getByRole("button", {name: "Add an AI"}));
  expect(useAppStore.getState().settingsPage).toBe("agents");
});

test("a start that fails shows the reason", async () => {
  show(status({agent: "fast"}));
  service.failures["voice.start"] = {code: -32000, message: "ZeroDive is already open"};
  await userEvent.click(await screen.findByRole("button", {name: "Voice control"}));
  expect((await screen.findByRole("alert")).textContent).toContain("already open");
});

test("closing the bar itself turns the button off", async () => {
  show(status({phase: "on"}));
  await screen.findByRole("button", {pressed: true});
  service.notify("voice_state", {phase: "off"});
  expect(await screen.findByRole("button", {name: "Voice control", pressed: false})).toBeTruthy();
});

test("it isn't offered where it can't run", async () => {
  show(status({supported: false}));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.queryByRole("button")).toBeNull();
});

test("deleting needs a second press", async () => {
  show(status({agent: "fast"}));
  service.results["voice.remove"] = status({installed: false});
  await userEvent.click(await screen.findByRole("button", {name: "Voice control options"}));
  await userEvent.click(screen.getByRole("button", {name: "Delete voice control"}));
  expect(service.calls("voice.remove")).toEqual([]);
  await userEvent.click(screen.getByRole("button", {name: "Press again to delete"}));
  expect(service.calls("voice.remove").length).toBe(1);
});

test("any model of the service can be typed, and it is the one that starts", async () => {
  show(status({agent: "fast", model: "big/one"}));
  service.results["voice.models"] = ["big/one", "tiny"];
  service.results["voice.start"] = status({agent: "fast", model: "own/model", phase: "on"});
  await userEvent.click(await screen.findByRole("button", {name: "Voice control options"}));
  const field = screen.getByLabelText("Model") as HTMLInputElement;
  expect(field.value).toBe("big/one");
  await userEvent.clear(field);
  await userEvent.type(field, "own/model");
  await userEvent.click(screen.getByRole("button", {name: "Turn on"}));
  expect(service.calls("voice.start")).toEqual([{agent: "fast", model: "own/model"}]);
});

test("a local model is suggested, downloaded with its eyes, and then chosen", async () => {
  const repo = "unsloth/gemma-3-4b-it-GGUF";
  const estimate = {needed: 4, fit: "gpu"};
  show(status({agent: "fast"}));
  service.results["voice.suggest"] = {family: "Gemma", repo, variant: "Q4_K_M", size: 3 * 1024 ** 3, estimate, note: ""};
  service.results["llama.status"] = {installed: true};
  service.results["agents.list"] = ["fast", "local:gemma"];
  await userEvent.click(await screen.findByRole("button", {name: "Voice control options"}));
  const get = await screen.findByRole("button", {name: "Download 3.0 GB"});
  service.results["models.installed"] = [{slug: "gemma", agent: "local:gemma", repo, variant: "Q4_K_M", sizeBytes: 1, running: false, missing: false}];
  service.results["voice.status"] = status({agent: "fast", choices: [{agent: "fast", model: "small-1", local: false}, {agent: "local:gemma", model: "gemma", local: true}]});
  await userEvent.click(get);
  expect(service.calls("models.download")).toEqual([{repo, variant: "Q4_K_M", mmproj: true}]);
  await vi.waitFor(() => expect((screen.getByRole("combobox", {name: "AI that does the work"}) as HTMLSelectElement).value).toBe("local:gemma"));
  expect(screen.queryByText(/Free and private/)).toBeNull();
});

test("an OpenRouter account starts with the recommended model, not with its chat model", async () => {
  show(status({choices: [{agent: "openrouter", model: "openrouter/free", local: false, suggested: "fast/one"}]}));
  service.results["voice.start"] = status({phase: "on"});
  await userEvent.click(await screen.findByRole("button", {name: "Voice control options"}));
  expect((screen.getByLabelText("Model") as HTMLInputElement).value).toBe("fast/one");
  await userEvent.click(screen.getByRole("button", {name: "Turn on"}));
  expect(service.calls("voice.start")).toEqual([{agent: "openrouter", model: "fast/one"}]);
});
