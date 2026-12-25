import {usePreferences} from "../settings/preferences";

const en = {
  lang: "en", title: "Usage", intro: "What is left of your subscriptions right now, straight from Claude and ChatGPT.",
  left: "left", used: "used", resets: (when: string) => `Starts over ${when}`, inTime: (span: string) => `in ${span}`, now: "now",
  updated: (when: string) => `Updated ${when}`, justNow: "just now", minutesAgo: (n: number) => (n === 1 ? "a minute ago" : `${n} minutes ago`),
  refresh: "Refresh", refreshing: "Reading…", reading: "Reading your limits…",
  failed: "Couldn't read this just now.", stale: "These are the last known numbers.",
  nothing: "Connect your Claude or ChatGPT account to see how much of it is left.", connect: "Connect an account",
  names: {five_hour: "5-hour limit", seven_day: "Weekly limit", seven_day_opus: "Weekly limit, Opus", seven_day_sonnet: "Weekly limit, Sonnet", month: "Monthly limit", "5h limit": "5-hour limit", "Weekly limit": "Weekly limit"} as Record<string, string>,
  model: (name: string) => `Weekly limit, ${name}`,
  short: {five_hour: "5 hours", seven_day: "week", month: "month", "5h limit": "5 hours", "Weekly limit": "week"} as Record<string, string>,
  out: (when: string) => `Used up. Starts over ${when}`,
  history: "Last 30 days", tokens: "tokens", today: "Today", total: "30 days", average: "A day with use", busiest: "Busiest day",
  whatTokens: "Tokens are the pieces of text the AI reads and writes, about three quarters of a word each. Most are your conversation being read again with every message.",
  codexNote: "Everything on your ChatGPT account in Codex, on all your devices.", claudeNote: "Everything Claude Code did on this computer, in Vatra and outside it.",
  allowTitle: "See your Claude history", allowBody: "Claude doesn't publish it, but Claude Code keeps logs on this computer. Vatra can count the tokens in them. Only the counts are used, and nothing leaves your computer.",
  allow: "Count my tokens", counting: "Counting. The first time can take a minute…", disallow: "Stop counting", noHistory: "Nothing in the last 30 days.", chart: (name: string) => `${name}: tokens per day`,
};
export type UsageCopy = typeof en;
const ro: UsageCopy = {
  lang: "ro", title: "Consum", intro: "Cât a mai rămas acum din abonamentele tale, direct de la Claude și ChatGPT.",
  left: "rămas", used: "folosit", resets: (when) => `O ia de la capăt ${when}`, inTime: (span) => `peste ${span}`, now: "acum",
  updated: (when) => `Actualizat ${when}`, justNow: "chiar acum", minutesAgo: (n) => (n === 1 ? "acum un minut" : `acum ${n}${n >= 20 ? " de" : ""} minute`),
  refresh: "Actualizează", refreshing: "Se citește…", reading: "Se citesc limitele…",
  failed: "Nu am putut citi acum.", stale: "Acestea sunt ultimele cifre cunoscute.",
  nothing: "Conectează-ți contul Claude sau ChatGPT ca să vezi cât a mai rămas din el.", connect: "Conectează un cont",
  names: {five_hour: "Limita de 5 ore", seven_day: "Limita săptămânală", seven_day_opus: "Limita săptămânală, Opus", seven_day_sonnet: "Limita săptămânală, Sonnet", month: "Limita lunară", "5h limit": "Limita de 5 ore", "Weekly limit": "Limita săptămânală"},
  model: (name) => `Limita săptămânală, ${name}`,
  short: {five_hour: "5 ore", seven_day: "săptămână", month: "lună", "5h limit": "5 ore", "Weekly limit": "săptămână"},
  out: (when) => `S-a terminat. O ia de la capăt ${when}`,
  history: "Ultimele 30 de zile", tokens: "tokeni", today: "Azi", total: "30 de zile", average: "Într-o zi cu folosire", busiest: "Cea mai plină zi",
  whatTokens: "Tokenii sunt bucățile de text pe care AI-ul le citește și le scrie, cam trei sferturi de cuvânt fiecare. Cei mai mulți vin din recitirea conversației la fiecare mesaj.",
  codexNote: "Tot ce ai făcut în Codex cu contul tău ChatGPT, pe toate dispozitivele.", claudeNote: "Tot ce a făcut Claude Code pe acest calculator, în Vatra și în afara ei.",
  allowTitle: "Vezi istoricul Claude", allowBody: "Claude nu îl publică, dar Claude Code păstrează jurnale pe acest calculator. Vatra poate număra tokenii din ele. Se folosesc doar numerele și nimic nu pleacă de pe calculatorul tău.",
  allow: "Numără tokenii", counting: "Se numără. Prima dată poate dura un minut…", disallow: "Nu mai număra", noHistory: "Nimic în ultimele 30 de zile.", chart: (name) => `${name}: tokeni pe zi`,
};
export const useUsageCopy = (): UsageCopy => (usePreferences((state) => state.preferences.language) === "ro" ? ro : en);

/** "3 d 4 h", in the units both languages read the same way. */
export function spanUntil(at: number, t: UsageCopy, now = Date.now()): string {
  const minutes = Math.ceil((at * 1000 - now) / 60_000);
  if (minutes <= 0) return t.now;
  const days = Math.floor(minutes / 1440), hours = Math.floor((minutes % 1440) / 60), rest = minutes % 60;
  const day = t.lang === "ro" ? "z" : "d", hour = t.lang === "ro" ? "ore" : "h";
  return t.inTime(days ? `${days} ${day} ${hours} ${hour}` : hours ? `${hours} ${hour} ${rest} min` : `${rest} min`);
}
export const compact = (value: number, lang: string): string => new Intl.NumberFormat(lang === "ro" ? "ro-RO" : "en-US", {notation: "compact", maximumFractionDigits: 1}).format(value);
