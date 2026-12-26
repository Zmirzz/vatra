import {render, screen, waitFor} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {beforeEach, expect, test, vi} from "vitest";
import {holdsWindow, WindowControls} from "./WindowControls";

const win = vi.hoisted(() => ({
  isMaximized: vi.fn(async () => false), onResized: vi.fn(async (_changed: () => void) => () => undefined),
  minimize: vi.fn(async () => undefined), toggleMaximize: vi.fn(async () => undefined), close: vi.fn(async () => undefined), startDragging: vi.fn(async () => undefined),
}));
vi.mock("@tauri-apps/api/window", () => ({getCurrentWindow: () => win}));
beforeEach(() => { vi.clearAllMocks(); });

test("the three buttons do what they say, and closing goes through the window's own close", async () => {
  render(<WindowControls />);
  await userEvent.click(screen.getByRole("button", {name: "Minimize"}));
  await userEvent.click(screen.getByRole("button", {name: "Maximize"}));
  await userEvent.click(screen.getByRole("button", {name: "Close"}));
  await waitFor(() => expect(win.close).toHaveBeenCalledOnce());
  expect(win.minimize).toHaveBeenCalledOnce();
  expect(win.toggleMaximize).toHaveBeenCalledOnce();
  expect(win.startDragging).not.toHaveBeenCalled();
});

test("a maximized window offers to restore", async () => {
  render(<WindowControls />);
  await waitFor(() => expect(win.onResized).toHaveBeenCalled());
  win.isMaximized.mockResolvedValueOnce(true);
  win.onResized.mock.calls[0][0]();
  expect(await screen.findByRole("button", {name: "Restore"})).toBeTruthy();
});

test("only empty places at the top move the window", () => {
  document.body.innerHTML = '<header><b>Title</b><button><i>x</i></button></header><div class="dialog"><p>Text</p></div>';
  expect(holdsWindow(document.querySelector("b"), 20)).toBe(true);
  expect(holdsWindow(document.querySelector("b"), 200)).toBe(false);
  expect(holdsWindow(document.querySelector("i"), 20)).toBe(false);
  expect(holdsWindow(document.querySelector(".dialog p"), 20)).toBe(false);
});
