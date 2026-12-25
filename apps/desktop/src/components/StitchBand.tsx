import { useId } from "react";

// One repeat of an embroidered hem: the app's rhombus, joined to the next one by a small cross.
const REPEAT = [
  "....#.........",
  "...#.#........",
  "..#.#.#....#..",
  ".#.###.#..#.#.",
  "#.##.##.##.#.#",
  ".#.###.#..#.#.",
  "..#.#.#....#..",
  "...#.#........",
  "....#.........",
];

/** The hem of the start screen and of setup. It is the one ornament in the app, so it appears nowhere else. */
export function StitchBand({ stitch = 4 }: { stitch?: number }) {
  const id = useId();
  const width = REPEAT[0].length * stitch, height = REPEAT.length * stitch;
  return (
    <svg className="stitch-band" width="100%" height={height} aria-hidden="true">
      <defs>
        <pattern id={id} width={width} height={height} patternUnits="userSpaceOnUse">
          {REPEAT.flatMap((line, y) => [...line].flatMap((cell, x) => cell === "#" ? [<rect key={`${x}-${y}`} x={x * stitch} y={y * stitch} width={stitch * 0.84} height={stitch * 0.84} />] : []))}
        </pattern>
      </defs>
      <rect width="100%" height={height} fill={`url(#${id})`} />
    </svg>
  );
}
