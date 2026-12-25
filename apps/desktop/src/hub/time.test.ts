import {expect, test} from "vitest";
import {addLocalDays, startOfLocalDay} from "./time";

test("stepping through a whole year always lands on the start of the next local day, also when the clocks change", () => {
  let day = Math.floor(new Date(2026, 0, 1).getTime() / 1000);
  for (let i = 1; i <= 365; i++) {
    day = addLocalDays(day, 1);
    expect(day).toBe(startOfLocalDay(day));
    expect(day).toBe(Math.floor(new Date(2026, 0, 1 + i).getTime() / 1000));
  }
});
