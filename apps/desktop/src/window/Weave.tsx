import {useEffect, useRef, type CSSProperties} from "react";
import type {RpcClient} from "../rpc/client";

const PATTERN = ["....#....", "...#.#...", "..#.#.#..", ".#.###.#.", "#.##.##.#", ".#.###.#.", "..#.#.#..", "...#.#...", "....#...."];
const STITCHES = PATTERN.flatMap((line, y) => [...line].flatMap((cell, x) => (cell === "#" ? [{x, y, far: Math.abs(x - 4) + Math.abs(y - 4)}] : [])));

/** Vatra's mark, sewn from its heart outwards when the bar opens. */
export function SewnMark() {
  return (
    <svg className="mark sewn" width={26} height={26} viewBox="0 0 9 9" aria-hidden="true">
      {STITCHES.map(({x, y, far}) => <rect key={`${x}-${y}`} x={x} y={y} width=".86" height=".86" style={{"--far": far} as CSSProperties} />)}
    </svg>
  );
}

const COLUMNS = 38, ROWS = 7, CELL = 6;
/** Each column is a diamond's slice, so a steady voice weaves the same hem that runs along the start screen. */
const HEM = [0.55, 0.8, 1, 0.8, 0.55, 0.35];

/** The voice as cloth: every moment of sound becomes a column of stitches that the mark feeds to the right. */
export function Weave({client, label}: {client: RpcClient; label: string}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cloth = canvas.current, pen = cloth?.getContext("2d");
    if (!cloth || !pen) return;
    const scale = window.devicePixelRatio || 1;
    [cloth.width, cloth.height] = [COLUMNS * CELL * scale, ROWS * CELL * scale];
    pen.scale(scale, scale);
    const accent = getComputedStyle(cloth).getPropertyValue("--accent").trim() || "currentColor";
    const still = matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const columns: number[] = new Array(COLUMNS).fill(0);
    let level = 0, shown = 0, passed = 0, last = performance.now(), frame = 0;
    const off = client.on((notice) => { if (notice.method === "voice_level") level = notice.params.level; });
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      const time = Math.min(60, now - last);
      last = now;
      shown += (level - shown) * Math.min(1, time / 70);
      passed += time;
      // One new column every 45 ms. Without motion the cloth stays and only its height follows the voice.
      if (passed >= 45) {
        passed %= 45;
        if (still) columns.fill(shown); else { columns.pop(); columns.unshift(shown); }
      }
      pen.clearRect(0, 0, COLUMNS * CELL, ROWS * CELL);
      pen.fillStyle = accent;
      const slide = still ? 0 : (passed / 45) * CELL, middle = (ROWS - 1) / 2;
      columns.forEach((loud, index) => {
        const reach = loud * HEM[index % HEM.length] * (middle + 0.6);
        const fade = 1 - (index / COLUMNS) ** 1.6;
        for (let row = 0; row < ROWS; row++) {
          const away = Math.abs(row - middle);
          // A stitch is pulled tight as the voice reaches it. The middle thread is always there.
          const size = Math.max(away === 0 ? 0.34 : 0, Math.min(1, reach - away + 0.5)) * (CELL - 1);
          if (size < 0.6) continue;
          pen.globalAlpha = fade * (away === 0 && size < 2.2 ? 0.45 : 1);
          pen.fillRect(index * CELL + slide - CELL + (CELL - size) / 2, row * CELL + (CELL - size) / 2, size, size);
        }
      });
    };
    frame = requestAnimationFrame(draw);
    return () => { off(); cancelAnimationFrame(frame); };
  }, [client]);
  return <div className="voice-bar-words voice-bar-weave" role="status" aria-label={label}><canvas ref={canvas} aria-hidden="true" /></div>;
}

/** A running stitch sewn once around the bar, when it needs an answer. */
export function Hem() {
  return (
    <svg className="voice-bar-hem" aria-hidden="true">
      <defs><mask id="voice-sewing" maskUnits="userSpaceOnUse" x="-4" y="-4" width="100%" height="100%" style={{width: "calc(100% + 8px)", height: "calc(100% + 8px)"}}><rect className="voice-bar-needle" pathLength={1} /></mask></defs>
      <rect className="voice-bar-stitch" mask="url(#voice-sewing)" />
    </svg>
  );
}
