/** Server details of the common mail services, so a person types only their address and password. */
type MailServer = {name: string; imap_host: string; imap_port: number; imap_security: string; smtp_host: string; smtp_port: number; smtp_security: string};

const server = (name: string, imap: string, smtp: string, smtpPort = 465, smtpSecurity = "tls"): MailServer =>
  ({name, imap_host: imap, imap_port: 993, imap_security: "tls", smtp_host: smtp, smtp_port: smtpPort, smtp_security: smtpSecurity});

const GMAIL = server("Gmail", "imap.gmail.com", "smtp.gmail.com");
const OUTLOOK = server("Outlook", "outlook.office365.com", "smtp-mail.outlook.com", 587, "starttls");
const YAHOO = server("Yahoo", "imap.mail.yahoo.com", "smtp.mail.yahoo.com");
const ICLOUD = server("iCloud", "imap.mail.me.com", "smtp.mail.me.com", 587, "starttls");

const BY_DOMAIN: Record<string, MailServer> = {
  "gmail.com": GMAIL, "googlemail.com": GMAIL,
  "outlook.com": OUTLOOK, "hotmail.com": OUTLOOK, "live.com": OUTLOOK, "msn.com": OUTLOOK,
  "yahoo.com": YAHOO, "yahoo.ro": YAHOO, "yahoo.co.uk": YAHOO, "ymail.com": YAHOO,
  "icloud.com": ICLOUD, "me.com": ICLOUD, "mac.com": ICLOUD,
  "fastmail.com": server("Fastmail", "imap.fastmail.com", "smtp.fastmail.com"),
};

export function mailServerFor(address: string): MailServer | null {
  const domain = address.trim().toLowerCase().split("@")[1] ?? "";
  return BY_DOMAIN[domain] ?? null;
}
