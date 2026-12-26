import {act, render, screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, test, vi} from "vitest";
import {FakeService} from "../rpc/fake";
import {VoiceBar} from "./VoiceBar";

const live = {microphone: true, speaking: false, working: false, heard: null, message: null};

test("the bar shows what was heard, asks when it isn't sure, and turns the microphone off", async () => {
  const service = new FakeService();
  service.results["voice.live"] = live;
  service.open();
  render(<VoiceBar client={service.client} />);
  expect(await screen.findByText("Listening")).toBeTruthy();
  act(() => service.notify("voice_live", {...live, working: true, heard: "Play a match", message: {kind: "confirm", name: "Start Game"}}));
  expect(screen.getByText("Press “Start Game”?")).toBeTruthy();
  expect(screen.getByText("“Play a match”")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", {name: "Yes"}));
  expect(service.calls("voice.answer")).toEqual([{yes: true}]);
  await userEvent.click(screen.getByRole("button", {name: "Turn the microphone off"}));
  expect(service.calls("voice.microphone")).toEqual([{on: false}]);
  await userEvent.click(screen.getByRole("button", {name: "Turn voice control off"}));
  await vi.waitFor(() => expect(service.calls("voice.stop").length).toBe(1));
});

test("it never says it listens before it knows, and learns it once connected", async () => {
  const service = new FakeService();
  service.results["voice.live"] = {...live, microphone: false};
  render(<VoiceBar client={service.client} />);
  expect(screen.queryByText("Listening")).toBeNull();
  act(() => service.open());
  expect(await screen.findByText("The microphone is off")).toBeTruthy();
});

test("while models change places it says what happens", async () => {
  const service = new FakeService();
  service.results["voice.live"] = live;
  service.open();
  const {container} = render(<VoiceBar client={service.client} />);
  await screen.findByText("Listening");
  act(() => service.notify("voice_live", {...live, working: true, switching: true, heard: "Write a letter", message: {kind: "gettingReady"}}));
  expect(screen.getByText("Getting ready to write…")).toBeTruthy();
  expect(container.querySelector(".voice-bar-filling")).toBeTruthy();
  act(() => service.notify("voice_live", {...live, working: true, switching: true, heard: "Write a letter", message: {kind: "wrote", name: ""}}));
  expect(screen.getByText("Written")).toBeTruthy();
  expect(screen.getByText("Getting ready for your next request…")).toBeTruthy();
  act(() => service.notify("voice_live", {...live, heard: "Write a letter", message: {kind: "wrote", name: ""}}));
  expect(container.querySelector(".voice-bar-filling")).toBeNull();
});
