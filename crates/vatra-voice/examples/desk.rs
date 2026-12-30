//! Reads a window by its title and optionally presses something in it: desk <title> [press|fill|set <name> [words]]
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
        print!("{} {} | ", item.kind, item.label());
    }
    println!();
    if args.get(1).is_some_and(|what| what == "look") {
        // The close-up has to show the same places as the whole picture.
        let (same, near, far) = hands.at(|desk| {
            let (one, two) = (desk.picture().unwrap(), desk.picture().unwrap());
            let spot = one.spot(0.2, 0.3);
            let detail = desk.detail(spot).unwrap();
            let (left, top) = detail.spot(0.0, 0.0);
            let (right, bottom) = detail.spot(1.0, 1.0);
            let part = |at: i32, from: i32, to: i32| f64::from(at - from) / f64::from(to - from);
            let off = (0..200).map(|n| {
                let (x, y) = (0.05 + f64::from(n % 20) * 0.02, 0.1 + f64::from(n / 20) * 0.03);
                let place = one.spot(x, y);
                one.light(x, y).abs_diff(detail.light(part(place.0, left, right), part(place.1, top, bottom)))
            }).filter(|off| *off > 60).count();
            (two.same_at(&one, spot), one.close(spot, spot), off)
        }).await.unwrap();
        println!("unchanged: {same}, close: {near}, places that differ in the close-up: {far} of 200");
        return;
    }
    if let [_, what, name, rest @ ..] = &args[..] {
        let index = view.items.iter().position(|item| item.name.contains(name.as_str())).expect("not on the screen");
        let (what, words) = (what.clone(), rest.join(" "));
        let done = hands.at(move |desk| match what.as_str() {
            "fill" => desk.fill(index, &words).map(|()| String::new()),
            "set" => desk.set(index, words.parse().expect("a number"), true),
            _ => desk.press(index).map(|()| String::new()),
        }).await;
        println!("{done:?}");
        tokio::time::sleep(std::time::Duration::from_millis(700)).await;
        let view = read().await.unwrap().unwrap();
        println!("after: {} | {}", view.title, view.items.iter().map(|item| item.label()).collect::<Vec<_>>().join(" | "));
    }
}
#[cfg(not(windows))]
fn main() {}
