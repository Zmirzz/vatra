import {usePreferences} from "../settings/preferences";

const en = {
  name: "Voice control", on: "On", starting: "Starting…", installing: "Setting up…",
  turnOn: "Turn on", turnOff: "Turn off", options: "Voice control options", close: "Close", cancel: "Cancel",
  intro: "Say what you want done, and Vatra presses the buttons and types for you in the program in front of you.",
  who: "Who decides what to press?",
  here: "This computer", hereHelp: "Private: nothing leaves your computer. It works without internet.",
  hereMissing: "Needs an NVIDIA graphics card with 8 GB of memory.",
  online: "An online AI", onlineHelp: "Works on any computer. The words on your screen and what you said go to the AI you choose.",
  onlineMissing: "Add an AI with an access key first. Claude and ChatGPT subscriptions don't work here yet.",
  download: (size: string) => `${size} GB download`, ready: "Ready",
  know: "Good to know",
  facts: [
    "It listens while the microphone on its bar is on. Your voice is turned into words on this computer, and nothing is kept.",
    "It understands English for now.",
    "It asks before it sends, buys or deletes anything, but it can press the wrong thing. Stay nearby. Esc stops it.",
  ],
  setUp: "Set up", hide: "Hide", stopDownload: "Stop", settingUp: "Setting up voice control. You can keep using Vatra.",
  progress: (done: string, total: string) => `${done} of ${total} GB`, unpacking: "Almost ready…",
  ai: "AI", model: "Model", modelHelp: "Pick from the list or type any model this service has. Fast, inexpensive ones work best.",
  suggestedHelp: "Recommended: fast, and a cent pays for more than a hundred commands. It needs some credit in your account.", useSuggested: "Use the recommended model",
  addAi: "Add an AI",
  isOn: "Voice control is on. Speak, and watch the bar at the top of the screen. Ctrl+Alt+G turns the microphone on and off.",
  remove: "Delete voice control", removeSure: "Press again to delete", removed: "Voice control was deleted.",
  bar: {
    listening: "Listening", idle: "The microphone is off", hint: "Try “open YouTube.com” or “scroll down”", speaking: "I hear you…", working: "One moment…",
    micOn: "Turn the microphone on", micOff: "Turn the microphone off", close: "Turn voice control off", yes: "Yes", no: "No",
    pressed: (name: string) => `Pressed ${name}`, opened: (name: string) => `Opened ${name}`, shown: (name: string) => `Here it is: ${name}`,
    confirm: (name: string) => `Press “${name}”?`, nothingChanged: (name: string) => `I pressed ${name}, but I see no change`,
    typed: "Typed", done: "Done", notHere: "I can't see that on this screen", unsure: "I'm not sure what you mean. Say it another way?", sayWhatToType: "Say “type” and then the words", stopped: "Stopped",
  },
};
export type VoiceCopy = typeof en;

const ro: VoiceCopy = {
  name: "Control prin voce", on: "Pornit", starting: "Pornește…", installing: "Se pregătește…",
  turnOn: "Pornește", turnOff: "Oprește", options: "Opțiuni pentru controlul prin voce", close: "Închide", cancel: "Anulează",
  intro: "Spui ce vrei să facă, iar Vatra apasă butoanele și scrie în locul tău în programul din fața ta.",
  who: "Cine hotărăște ce să apese?",
  here: "Acest calculator", hereHelp: "Privat: nimic nu pleacă de pe calculatorul tău. Merge și fără internet.",
  hereMissing: "Are nevoie de o placă video NVIDIA cu 8 GB de memorie.",
  online: "Un AI online", onlineHelp: "Merge pe orice calculator. Cuvintele de pe ecran și ce ai spus ajung la AI-ul ales de tine.",
  onlineMissing: "Adaugă întâi un AI cu cheie de acces. Abonamentele Claude și ChatGPT nu merg încă aici.",
  download: (size) => `Descărcare de ${size} GB`, ready: "Pregătit",
  know: "Bine de știut",
  facts: [
    "Ascultă cât timp microfonul de pe bară este pornit. Vocea ta devine text pe acest calculator și nu se păstrează nimic.",
    "Deocamdată înțelege doar engleza.",
    "Întreabă înainte să trimită, să cumpere sau să șteargă ceva, dar poate apăsa greșit. Rămâi prin preajmă. Esc îl oprește.",
  ],
  setUp: "Pregătește", hide: "Ascunde", stopDownload: "Oprește", settingUp: "Se pregătește controlul prin voce. Poți folosi Vatra în continuare.",
  progress: (done, total) => `${done} din ${total} GB`, unpacking: "Aproape gata…",
  ai: "AI", model: "Model", modelHelp: "Alege din listă sau scrie orice model al acestui serviciu. Cele rapide și ieftine merg cel mai bine.",
  suggestedHelp: "Recomandat: rapid, iar un cent ajunge pentru peste o sută de comenzi. Ai nevoie de puțin credit în cont.", useSuggested: "Folosește modelul recomandat",
  addAi: "Adaugă un AI",
  isOn: "Controlul prin voce este pornit. Vorbește și urmărește bara din partea de sus a ecranului. Ctrl+Alt+G pornește și oprește microfonul.",
  remove: "Șterge controlul prin voce", removeSure: "Apasă din nou ca să ștergi", removed: "Controlul prin voce a fost șters.",
  bar: {
    listening: "Ascult", idle: "Microfonul este oprit", hint: "Încearcă „open YouTube.com” sau „scroll down”", speaking: "Te aud…", working: "O clipă…",
    micOn: "Pornește microfonul", micOff: "Oprește microfonul", close: "Oprește controlul prin voce", yes: "Da", no: "Nu",
    pressed: (name) => `Am apăsat ${name}`, opened: (name) => `Am deschis ${name}`, shown: (name) => `Uite aici: ${name}`,
    confirm: (name) => `Apăs „${name}”?`, nothingChanged: (name) => `Am apăsat ${name}, dar nu văd nicio schimbare`,
    typed: "Am scris", done: "Gata", notHere: "Nu văd asta pe ecran", unsure: "Nu sunt sigur ce vrei. Spune altfel?", sayWhatToType: "Spune „type” și apoi cuvintele", stopped: "M-am oprit",
  },
};

export const useVoiceCopy = (): VoiceCopy => (usePreferences((state) => state.preferences.language) === "ro" ? ro : en);
