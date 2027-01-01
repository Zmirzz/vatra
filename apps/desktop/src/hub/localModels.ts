import {usePreferences} from "../settings/preferences";
import type {Fit, Task} from "../rpc/types";

/** How big a model is, which is roughly how much it knows and how well it reasons. */
export type Strength = 1 | 2 | 3;
type Known = {name: string; maker: string; strength: Strength; sees?: boolean; en: string; ro: string};

/** The models Vatra suggests, in words for someone who has never picked one. Any other model shows its own name. */
const KNOWN: Record<string, Known> = {
  "pewdsiepie/Ajax-9B-GGUF": {name: "Ajax 9B", maker: "PewDiePie", strength: 2, sees: true, en: "Good at searching the web and using tools. It rarely refuses a request.", ro: "Bun la căutat pe internet și la folosit unelte. Refuză rar o cerere."},
  "unsloth/Qwen3-4B-Instruct-2507-GGUF": {name: "Qwen3 4B", maker: "Alibaba", strength: 1, en: "Quick answers, short texts and everyday questions.", ro: "Răspunsuri rapide, texte scurte și întrebări de zi cu zi."},
  "unsloth/Qwen3-8B-GGUF": {name: "Qwen3 8B", maker: "Alibaba", strength: 2, en: "A good balance: writes well and still answers quickly.", ro: "Un bun echilibru: scrie bine și răspunde destul de repede."},
  "unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF": {name: "Qwen3 30B", maker: "Alibaba", strength: 3, en: "Handles harder questions and long texts.", ro: "Se descurcă la întrebări grele și texte lungi."},
  "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF": {name: "Qwen3 Coder 30B", maker: "Alibaba", strength: 3, en: "Made for writing and fixing code.", ro: "Făcut pentru scris și reparat cod."},
  "unsloth/gpt-oss-20b-GGUF": {name: "gpt-oss 20B", maker: "OpenAI", strength: 3, en: "An open model from the makers of ChatGPT. Good at reasoning.", ro: "Un model deschis de la creatorii ChatGPT. Bun la raționament."},
  "unsloth/gemma-3-4b-it-GGUF": {name: "Gemma 3 4B", maker: "Google", strength: 1, sees: true, en: "Small and quick, and it can look at pictures.", ro: "Mic și rapid, și poate privi imagini."},
  "unsloth/gemma-3-12b-it-GGUF": {name: "Gemma 3 12B", maker: "Google", strength: 2, sees: true, en: "Reads long documents and understands pictures.", ro: "Citește documente lungi și înțelege imagini."},
  "unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF": {name: "Mistral Small 24B", maker: "Mistral", strength: 3, sees: true, en: "Strong at writing, and it understands pictures.", ro: "Scrie foarte bine și înțelege imagini."},
};
export const knownModel = (repo: string | null | undefined): Known | null => (repo ? KNOWN[repo] ?? null : null);

export const SPEED: Record<Fit, 0 | Strength> = {gpu: 3, split: 2, cpuOnly: 1, tooLarge: 0};

const en = {
  lang: "en" as "en" | "ro",
  title: "An AI of your own", intro: "It lives on this computer. It's free, works without internet, and nothing you write leaves here.",
  what: "What do you want it for?",
  tasks: {everyday: "Chat and writing", coding: "Writing code", longDocuments: "Long documents", vision: "Pictures"} as Record<Task, string>,
  best: "Best for this computer", by: (maker: string) => `by ${maker}`,
  speed: "Speed", smart: "Ability",
  speeds: ["Won't run well", "Slow", "Medium", "Fast"], smarts: ["", "Basic", "Good", "Strong"],
  get: (size: string) => `Download ${size} GB`, sees: "Sees pictures (1 GB extra)", have: "On your computer", tests: "Tests for your other assistants",
  memory: {
    title: "Your computer's memory", unit: (gb: number) => `Each square is ${gb} GB.`,
    fast: "Graphics card: fast", slow: "Ordinary memory: slower", used: (gb: string) => `Takes ${gb} GB while it works`,
    fits: "Fits on the graphics card.", spills: "Doesn't fit on the graphics card, so part of it runs slower.", cpu: "Runs without the graphics card, so it's slow.", big: "Too big for this computer.",
  },
  noDisk: (free: string) => `Only ${free} GB are free on your disk.`,
  steps: {engine: "Preparing", download: "Downloading", ready: "Ready"},
  progress: (done: string, total: string) => `${done} of ${total} GB`, starting: "Starting the download…", left: (time: string) => `about ${time} left`,
  minutes: (n: number) => (n <= 1 ? "a minute" : `${n} minutes`), hours: (h: number, m: number) => `${h} h ${m} min`,
  keep: "You can keep using Vatra while it downloads.", stop: "Stop", finished: (name: string) => `${name} is ready.`, talk: "Start a conversation",
  yours: "On your computer", working: "Working now", options: "Options", details: "Technical details",
  looking: "Looking for models that suit your computer…", none: "No suggestion for this yet.", more: "Something else",
  moreHelp: "Search thousands of models, or use a file you already have.", lowQuality: "A squeezed version, so answers are weaker.",
  engineMissing: "The first download also installs llama.cpp, the small free program that runs models.",
};
export type LocalCopy = typeof en;
const ro: LocalCopy = {
  lang: "ro",
  title: "Un AI doar al tău", intro: "Stă pe acest calculator. E gratuit, merge fără internet și nimic din ce scrii nu pleacă de aici.",
  what: "Pentru ce îl vrei?",
  tasks: {everyday: "Conversații și scris", coding: "Scris cod", longDocuments: "Documente lungi", vision: "Imagini"},
  best: "Cel mai potrivit aici", by: (maker) => `de la ${maker}`,
  speed: "Viteză", smart: "Pricepere",
  speeds: ["Nu va merge bine", "Încet", "Mediu", "Rapid"], smarts: ["", "De bază", "Bun", "Puternic"],
  get: (size) => `Descarcă ${size} GB`, sees: "Vede imagini (1 GB în plus)", have: "E pe calculatorul tău", tests: "Teste pentru ceilalți asistenți",
  memory: {
    title: "Memoria calculatorului tău", unit: (gb) => `Fiecare pătrat înseamnă ${gb} GB.`,
    fast: "Placa video: rapid", slow: "Memoria obișnuită: mai lent", used: (gb) => `Ocupă ${gb} GB cât lucrează`,
    fits: "Încape pe placa video.", spills: "Nu încape pe placa video, așa că o parte merge mai încet.", cpu: "Merge fără placa video, deci încet.", big: "Prea mare pentru acest calculator.",
  },
  noDisk: (free) => `Pe disc mai sunt doar ${free} GB liberi.`,
  steps: {engine: "Pregătire", download: "Descărcare", ready: "Gata"},
  progress: (done, total) => `${done} din ${total} GB`, starting: "Pornește descărcarea…", left: (time) => `încă aproximativ ${time}`,
  minutes: (n) => (n <= 1 ? "un minut" : `${n}${n >= 20 ? " de" : ""} minute`), hours: (h, m) => `${h} h ${m} min`,
  keep: "Poți folosi Vatra în timp ce se descarcă.", stop: "Oprește", finished: (name) => `${name} e gata.`, talk: "Începe o conversație",
  yours: "Pe calculatorul tău", working: "Lucrează acum", options: "Opțiuni", details: "Detalii tehnice",
  looking: "Căutăm modele potrivite pentru calculatorul tău…", none: "Încă nu avem o sugestie pentru asta.", more: "Altceva",
  moreHelp: "Caută printre mii de modele sau folosește un fișier pe care îl ai deja.", lowQuality: "O versiune comprimată mult, deci răspunsurile sunt mai slabe.",
  engineMissing: "Prima descărcare instalează și llama.cpp, micul program gratuit care rulează modelele.",
};
export const useLocalCopy = (): LocalCopy => (usePreferences((state) => state.preferences.language) === "ro" ? ro : en);
