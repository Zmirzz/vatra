//! Reads a window by its title and optionally presses something in it: desk <title> [press|fill <name> [words]]
#[cfg(windows)]
#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let hands = vatra_voice::desk::Hands::new().unwrap();
    let title = args[0].clone();
    let read = || { let title = title.clone(); hands.at(move |desk| desk.read_titled(&title)) };
    let start = std::time::Instant::now();
    let view = read().await.unwrap().unwrap();
    println!("{} | {} | {} items in {} ms", view.title, view.program, view.items.len(), start.elapsed().as_millis());
    for item in view.items.iter().take(60) {
        print!("{} {} | ", item.kind, item.name);
    }
    println!();
    if let [_, what, name, rest @ ..] = &args[..] {
        let index = view.items.iter().position(|item| item.name.contains(name.as_str())).expect("not on the screen");
        let (what, words) = (what.clone(), rest.join(" "));
        let done = hands.at(move |desk| if what == "fill" { desk.fill(index, &words) } else { desk.press(index) }).await;
        println!("{done:?}");
        tokio::time::sleep(std::time::Duration::from_millis(700)).await;
        let view = read().await.unwrap().unwrap();
        println!("after: {} | {}", view.title, view.items.iter().map(|item| item.name.as_str()).collect::<Vec<_>>().join(" | "));
    }
}
#[cfg(not(windows))]
fn main() {}
