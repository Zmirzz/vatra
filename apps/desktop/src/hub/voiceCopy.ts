import {usePreferences} from "../settings/preferences";

const en = {
  name: "Voice control", on: "On", starting: "Starting…", installing: "Setting up…",
  turnOn: "Turn on", turnOff: "Turn off", options: "Voice control options", close: "Close", cancel: "Cancel",
  intro: "Say what you want done, and it clicks and types for you in the programs you have open. A small bar at the top of the screen shows what it hears and does.",
  know: "Before you set it up",
  facts: [
    "It listens while the microphone on the bar is on, and it understands English only.",
    "To know where to click, it sends what is in the window in front, sometimes as a picture, to the AI you choose.",
    "It asks before steps such as sending, deleting or paying, but it can miss some. Stay nearby. Esc stops it.",
    "A text record of what you said and what it did stays on this computer.",
  ],
  size: "Setup downloads about 900 MB, and the voices when you first turn it on. It is made with ZeroDive, a free open-source program.",
  setUp: "Set up", hide: "Hide", settingUp: "Setting up voice control. This can take a few minutes.",
  chooseAi: "AI that does the work", local: "on this computer",
  model: "Model", modelHelp: "Pick from the list or type any model this service has. Fast, inexpensive ones work best.",
  suggestedHelp: "Recommended: made for quick steps like these. A cent pays for more than a hundred commands. It needs some credit in your account.", useSuggested: "Use the recommended model",
  suggest: (name: string) => `Free and private: ${name}`, suggestHelp: "The best local model we tested for this that is quick here. What is on your screen isn't sent anywhere, but it makes many more mistakes than an online AI.",
  get: (size: string) => `Download ${size} GB`,
  localNote: "Private and free, but it often misunderstands and does the wrong thing. An online AI is much more reliable for this.",
  noAi: "Voice control needs an AI with an access key, or a model on this computer. Claude and ChatGPT subscriptions can't be used for this.",
  addAi: "Add an AI",
  isOn: "Voice control is on. Speak, or type in the bar at the top of the screen. Ctrl+Alt+G turns the microphone on and off.",
  remove: "Delete voice control", removeSure: "Press again to delete", removeHelp: "Deletes the program and its record of what you said.", removed: "Voice control was deleted.",
};
export type VoiceCopy = typeof en;

const ro: VoiceCopy = {
  name: "Control prin voce", on: "Pornit", starting: "Pornește…", installing: "Se pregătește…",
  turnOn: "Pornește", turnOff: "Oprește", options: "Opțiuni pentru controlul prin voce", close: "Închide", cancel: "Anulează",
  intro: "Spui ce vrei să facă, iar el dă clic și scrie în locul tău în programele deschise. O bară mică din partea de sus a ecranului arată ce aude și ce face.",
  know: "Înainte să-l pregătești",
  facts: [
    "Ascultă cât timp microfonul de pe bară este pornit și înțelege doar engleza.",
    "Ca să știe unde să apese, trimite ce se află în fereastra din față, uneori ca imagine, către AI-ul ales de tine.",
    "Întreabă înainte de pași precum trimiterea, ștergerea sau plata, dar îi pot scăpa unii. Rămâi prin preajmă. Esc îl oprește.",
    "Pe acest calculator rămâne un text cu ce ai spus și ce a făcut.",
  ],
  size: "Pregătirea descarcă aproximativ 900 MB, iar vocile la prima pornire. Este făcut cu ZeroDive, un program gratuit cu sursă deschisă.",
  setUp: "Pregătește", hide: "Ascunde", settingUp: "Se pregătește controlul prin voce. Poate dura câteva minute.",
  chooseAi: "AI-ul care face treaba", local: "pe acest calculator",
  model: "Model", modelHelp: "Alege din listă sau scrie orice model al acestui serviciu. Cele rapide și ieftine merg cel mai bine.",
  suggestedHelp: "Recomandat: făcut pentru pași rapizi ca aceștia. Un cent ajunge pentru peste o sută de comenzi. Ai nevoie de puțin credit în cont.", useSuggested: "Folosește modelul recomandat",
  suggest: (name) => `Gratuit și privat: ${name}`, suggestHelp: "Cel mai bun model local testat de noi pentru asta, rapid aici. Ce ai pe ecran nu este trimis nicăieri, dar greșește mult mai des decât un AI online.",
  get: (size) => `Descarcă ${size} GB`,
  localNote: "Privat și gratuit, dar deseori înțelege greșit și face altceva. Un AI online este mult mai de încredere aici.",
  noAi: "Controlul prin voce are nevoie de un AI cu cheie de acces sau de un model pe acest calculator. Abonamentele Claude și ChatGPT nu pot fi folosite aici.",
  addAi: "Adaugă un AI",
  isOn: "Controlul prin voce este pornit. Vorbește sau scrie în bara din partea de sus a ecranului. Ctrl+Alt+G pornește și oprește microfonul.",
  remove: "Șterge controlul prin voce", removeSure: "Apasă din nou ca să ștergi", removeHelp: "Șterge programul și textul cu ce ai spus.", removed: "Controlul prin voce a fost șters.",
};

export const useVoiceCopy = (): VoiceCopy => (usePreferences((state) => state.preferences.language) === "ro" ? ro : en);
