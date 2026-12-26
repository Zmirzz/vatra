//! Texts that already exist: a poem, a speech, a recipe, an article. The web finds them, whatever they are, and the
//! decision model picks the right page and where the text begins and ends. The words themselves are copied, never
//! made up.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use serde_json::{Value, json};
use vatra_engine::{Fetcher, SearchChain, SearchHit};

use super::brain::{Brain, Options};

/// How far from the top and from the bottom of a page a text may begin and end.
const LINES: usize = 96;
/// Lines compared at once.
const ROUND: usize = 32;
/// Pages tried before giving up. Some refuse to be read by a program.
const PAGES: usize = 4;

/// The pages that may have the text, best first. `heard` is the request, as it was written down each time it was
/// listened to, and `languages` are the codes of the languages this person uses.
pub async fn find(brain: &Brain, web: &SearchChain, heard: &[String], languages: &[&str]) -> Result<Vec<SearchHit>, String> {
    let mut hits: Vec<SearchHit> = Vec::new();
    let mut add = |found: Vec<SearchHit>| {
        for hit in found {
            if !hits.iter().any(|known| known.url == hit.url) {
                hits.push(hit);
            }
        }
    };
    let library = Library::new();
    // First by the author, which finds even a title that was heard badly.
    let mut sure = false;
    for language in languages.iter().copied().chain(["en"]) {
        for words in if language == "en" { &heard[..1] } else { heard } {
            let works = library.works(language, &bare(words)).await;
            sure |= works.iter().any(|(_, fits)| *fits >= 0.62);
            add(works.into_iter().map(|(hit, _)| hit).collect());
            if sure {
                break;
            }
        }
        if sure {
            break;
        }
    }
    if !sure {
        for language in ["en"].into_iter().chain(languages.iter().copied()) {
            add(library.pages(language, "wikisource", &bare(&heard[0])).await);
            add(library.pages(language, "wikipedia", &bare(&heard[0])).await);
        }
    }
    // The open web has everything else, when it answers.
    add(web.search(&format!("{} full text", bare(&heard[0])), "").await.hits.into_iter().take(9).collect());
    if hits.is_empty() {
        return if library.busy.load(Ordering::Relaxed) { Err("The online library is busy. Try again in a minute.".into()) } else { Ok(hits) };
    }
    let mut options: Options = hits.iter().enumerate().map(|(n, hit)| (format!("p{n}"), format!("{} ({}): {}", hit.title, host(&hit.url), hit.description.chars().take(140).collect::<String>()))).collect();
    options.push(("none".into(), "None of these pages has it".into()));
    let ranked = brain.pick("The person wants an existing text put into a document. The words were written down by a speech model, so names may be badly misheard. Which page has the whole text itself, not an analysis, a video or a shop?", json!({ "the_person_said": heard }), &options).await?;
    #[cfg(test)]
    println!("   {} pages, {:?}", hits.len(), ranked.iter().take(3).map(|(id, sure)| (options.iter().find(|(other, _)| other == id).map(|(_, what)| what.chars().take(50).collect::<String>()), (sure * 100.0).round())).collect::<Vec<_>>());
    let mut order: Vec<SearchHit> = Vec::new();
    // Each page is still checked after it was read, so a doubtful one may be tried. Only a clear "none" ends it here.
    let hopeless = ranked.first().is_some_and(|(id, sure)| id == "none" && *sure > 0.9);
    for (id, _) in ranked.iter().filter(|(id, _)| id != "none" && !hopeless).take(PAGES) {
        if let Some(hit) = id.strip_prefix('p').and_then(|n| n.parse::<usize>().ok()).and_then(|n| hits.get(n)) {
            order.push(hit.clone());
        }
    }
    Ok(order)
}

/// The libraries of Wikimedia, which are open to programs: texts of every author, articles and recipes.
struct Library {
    http: reqwest::Client,
    /// It asked for patience, so finding nothing doesn't mean that there is nothing.
    busy: AtomicBool,
}

impl Library {
    fn new() -> Library {
        Library { http: reqwest::Client::builder().timeout(Duration::from_secs(12)).user_agent(concat!("Vatra/", env!("CARGO_PKG_VERSION"))).build().unwrap_or_default(), busy: AtomicBool::new(false) }
    }

    /// Nothing when the library doesn't answer: the others still may.
    async fn ask(&self, language: &str, site: &str, query: &[(&str, &str)]) -> Value {
        let Ok(mut url) = url::Url::parse(&format!("https://{language}.{site}.org/w/api.php")) else { return Value::Null };
        url.query_pairs_mut().extend_pairs([("format", "json"), ("redirects", "1")]).extend_pairs(query);
        for wait in [0, 1500] {
            tokio::time::sleep(Duration::from_millis(wait)).await;
            let Ok(reply) = self.http.get(url.clone()).send().await else { return Value::Null };
            // The library asks for patience when many questions come at once.
            if reply.status().as_u16() != 429 {
                return reply.json().await.unwrap_or(Value::Null);
            }
        }
        self.busy.store(true, Ordering::Relaxed);
        Value::Null
    }

    fn hit(language: &str, site: &str, title: &str, description: &str) -> Option<SearchHit> {
        let mut url = url::Url::parse(&format!("https://{language}.{site}.org/wiki/")).ok()?;
        url.path_segments_mut().ok()?.pop_if_empty().push(&title.replace(' ', "_"));
        Some(SearchHit { title: title.to_string(), url: url.into(), description: description.to_string() })
    }

    /// The language, the library and the title behind one of its addresses.
    fn page_of(address: &str) -> Option<(String, String, String)> {
        let url = url::Url::parse(address).ok()?;
        let (language, rest) = url.host_str()?.split_once('.')?;
        let site = rest.strip_suffix(".org").filter(|site| matches!(*site, "wikisource" | "wikipedia" | "wikibooks"))?;
        let title = url.query_pairs().next().is_none().then(|| url.path().strip_prefix("/wiki/")).flatten()?;
        let title = percent_decoded(title);
        Some((language.to_string(), site.to_string(), title))
    }

    /// What a page says, without the menus, licences and notes that the library marks as such.
    async fn content(&self, language: &str, site: &str, title: &str) -> Result<String, String> {
        let page = self.ask(language, site, &[("action", "parse"), ("prop", "text"), ("disableeditsection", "1"), ("disabletoc", "1"), ("page", title)]).await;
        let html = page["parse"]["text"]["*"].as_str().ok_or("The library doesn't answer right now.")?;
        html2text::from_read(without_extras(html).as_bytes(), 120).map_err(|error| error.to_string())
    }

    /// Finds an author whose name sounds like some of the words, and then the work of theirs that sounds like the rest.
    async fn works(&self, language: &str, words: &str) -> Vec<(SearchHit, f64)> {
        const AUTHORS: &str = "102";
        let plain = plain(words);
        // "~" also finds names that are a letter or two off.
        let query = plain.split(' ').filter(|word| word.chars().count() >= 4).map(|word| format!("{word}~")).collect::<Vec<_>>().join(" OR ");
        if query.is_empty() {
            return Vec::new();
        }
        let found = self.ask(language, "wikisource", &[("action", "query"), ("list", "search"), ("srnamespace", AUTHORS), ("srlimit", "12"), ("srsearch", &query)]).await;
        let authors = found["query"]["search"].as_array().into_iter().flatten().filter_map(|page| page["title"].as_str());
        // The last name has to be there. A first name alone fits too many.
        let author = authors.map(|page| (page, page.rsplit_once(':').map_or(page, |(_, name)| name))).map(|(page, name)| (page, name, plain.split(' ').map(|word| alike(word, &super::texts::plain(name.rsplit(' ').next().unwrap_or(name)))).fold(0.0, f64::max))).max_by(|a, b| a.2.total_cmp(&b.2));
        let Some((page, name, _)) = author.filter(|(_, _, sure)| *sure >= 0.7) else { return Vec::new() };
        let links = self.ask(language, "wikisource", &[("action", "parse"), ("prop", "links"), ("page", page)]).await;
        let titles: Vec<&str> = links["parse"]["links"].as_array().into_iter().flatten().filter(|link| link["ns"] == 0 && link.get("exists").is_some()).filter_map(|link| link["*"].as_str()).collect();
        let names: Vec<String> = super::texts::plain(name).split(' ').map(String::from).collect();
        let said = without_author(&plain, &names);
        let mut ranked: Vec<(&str, f64)> = titles.iter().map(|title| (*title, title_fits(&said, title))).filter(|(_, sure)| *sure >= 0.5).collect();
        ranked.sort_by(|a, b| b.1.total_cmp(&a.1));
        ranked.into_iter().take(3).filter_map(|(title, fits)| Some((Self::hit(language, "wikisource", title, &format!("The whole work by {name}. Its title sounds like the words that were said."))?, fits))).collect()
    }

    async fn pages(&self, language: &str, site: &str, words: &str) -> Vec<SearchHit> {
        let found = self.ask(language, site, &[("action", "query"), ("list", "search"), ("srlimit", "4"), ("srsearch", words)]).await;
        let what = match site {
            "wikisource" => "The text itself, word for word, in the library Wikisource.",
            "wikipedia" => "An encyclopedia article about it.",
            _ => "A page of an open textbook, such as a cookbook.",
        };
        found["query"]["search"].as_array().into_iter().flatten().filter_map(|page| Self::hit(language, site, page["title"].as_str()?, what)).collect()
    }
}

fn percent_decoded(text: &str) -> String {
    // A query decodes the same way, except for "+", which stands for itself in a path.
    url::form_urlencoded::parse(format!("t={}", text.replace('+', "%2B")).as_bytes()).next().map(|(_, value)| value.into_owned()).unwrap_or_default()
}

/// Leaves out the parts of a wiki page that are not its text, with everything inside them.
fn without_extras(html: &str) -> String {
    const EXTRAS: [&str; 16] = ["navbox", "noprint", "noexport", "licen", "reference", "reflist", "mw-editsection", "metadata", "sistersite", "plainsister", "hatnote", "header", "footer", "catlinks", "infobox", "navbar"];
    let mut out = String::with_capacity(html.len());
    let mut rest = html;
    while let Some(at) = rest.find('<') {
        out.push_str(&rest[..at]);
        rest = &rest[at..];
        let Some(end) = rest.find('>') else { break };
        let tag = &rest[1..end];
        let name: String = tag.chars().take_while(char::is_ascii_alphanumeric).collect::<String>().to_lowercase();
        let class = tag.split_once("class=\"").and_then(|(_, rest)| rest.split('"').next()).unwrap_or_default().to_lowercase();
        let extra = matches!(name.as_str(), "style" | "script") || (matches!(name.as_str(), "div" | "table" | "ul" | "ol" | "span" | "sup") && EXTRAS.iter().any(|word| class.contains(word)));
        if !extra || tag.ends_with('/') {
            out.push_str(&rest[..=end]);
            rest = &rest[end + 1..];
            continue;
        }
        // On to the end of this element, past others of its kind inside it.
        let (open, close) = (format!("<{name}"), format!("</{name}"));
        let mut depth = 1;
        rest = &rest[end + 1..];
        while depth > 0 {
            let Some(down) = rest.find(&close) else {
                rest = "";
                break;
            };
            match rest.find(&open).filter(|up| *up < down) {
                Some(up) => {
                    depth += 1;
                    rest = &rest[up + open.len()..];
                }
                None => {
                    depth -= 1;
                    rest = &rest[down + close.len()..];
                }
            }
        }
        rest = rest.find('>').map_or("", |end| &rest[end + 1..]);
    }
    out.push_str(rest);
    out
}

/// Lower case letters without accents, so "Luceafărul" and "luceafarul" are the same.
fn plain(text: &str) -> String {
    let lower = text.to_lowercase();
    let folded = lower.chars().map(|c| match c {
        'ă' | 'â' | 'á' | 'à' | 'ä' | 'ā' | 'ã' | 'å' | 'ą' => 'a',
        'î' | 'í' | 'ï' | 'ì' | 'ı' => 'i',
        'ș' | 'ş' | 'ś' | 'š' => 's',
        'ț' | 'ţ' | 'ť' => 't',
        'é' | 'è' | 'ê' | 'ĕ' | 'ë' | 'ę' | 'ě' => 'e',
        'ó' | 'ö' | 'ô' | 'ò' | 'õ' | 'ø' | 'ő' => 'o',
        'ú' | 'ü' | 'û' | 'ù' | 'ů' | 'ű' => 'u',
        'ç' | 'ć' | 'č' => 'c',
        'ñ' | 'ń' | 'ň' => 'n',
        'ł' => 'l',
        'ř' => 'r',
        'ý' => 'y',
        'ž' | 'ź' | 'ż' => 'z',
        'ğ' => 'g',
        c if c.is_alphanumeric() => c,
        _ => ' ',
    });
    folded.collect::<String>().split_whitespace().collect::<Vec<_>>().join(" ")
}

/// From 0 to 1: how much of two words is the same, given how many letters must change.
fn alike(a: &str, b: &str) -> f64 {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let most = a.len().max(b.len());
    if most == 0 {
        return 0.0;
    }
    let mut row: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.iter().enumerate() {
        let mut corner = row[0];
        row[0] = i + 1;
        for (j, y) in b.iter().enumerate() {
            let next = (row[j] + 1).min(row[j + 1] + 1).min(corner + usize::from(x != y));
            corner = std::mem::replace(&mut row[j + 1], next);
        }
    }
    1.0 - row[b.len()] as f64 / most as f64
}

/// The words of the title: what stands before the author's name, without "by" in any language.
fn without_author(words: &str, names: &[String]) -> String {
    let words: Vec<&str> = words.split(' ').collect();
    let named = |word: &str| names.iter().any(|name| name.len() >= 3 && alike(word, name) >= 0.6);
    let end = words.iter().position(|word| named(word)).unwrap_or(words.len());
    let mut title = &words[..end];
    while let [before @ .., last] = title {
        if before.is_empty() || !matches!(*last, "by" | "de" | "of" | "from" | "von" | "par" | "di" | "por" | "van") {
            break;
        }
        title = before;
    }
    title.join(" ")
}

/// How well a title fits. The last word said may be a misheard "by", so it may be missing.
fn title_fits(said: &str, title: &str) -> f64 {
    let name = plain(title.split(" (").next().unwrap_or(title).rsplit('/').next().unwrap_or(title));
    let shorter = said.rsplit_once(' ').map_or("", |(before, _)| before);
    alike(said, &name).max(alike(shorter, &name))
}

/// The text on a page, without the menus and notes around it.
pub async fn read(brain: &Brain, heard: &[String], hit: &SearchHit) -> Result<String, String> {
    let page = match Library::page_of(&hit.url) {
        Some((language, site, title)) => Library::new().content(&language, &site, &title).await?,
        None => Fetcher::for_research().fetch_text(&hit.url).await?,
    };
    let lines = clean(&page);
    let filled: Vec<usize> = (0..lines.len()).filter(|n| !lines[*n].is_empty()).collect();
    if filled.len() < 3 {
        return Err("This page has no text to read.".into());
    }
    let choose = async |question: &str, among: &[usize]| -> Result<usize, String> {
        let mut among = among.to_vec();
        // The best few of each part meet in a last round, since a question holds only so many words.
        loop {
            let last = among.len() <= ROUND;
            let mut best = Vec::new();
            for part in among.chunks(ROUND) {
                let options: Options = part.iter().map(|n| (format!("l{n}"), lines[*n].chars().take(60).collect())).collect();
                let ranked = brain.pick(question, json!({ "the_person_asked_for": heard, "page": hit.title }), &options).await?;
                best.extend(ranked.iter().take(3).filter_map(|(id, _)| id.strip_prefix('l')?.parse::<usize>().ok()));
            }
            if last {
                return best.first().copied().ok_or_else(|| "This page couldn't be read.".to_string());
            }
            best.sort_unstable();
            among = best;
        }
    };
    let start = choose("These are the lines of a web page. Which one is the first line of the text itself, after the menus, the title and the notes about it?", &filled[..filled.len().min(LINES)]).await?;
    let after: Vec<usize> = filled.iter().copied().filter(|n| *n > start).collect();
    if after.is_empty() {
        return Err("This page has no text to read.".into());
    }
    // A library's page is only its text by now. Losing the last verses would be worse than keeping a line too many.
    let whole = Library::page_of(&hit.url).is_some();
    let end = if whole { after[after.len() - 1] } else { choose("These are the last lines of a web page. Which one is the last line of the text itself, before links, notes, comments and menus?", &after[after.len().saturating_sub(LINES)..]).await? };
    let mut text = lines[start..=end.max(start)].to_vec();
    // "Back to the top" and the arrows to other pages.
    text.retain(|line| !line.starts_with(['▲', '△', '↑', '←', '→', '↓', '«', '»']) || line.chars().count() > 60);
    text.dedup_by(|a, b| a.is_empty() && b.is_empty());
    let text = text.join("\n").trim().to_string();
    if text.chars().count() < 80 {
        return Err("Only a few words of it are on this page.".into());
    }
    // A list of editions or a page about the text looks right by its title alone.
    let shown: Vec<&str> = text.lines().filter(|line| !line.is_empty()).collect();
    let sample = |lines: &[&str]| lines.iter().map(|line| line.chars().take(110).collect::<String>()).collect::<Vec<_>>();
    let state = json!({ "the_person_asked_for": heard, "page": hit.title, "how_many_lines": shown.len(), "it_begins": sample(&shown[..shown.len().min(8)]), "it_ends": sample(&shown[shown.len().saturating_sub(4)..]) });
    let options: Options = [("text", "The text itself, ready to be read"), ("about", "A page about it: a list of editions or links, a summary, notes, or a discussion"), ("other", "Something else than what was asked for")].map(|(id, what)| (id.into(), what.into())).into();
    let ranked = brain.pick("Something was copied from a web page. What is it?", state, &options).await?;
    if ranked.first().is_none_or(|(id, _)| id != "text") {
        return Err("This page is only about the text.".into());
    }
    Ok(text)
}

/// The name of a page without the name of its site.
pub fn title(hit: &SearchHit) -> String {
    let name = [" | ", " - ", " — ", " – "].iter().filter_map(|joint| hit.title.rfind(joint)).filter(|at| *at >= 8).max().map_or(hit.title.as_str(), |at| &hit.title[..at]);
    format!("{} ({})", name.trim().chars().take(80).collect::<String>(), host(&hit.url))
}

fn host(url: &str) -> String {
    url::Url::parse(url).ok().and_then(|url| url.host_str().map(|host| host.trim_start_matches("www.").to_string())).unwrap_or_default()
}

/// The request without "write" in front and the place at the end, which would only mislead a search.
fn bare(words: &str) -> String {
    let words: Vec<&str> = words.trim_end_matches(['.', '!', '?']).split_whitespace().collect();
    let mut end = words.len();
    let place = |word: &str| matches!(word.to_lowercase().trim_matches(','), "in" | "into" | "în" | "a" | "the" | "my" | "new" | "un" | "word" | "award" | "ward" | "document" | "notepad" | "note" | "file");
    while end > 2 && place(words[end - 1]) {
        end -= 1;
    }
    words[usize::from(end > 2)..end].join(" ")
}

/// Readable lines: without the marks of links and lists, and with paragraphs that the page's width had cut put together again.
fn clean(page: &str) -> Vec<String> {
    let longest = page.lines().map(|line| line.trim_end().chars().count()).max().unwrap_or(0);
    let mut out: Vec<String> = Vec::new();
    let mut joins = false;
    for line in page.lines() {
        // The addresses of links, which the reader lists below a page.
        if line.trim_start().strip_prefix('[').and_then(|rest| rest.split_once("]: ")).is_some_and(|(number, _)| number.chars().all(|c| c.is_ascii_digit())) {
            continue;
        }
        let width = line.trim_end().chars().count();
        let mut text = String::new();
        let mut rest = line;
        // "[words][12]" and "[words]" are links.
        while let Some(at) = rest.find(['[', ']']) {
            text.push_str(&rest[..at]);
            let mark = &rest[at..];
            let number = mark.strip_prefix('[').and_then(|inner| inner.split_once(']')).filter(|(inner, _)| inner.chars().all(|c| c.is_ascii_digit()));
            rest = number.map_or(&mark[1..], |(_, after)| after);
        }
        text.push_str(rest);
        let text = text.trim().trim_start_matches(['#', '*', '>', '│', '─']).replace(['*', '`', '│'], "").trim().to_string();
        match out.last_mut() {
            Some(last) if joins && !text.is_empty() => {
                last.push(' ');
                last.push_str(&text);
            }
            _ => out.push(text),
        }
        // Only a line as wide as the page was cut. The lines of a poem are shorter.
        joins = longest >= 70 && width + 14 >= longest && width >= 70;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_search_gets_the_thing_and_not_the_command() {
        assert_eq!(bare("Write The Road Not Taken by Robert Frost in Notepad."), "The Road Not Taken by Robert Frost");
        assert_eq!(bare("Put a recipe for sarmale in a document"), "a recipe for sarmale");
        assert_eq!(bare("Urite luchajarul Mihajeminescu in Award Document."), "luchajarul Mihajeminescu");
    }

    #[test]
    fn a_title_is_found_by_its_sound_whoever_wrote_it() {
        let fits = |heard: &str, author: &str, titles: &[&str]| {
            let names: Vec<String> = plain(author).split(' ').map(String::from).collect();
            let said = without_author(&plain(heard), &names);
            titles.iter().copied().max_by(|a, b| title_fits(&said, a).total_cmp(&title_fits(&said, b))).unwrap().to_string()
        };
        for heard in ["Luceafarul by Mihai Eminescu", "luchaforul beigric Mihai Eminescu", "Lucy Farrell by Nihai Emnescu"] {
            assert_eq!(fits(heard, "Mihai Eminescu", &["Adio", "Luceafărul (Eminescu)", "Lacul (Eminescu)", "Ce e amorul?"]), "Luceafărul (Eminescu)", "{heard}");
        }
        assert_eq!(fits("Ozzy Mandias by Percy Shelly", "Percy Bysshe Shelley", &["Adonais", "Ozymandias (Shelley)", "The Cloud"]), "Ozymandias (Shelley)");
        assert_eq!(fits("Der Earl Kunig von Goethe", "Johann Wolfgang von Goethe", &["Faust", "Erlkönig", "Prometheus"]), "Erlkönig");
    }

    #[test]
    fn menus_go_with_everything_inside_them() {
        let page = r#"<div class="ws-noexport">a<div>b</div>c</div><div class="poem">A fost <i>odată</i><br />ca-n povești</div><table class="navbox"><tr><td>Glossă</td></tr></table><p>end</p>"#;
        assert_eq!(without_extras(page), r#"<div class="poem">A fost <i>odată</i><br />ca-n povești</div><p>end</p>"#);
        assert_eq!(Library::page_of("https://ro.wikisource.org/wiki/Luceaf%C4%83rul_(Eminescu)"), Some(("ro".into(), "wikisource".into(), "Luceafărul_(Eminescu)".into())));
        assert_eq!(Library::page_of("https://example.org/wiki/x"), None);
    }

    #[test]
    fn poems_keep_their_lines_and_paragraphs_lose_theirs() {
        let long = "word ".repeat(19);
        assert_eq!(clean("Two roads\n[1]: /wiki/Home\n[2]: https://example.org"), ["Two roads"]);
        let page = format!("[Home][1]\n{}\nend of it.\n\nRoses are [red][2],\nviolets are blue", long.trim_end());
        assert_eq!(clean(&page), ["Home".to_string(), format!("{} end of it.", long.trim_end()), String::new(), "Roses are red,".into(), "violets are blue".into()]);
    }

    /// Real models and the real web: VATRA_VOICE_TRIAL is a folder with `voice` as it is set up. One request a line in
    /// `texts.txt`, more hearings of it after a `|`, and words the text must have after a `=`.
    #[cfg(windows)]
    #[tokio::test]
    #[ignore = "needs the models and the web"]
    async fn any_text_is_found_and_read() {
        use vatra_engine::Provider;
        let folder = std::path::PathBuf::from(std::env::var("VATRA_VOICE_TRIAL").unwrap());
        let brain = Brain::start(&super::super::setup::Folder(folder.join("voice")), super::super::brain::Decider::Local).await.unwrap();
        println!("sees: {}", brain.can_see().await);
        let web = SearchChain::new(vec![Provider::DuckDuckGo]);
        for line in std::fs::read_to_string(folder.join("texts.txt")).unwrap().lines() {
            let (request, must) = line.split_once('=').unwrap();
            let heard: Vec<String> = request.split('|').map(|words| words.trim().to_string()).collect();
            let started = std::time::Instant::now();
            println!("\n## {} -> {:?} {:?}", heard[0], brain.kind(&heard[0]).await.unwrap(), brain.place(&heard[0]).await.unwrap());
            let pages = find(&brain, &web, &heard, &["ro"]).await.unwrap_or_else(|why| { println!("{why}"); Vec::new() });
            for hit in &pages {
                match read(&brain, &heard, hit).await {
                    Ok(text) => {
                        let lines: Vec<&str> = text.lines().filter(|line| !line.is_empty()).collect();
                        let short = |line: &str| line.chars().take(90).collect::<String>();
                        println!("{} | {} | {} lines, {:.1} s | must have: {}\n   {}\n   {}", title(hit), hit.url, lines.len(), started.elapsed().as_secs_f64(), text.to_lowercase().contains(&must.trim().to_lowercase()), short(lines[0]), short(lines[lines.len() - 1]));
                        break;
                    }
                    Err(why) => println!("{}: {why}", hit.url),
                }
            }
            if pages.is_empty() {
                println!("nothing found");
            }
            tokio::time::sleep(Duration::from_secs(40)).await;
        }
    }
}
