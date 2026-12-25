import {usePreferences} from "../settings/preferences";

/** The words of the frame around the pages: navigation, the start screen, setup and the settings sections. */
const en = {
  nav: {conversations: "Conversations", agenda: "Agenda", email: "Email", documents: "Documents"},
  agenda: {calendar: "Calendar", tasks: "Tasks", schedule: "Automatic tasks"},
  home: {
    ask: "Ask", research: "Research a topic", researchHelp: "Reads several sources and writes a report with links",
    compare: "Compare answers", compareHelp: "The same question, answered by two or more models",
    try: "Try one of these",
    ideas: [
      {title: "Plan my week", prompt: "Help me plan my week. Ask me what I have to do and when I'm free, then suggest a schedule."},
      {title: "Write an email", prompt: "Help me write an email. Ask me who it's for and what I want to say."},
      {title: "Explain something simply", prompt: "Explain this in simple words, with an example: "},
      {title: "Summarize a text", prompt: "Summarize this text in a few clear points:\n\n"},
    ],
  },
  back: "Back to conversations", backToApp: "Back",
  startHere: "Start",
  settings: {
    general: "General", assistants: "AI assistants", accounts: "Accounts", tools: "Tools", memory: "Memory", import: "Import", status: "Status",
    mine: "Connected", local: "On this computer", limits: "Limits", more: "Find more",
    recommended: "Recommended", all: "All tools", installed: "Installed", skills: "Skills", otherApps: "From other apps",
    found: "Results",
  },
  restart: {
    applying: "Applying the change…", ready: "Ready. You can use it now.",
    busy: "A research or a download is still working. Applying the change stops it.",
  },
  setup: {
    title: "Let's set Vatra up", choose: "How do you want to use the AI?", chooseHelp: "You can change this at any time, or use several.",
    account: "With my Claude or ChatGPT account", accountHelp: "Uses the subscription you already pay for.",
    local: "Free, on this computer", localHelp: "Nothing leaves your computer. It needs one download.",
    key: "With an access key", keyHelp: "For OpenRouter, OpenAI and other services.",
    recommended: "Found on your computer",
    prepare: "Before the first download, Vatra installs a small program that runs models.",
    waiting: "Getting your assistant ready…",
    bring: "Bring your things along", ready: "You're ready", readyHelp: "Ask your first question. Everything else can wait.",
  },
  email: {
    refresh: "Refresh", other: "Server details", foundFor: (name: string) => `Settings for ${name} are filled in.`,
    appPassword: "Use an app password, made in your account's security page. Your normal password usually won't work.",
    connect: "Connect my email", checking: "Checking the connection…", savedButFailed: (why: string) => `The account was saved, but the connection failed: ${why}`,
    missing: (names: string) => `Fill in: ${names}`,
  },
  confirmRemove: (name: string) => `Remove ${name}?`,
  dateOrder: "The end must be after the start.", needTitle: "Give the event a title.", needTask: "Fill in the name and what should be done.",
  stopWaiting: "Stop waiting", signInExpired: "The sign-in took too long. Try again.",
  contextFull: "This conversation is almost full. Start a new one if the answers get worse.",
};
export type ShellCopy = typeof en;

const ro: ShellCopy = {
  nav: {conversations: "Conversații", agenda: "Agendă", email: "Email", documents: "Documente"},
  agenda: {calendar: "Calendar", tasks: "Sarcini", schedule: "Sarcini automate"},
  home: {
    ask: "Întreabă", research: "Cercetează un subiect", researchHelp: "Citește mai multe surse și scrie un raport cu linkuri",
    compare: "Compară răspunsuri", compareHelp: "Aceeași întrebare, la două sau mai multe modele",
    try: "Încearcă una dintre acestea",
    ideas: [
      {title: "Planifică-mi săptămâna", prompt: "Ajută-mă să-mi planific săptămâna. Întreabă-mă ce am de făcut și când sunt liber, apoi propune un program."},
      {title: "Scrie un email", prompt: "Ajută-mă să scriu un email. Întreabă-mă cui îi scriu și ce vreau să spun."},
      {title: "Explică-mi pe înțeles", prompt: "Explică-mi pe înțeles, cu un exemplu: "},
      {title: "Rezumă un text", prompt: "Rezumă textul acesta în câteva idei clare:\n\n"},
    ],
  },
  back: "Înapoi la conversații", backToApp: "Înapoi",
  startHere: "Începe",
  settings: {
    general: "General", assistants: "Asistenți AI", accounts: "Conturi", tools: "Unelte", memory: "Memorie", import: "Import", status: "Stare",
    mine: "Conectați", local: "Pe acest calculator", limits: "Limite", more: "Găsește alții",
    recommended: "Recomandate", all: "Toate uneltele", installed: "Instalate", skills: "Abilități", otherApps: "Din alte aplicații",
    found: "Rezultate",
  },
  restart: {
    applying: "Se aplică schimbarea…", ready: "Gata. Poți să-l folosești.",
    busy: "O cercetare sau o descărcare este în curs. Aplicarea schimbării o oprește.",
  },
  setup: {
    title: "Hai să pregătim Vatra", choose: "Cum vrei să folosești AI-ul?", chooseHelp: "Poți schimba oricând sau poți folosi mai multe.",
    account: "Cu contul meu Claude sau ChatGPT", accountHelp: "Folosește abonamentul pe care îl plătești deja.",
    local: "Gratuit, pe acest calculator", localHelp: "Nimic nu pleacă de pe calculatorul tău. Cere o descărcare.",
    key: "Cu o cheie de acces", keyHelp: "Pentru OpenRouter, OpenAI și alte servicii.",
    recommended: "Găsit pe calculatorul tău",
    prepare: "Înainte de prima descărcare, Vatra instalează un mic program care rulează modelele.",
    waiting: "Se pregătește asistentul…",
    bring: "Adu-ți lucrurile", ready: "Ești gata", readyHelp: "Pune prima întrebare. Restul poate aștepta.",
  },
  email: {
    refresh: "Reîncarcă", other: "Detalii despre server", foundFor: (name) => `Setările pentru ${name} sunt completate.`,
    appPassword: "Folosește o parolă de aplicație, creată în pagina de securitate a contului. Parola obișnuită de regulă nu merge.",
    connect: "Conectează-mi emailul", checking: "Se verifică conexiunea…", savedButFailed: (why) => `Contul a fost salvat, dar conexiunea a eșuat: ${why}`,
    missing: (names) => `Completează: ${names}`,
  },
  confirmRemove: (name) => `Elimini ${name}?`,
  dateOrder: "Sfârșitul trebuie să fie după început.", needTitle: "Dă un titlu evenimentului.", needTask: "Completează numele și ce trebuie făcut.",
  stopWaiting: "Nu mai aștepta", signInExpired: "Conectarea a durat prea mult. Încearcă din nou.",
  contextFull: "Conversația e aproape plină. Începe una nouă dacă răspunsurile devin mai slabe.",
};

export const shellCopy = (): ShellCopy => (usePreferences.getState().preferences.language === "ro" ? ro : en);
export const useShell = (): ShellCopy => (usePreferences((state) => state.preferences.language) === "ro" ? ro : en);
