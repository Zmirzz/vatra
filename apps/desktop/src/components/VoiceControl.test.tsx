import {render, screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {beforeEach, expect, test} from "vitest";
import {useVoice, useVoiceKeeper, type VoiceStatus} from "../hub/voice";
import {ClientProvider} from "../rpc/context";
import {FakeService} from "../rpc/fake";
import {initialState, useAppStore} from "../state/store";
import {VoiceButton, VoiceDialog} from "./VoiceControl";

const GB = 1024 ** 3;
const status = (more: Partial<VoiceStatus> = {}): VoiceStatus => ({
  supported: true, installed: true, phase: "off", local: {possible: true, installed: true}, sizes: {local: 6.4 * GB, online: GB},
  choices: [{agent: "fast", model: "small-1"}], agent: null, ...more,
});
const fresh = {installed: false, local: {possible: true, installed: false}};
let service: FakeService;

function Page() { useVoiceKeeper(); return <><VoiceButton /><VoiceDialog /></>; }
const show = (first: VoiceStatus) => {
  service.results["voice.status"] = first;
  render(<ClientProvider client={service.client}><Page /></ClientProvider>);
};
const button = (name: string | RegExp) => screen.findByRole("button", {name});

beforeEach(() => {
  useAppStore.setState({...initialState(), status: "connected"});
  useVoice.setState({status: null, open: false, progress: null, error: null});
  service = new FakeService();
  service.open();
});

test("the first press explains it, prefers this computer, and downloads nothing before the person agrees", async () => {
  show(status(fresh));
  service.results["voice.install"] = status();
  await userEvent.click(await button("Voice control"));
  expect(screen.getByRole("radio", {name: /This computer.*6\.4 GB/, checked: true})).toBeTruthy();
  expect(service.calls("voice.install")).toEqual([]);
  await userEvent.click(await button("Set up"));
  expect(service.calls("voice.install")).toEqual([{consent: true, local: true}]);
  expect(await button("Turn on")).toBeTruthy();
});

test("without a strong graphics card the online way is offered", async () => {
  show(status({...fresh, local: {possible: false, installed: false}}));
  service.results["voice.install"] = status({local: {possible: false, installed: false}});
  await userEvent.click(await button("Voice control"));
  expect((screen.getByRole("radio", {name: /This computer/}) as HTMLButtonElement).disabled).toBe(true);
  await userEvent.click(await button("Set up"));
  expect(service.calls("voice.install")).toEqual([{consent: true, local: false}]);
});

test("once chosen, one press turns it on and the next one off", async () => {
  show(status({agent: "local"}));
  service.results["voice.start"] = status({agent: "local", phase: "on"});
  service.results["voice.stop"] = status({agent: "local"});
  await userEvent.click(await button("Voice control"));
  expect(service.calls("voice.start")).toEqual([{agent: "local", model: null}]);
  await userEvent.click(await screen.findByRole("button", {name: /Voice control\s*On/, pressed: true}));
  expect(service.calls("voice.stop").length).toBe(1);
});

test("an online AI starts with the recommended model, and any other can be typed", async () => {
  show(status({choices: [{agent: "openrouter", model: "openrouter/free", suggested: "fast/one"}]}));
  service.results["voice.start"] = status({phase: "on"});
  await userEvent.click(await button("Voice control options"));
  await userEvent.click(screen.getByRole("radio", {name: /An online AI/}));
  const field = screen.getByLabelText("Model") as HTMLInputElement;
  expect(field.value).toBe("fast/one");
  await userEvent.clear(field);
  await userEvent.type(field, "own/model");
  await userEvent.click(await button("Turn on"));
  expect(service.calls("voice.start")).toEqual([{agent: "openrouter", model: "own/model"}]);
});

test("without any AI the online way leads to the settings", async () => {
  show(status({choices: []}));
  await userEvent.click(await button("Voice control options"));
  await userEvent.click(screen.getByRole("radio", {name: /An online AI/}));
  await userEvent.click(await button("Add an AI"));
  expect(useAppStore.getState().settingsPage).toBe("agents");
});

test("a start that fails shows the reason, and turning it off on the bar shows here too", async () => {
  show(status({agent: "local"}));
  service.failures["voice.start"] = {code: -32000, message: "Close programs that use the graphics card"};
  await userEvent.click(await button("Voice control"));
  expect((await screen.findByRole("alert")).textContent).toContain("graphics card");
  service.notify("voice_state", {phase: "on"});
  expect(await screen.findByRole("button", {name: /Voice control\s*On/, pressed: true})).toBeTruthy();
  service.notify("voice_state", {phase: "off"});
  expect(await screen.findByRole("button", {name: "Voice control", pressed: false})).toBeTruthy();
});

test("deleting needs a second press", async () => {
  show(status({agent: "local"}));
  service.results["voice.remove"] = status(fresh);
  await userEvent.click(await button("Voice control options"));
  await userEvent.click(await button("Delete voice control"));
  expect(service.calls("voice.remove")).toEqual([]);
  await userEvent.click(await button("Press again to delete"));
  expect(service.calls("voice.remove").length).toBe(1);
});
