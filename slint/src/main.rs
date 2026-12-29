use serde_json::{Value, json};
use slint::{ComponentHandle, Image, ModelRc, Timer, TimerMode, VecModel};
use std::{
    cell::RefCell,
    path::PathBuf,
    rc::Rc,
    sync::mpsc,
    time::{Duration, Instant},
};
mod art;
mod library;
mod measure;
#[cfg(unix)]
mod remote;
slint::slint! { #[edition = "1.19"] export { Player, Song, Verse } from "../ui/music.slint"; }

fn model<T: 'static + Clone>(v: Vec<T>) -> ModelRc<T> {
    Rc::new(VecModel::from(v)).into()
}
fn clock(t: f32) -> slint::SharedString {
    let s = t.max(0.) as u32;
    format!("{}:{:02}", s / 60, s % 60).into()
}

const SAMPLE: [(&str, &str, &str); 8] = [
    ("海风寄来的信", "林屿", "潮声入夜"),
    ("棕榈与月光", "夏遥", "夏日飞行"),
    ("等下一班车", "北岸乐团", "星光漫游"),
    ("静止的橘子", "岛上电台", "在路上"),
    ("雾中花园", "方梨", "薄雾之间"),
    ("沿着光的方向", "北岸乐团", "海岸线"),
    ("落日航班", "夏遥", "直到黄昏"),
    ("夜雨落下", "林屿", "回音室"),
];
fn fixture() -> Value {
    let rows: Vec<_> = (0..48)
        .map(|i| {
            let (name, artist, album) = SAMPLE[i % 8];
            let name = if i < 8 {
                name.to_string()
            } else {
                format!("{}  ·  {:02}", name, i / 8 + 1)
            };
            json!([name, artist, album, 216 + 9 * (i % 8)])
        })
        .collect();
    json!({"rows":rows,"mode":"review","playing":true,"elapsed":58,"volume":0.34})
}
fn verses() -> Vec<(f32, String)> {
    [
        "木窗开了一半",
        "青苔藏在石阶下",
        "我在傍晚出发",
        "小路绕过灯塔",
        "海风把信吹进了晚霞",
        "落在你停过船的地方",
        "沿岸的灯一盏盏亮了",
        "你听见了吗",
        "我们走过的那片沙",
        "还留着浅浅的脚印",
    ]
    .iter()
    .enumerate()
    .map(|(i, s)| (24. + i as f32 * 8.2, (*s).to_string()))
    .collect()
}
struct Store {
    mode: String,
    rows: Vec<Song>,
    ids: Vec<String>,
    current: usize,
    thumbs: Vec<Image>,
    lines: Vec<Verse>,
    timer: Instant,
    notice: Instant,
    polled: Instant,
    worker: mpsc::Sender<(String, String)>,
    lrc: Option<PathBuf>,
    covers: Option<PathBuf>,
    pending: Option<String>,
    deferred: std::collections::VecDeque<(String, String)>,
}
type State = Rc<RefCell<Store>>;
fn message(ui: &Player, s: &mut Store, msg: &str) {
    ui.set_notice(msg.into());
    s.notice = Instant::now();
}
fn order(ui: &Player, s: &Store) -> Vec<usize> {
    let n = s.rows.len();
    let stride = if ui.get_shuffle() && s.mode == "review" {
        13
    } else {
        1
    };
    (0..n).map(|i| (s.current + i * stride) % n).collect()
}
fn update_order(ui: &Player, s: &Store) {
    ui.set_queue(model(
        order(ui, s)
            .into_iter()
            .map(|i| s.rows[i].clone())
            .collect(),
    ));
    if ui.get_tab() == 3 {
        refresh(ui, s);
        ui.set_offset(0.);
    }
}
fn refresh(ui: &Player, s: &Store) {
    let q = ui.get_query().to_lowercase();
    let mut view = s
        .rows
        .iter()
        .filter(|row| {
            q.is_empty()
                || [&row.title, &row.album, &row.artist]
                    .iter()
                    .any(|name| name.to_lowercase().contains(&q))
        })
        .cloned()
        .collect::<Vec<_>>();
    let tab = ui.get_tab();
    let is_group = matches!(tab, 1 | 2);
    let selected = ui.get_group_id();
    let gallery = is_group && selected < 0;
    ui.set_gallery(gallery);
    ui.set_artist_grid(tab == 2);
    if is_group {
        let key = |row: &Song| {
            if tab == 1 {
                (row.album.clone(), row.artist.clone())
            } else {
                (row.artist.clone(), slint::SharedString::default())
            }
        };
        if let Some(row) = s.rows.get(selected as usize) {
            let target = key(row);
            ui.set_group_title(target.0.clone());
            view.retain(|item| key(item) == target);
        } else {
            let mut groups = std::collections::BTreeMap::<(String, String), (Song, usize)>::new();
            for song in view {
                let (name, artist) = key(&song);
                groups
                    .entry((name.to_string(), artist.to_string()))
                    .or_insert((song, 0))
                    .1 += 1;
            }
            view = groups
                .into_iter()
                .map(|((name, artist), (mut item, count))| {
                    item.title = if name.is_empty() {
                        "未命名".into()
                    } else {
                        name.into()
                    };
                    item.artist = if artist.is_empty() {
                        format!("{count} 首歌曲")
                    } else {
                        artist
                    }
                    .into();
                    item
                })
                .collect();
        }
    }
    match ui.get_tab() {
        3 => {
            let mut rank = vec![0; s.rows.len()];
            for (n, i) in order(ui, s).into_iter().enumerate() {
                rank[i] = n;
            }
            view.sort_by_key(|x| rank[x.id as usize]);
        }
        _ => (),
    }
    ui.set_songs(model(view))
}
fn tick_time(ui: &Player, s: &Store, t: f32) {
    ui.set_elapsed(t);
    ui.set_time_label(clock(t));
    ui.set_remaining(format!("-{}", clock(ui.get_current().seconds - t.floor())).into());
    ui.set_current_line(if s.lines.first().is_some_and(|v| v.start < 0.) {
        -1
    } else {
        s.lines.partition_point(|v| v.start <= t) as i32 - 1
    });
}
fn artwork_key(s: &Store, index: usize) -> usize {
    if s.mode == "review" {
        index % 8
    } else {
        s.rows[index]
            .album
            .bytes()
            .chain(s.rows[index].artist.bytes())
            .fold(0usize, |h, b| h.wrapping_mul(31) + b as usize)
            % 8
    }
}
fn current(ui: &Player, s: &mut Store, i: usize) {
    if i >= s.rows.len() {
        return;
    }
    s.current = i;
    let row = &s.rows[i];
    ui.set_current(row.clone());
    let k = artwork_key(s, i);
    let jacket = s
        .covers
        .as_ref()
        .filter(|_| s.mode != "review")
        .and_then(|dir| {
            let stem = format!("{} - {}", row.artist, row.album);
            if stem.contains(['/', char::from(92)]) {
                return None;
            }
            ["jpg", "png", "jpeg"].iter().find_map(|ext| {
                let path = dir.join(format!("{stem}.{ext}"));
                if !path.symlink_metadata().ok()?.is_file() {
                    return None;
                }
                Image::load_from_path(&path).ok()
            })
        });
    ui.set_art(jacket.unwrap_or_else(|| Image::from_rgb8(art::jacket(k, 416))));
    ui.set_wash(art::wash(k));
    let lines = if s.mode == "review" && i == 0 {
        verses()
    } else {
        s.lrc
            .as_ref()
            .and_then(|dir| {
                let name = format!("{} - {}.lrc", row.artist, row.title);
                if name.contains('/') || name.contains('\\') {
                    return None;
                }
                let path = dir.join(name);
                if path.is_symlink() {
                    return None;
                }
                std::fs::read_to_string(path).ok()
            })
            .map(|l| library::lrc(&l))
            .unwrap_or_default()
    };
    s.lines = lines
        .into_iter()
        .map(|(start, line)| Verse {
            start,
            line: line.into(),
        })
        .collect();
    ui.set_lyrics(model(s.lines.clone()));
    update_order(ui, s);
    if s.lines.is_empty() && ui.get_expanded() {
        ui.set_show_queue(true);
    }
    tick_time(ui, s, 0.);
}
fn apply(ui: &Player, s: &mut Store, reply: &Value) {
    if let Some(rows) = reply["rows"].as_array() {
        if rows.is_empty() {
            message(ui, s, "资料库为空");
            return;
        }
        s.mode = reply["mode"].as_str().unwrap_or("xml").to_string();
        s.rows.clear();
        s.ids.clear();
        for (i, row) in rows.iter().enumerate() {
            let field = |n: usize| row[n].as_str().unwrap_or("");
            let seconds = row[3].as_f64().unwrap_or_default() as f32;
            s.ids.push(field(4).into());
            s.rows.push(Song {
                id: i as i32,
                title: field(0).into(),
                artist: field(1).into(),
                album: field(2).into(),
                seconds,
                duration: clock(seconds),
                cover: Image::default(),
            });
            s.rows[i].cover = s.thumbs[artwork_key(s, i)].clone();
        }
        ui.set_expanded(false);
        ui.set_shuffle(false);
        ui.set_order_label(
            if s.mode == "review" {
                "待播列表"
            } else {
                "资料库顺序"
            }
            .into(),
        );
        ui.set_loaded(true);
        ui.set_playable(s.mode != "xml");
        ui.set_source_label(
            match s.mode.as_str() {
                "music" => "Mac 音乐",
                "review" => "无声预览",
                _ => "XML · 只读",
            }
            .into(),
        );
        ui.set_query("".into());
        ui.set_tab(0);
        ui.set_group_id(-1);
        ui.set_offset(0.);
        ui.set_show_queue(false);
        current(ui, s, 0);
        refresh(ui, s);
    }
    if let Some(id) = reply["id"].as_str() {
        if let Some(i) = s.ids.iter().position(|x| x == id) {
            if i != s.current {
                current(ui, s, i);
            }
        } else {
            ui.set_playing(false);
            message(ui, s, "当前播放不在已载入的资料库中");
            return;
        }
    }
    ui.set_shuffle(reply["shuffle"].as_bool().unwrap_or(false));
    ui.set_repeat_mode(reply["repeat"].as_i64().unwrap_or(0).clamp(0, 2) as i32);
    ui.set_playing(reply["playing"].as_bool().unwrap_or(false));
    ui.set_volume(reply["volume"].as_f64().unwrap_or(0.) as f32);
    tick_time(ui, s, reply["elapsed"].as_f64().unwrap_or(0.) as f32);
    s.timer = Instant::now();
}
fn request(ui: &Player, s: &mut Store, op: &str, arg: String) {
    if let Some(pending) = s.pending.as_deref() {
        if op == "state" {
            return;
        }
        if s.mode == "music"
            && !matches!(pending, "music" | "file" | "xml")
            && !matches!(op, "music" | "file" | "xml" | "review")
            && s.deferred.len() < 16
        {
            if matches!(op, "volume" | "seek")
                && s.deferred.back().is_some_and(|(last, _)| last == op)
            {
                s.deferred.pop_back();
            }
            s.deferred.push_back((op.to_owned(), arg));
        } else {
            message(ui, s, "正在等待音乐响应");
        }
        return;
    }
    if op == "review" {
        apply(ui, s, &fixture());
        return;
    }
    s.pending = Some(op.to_owned());
    ui.set_busy(matches!(op, "music" | "xml" | "file"));
    if s.worker.send((op.to_string(), arg)).is_err() {
        s.pending = None;
        ui.set_busy(false);
        message(ui, s, "连接已中断");
    }
}

fn setup(ui: &Player, lrc: Option<PathBuf>) -> (State, Timer) {
    let (tx, rx) = mpsc::channel::<(String, String)>();
    let (results, events) = mpsc::channel();
    std::thread::spawn(move || {
        while let Ok((op, arg)) = rx.recv() {
            let result = if op == "file" {
                library::xml(std::path::Path::new(&arg))
            } else {
                library::request(&op, &arg)
            };
            if results.send((op, result)).is_err() {
                break;
            }
        }
    });
    let state = Rc::new(RefCell::new(Store {
        mode: String::new(),
        current: 0,
        rows: vec![],
        ids: vec![],
        thumbs: (0..8)
            .map(|i| Image::from_rgb8(art::jacket(i, 96)))
            .collect(),
        lines: vec![],
        timer: Instant::now(),
        notice: Instant::now(),
        polled: Instant::now(),
        worker: tx,
        lrc,
        covers: None,
        pending: None,
        deferred: Default::default(),
    }));
    ui.set_art(Image::from_rgb8(art::jacket(0, 416)));
    ui.set_wash(art::wash(0));
    ui.set_source_label("连接 Mac 音乐".into());
    let (w, s) = (ui.as_weak(), state.clone());
    ui.on_source(move |name| {
        if let Some(ui) = w.upgrade() {
            request(&ui, &mut s.borrow_mut(), &name, String::new())
        }
    });
    let (w, s) = (ui.as_weak(), state.clone());
    ui.on_enter_group(move |id| {
        if let Some(ui) = w.upgrade() {
            ui.set_group_id(id);
            ui.set_offset(0.);
            refresh(&ui, &s.borrow());
        }
    });
    let (w, s) = (ui.as_weak(), state.clone());
    ui.on_filter(move || {
        if let Some(ui) = w.upgrade() {
            refresh(&ui, &s.borrow())
        }
    });
    let (w, s) = (ui.as_weak(), state.clone());
    ui.on_choose(move |id| {
        let Some(ui) = w.upgrade() else { return };
        let mut s = s.borrow_mut();
        let i = id as usize;
        if i >= s.rows.len() {
            return;
        }
        if s.mode == "music" {
            let arg = s.ids[i].clone();
            request(&ui, &mut s, "play", arg);
        } else {
            if i != s.current {
                current(&ui, &mut s, i);
            }
            ui.set_playing(s.mode == "review");
            ui.set_show_queue(s.lines.is_empty());
            ui.set_expanded(true);
        }
    });
    let (w, s) = (ui.as_weak(), state.clone());
    ui.on_command(move |op, f| {
        let Some(ui) = w.upgrade() else { return };
        let mut s = s.borrow_mut();
        if !ui.get_playable() || !f.is_finite() {
            return;
        }
        let f = f.clamp(0., 1.);
        if s.mode == "music" {
            let arg = if op == "seek" {
                format!("{}:{f}", s.ids[s.current])
            } else {
                f.to_string()
            };
            request(&ui, &mut s, &op, arg);
            return;
        }
        match op.as_str() {
            "next" | "previous" => {
                ui.set_backwards(op == "previous");
                let n = s.rows.len();
                let i = order(&ui, &s)[if op == "next" { 1 % n } else { n - 1 }];
                current(&ui, &mut s, i);
            }
            "shuffle" => {
                ui.set_shuffle(!ui.get_shuffle());
                update_order(&ui, &s);
            }
            "repeat" => ui.set_repeat_mode((ui.get_repeat_mode() + 1) % 3),
            "toggle" => ui.set_playing(!ui.get_playing()),
            "seek" => tick_time(&ui, &s, f * ui.get_current().seconds),
            "volume" => ui.set_volume(f),
            _ => (),
        }
    });
    let timer = Timer::default();
    let (w, s) = (ui.as_weak(), state.clone());
    timer.start(TimerMode::Repeated, Duration::from_millis(200), move || {
        let Some(ui) = w.upgrade() else { return };
        let mut s = s.borrow_mut();
        if !ui.get_notice().is_empty() && s.notice.elapsed().as_secs() >= 4 {
            ui.set_notice("".into());
        }
        if let Ok((op, result)) = events.try_recv() {
            s.pending = None;
            ui.set_busy(false);
            match result {
                Ok(data) => apply(&ui, &mut s, &data),
                Err(msg) => {
                    s.deferred.clear();
                    if op == "state" {
                        s.mode = "disconnected".into();
                        ui.set_playable(false);
                        ui.set_playing(false);
                        ui.set_source_label("重新连接".into());
                    }
                    message(&ui, &mut s, msg)
                }
            }
            s.polled = Instant::now();
            if let Some((next, arg)) = s.deferred.pop_front() {
                request(&ui, &mut s, &next, arg);
            }
        }
        if s.mode == "music" && s.pending.is_none() && s.polled.elapsed().as_secs() >= 2 {
            request(&ui, &mut s, "state", String::new());
        }
        let dt = s.timer.elapsed().as_secs_f32();
        s.timer = Instant::now();
        if ui.get_playing() && !ui.get_buffering() {
            let t = ui.get_elapsed() + dt;
            if s.mode == "review" && t >= ui.get_current().seconds {
                if ui.get_repeat_mode() == 2 {
                    tick_time(&ui, &s, 0.);
                } else if ui.get_repeat_mode() == 0 && s.current + 1 == s.rows.len() {
                    ui.set_playing(false);
                } else {
                    let i = order(&ui, &s)[1];
                    current(&ui, &mut s, i);
                }
            } else {
                tick_time(&ui, &s, t.min(ui.get_current().seconds));
            }
        }
    });
    (state, timer)
}
fn main() {
    let args = std::env::args().collect::<Vec<_>>();
    let value = |k: &str| {
        args.iter()
            .position(|s| s == k)
            .and_then(|n| args.get(n + 1))
            .cloned()
    };
    let has = |k: &str| args.iter().any(|s| s == k);
    if has("--bench") || has("--snapshots") {
        measure::run(value("--snapshots"), has("--rotate"));
        return;
    }
    #[cfg(unix)]
    if has("--surface") {
        measure::display::run(has("--review"), has("--record"), has("--trace"));
        return;
    }
    if !cfg!(feature = "desktop") {
        eprintln!("Use --bench [--rotate] or --snapshots DIR for this headless build");
        std::process::exit(2);
    }
    let ui = Player::new().expect("display unavailable");
    let (s, _timer) = setup(&ui, value("--lyrics-dir").map(PathBuf::from));
    s.borrow_mut().covers = value("--art-dir").map(PathBuf::from);
    if let Some(path) = value("--library") {
        request(&ui, &mut s.borrow_mut(), "file", path);
    } else if has("--review") {
        apply(&ui, &mut s.borrow_mut(), &fixture());
        ui.set_expanded(has("--focus"));
    }
    if has("--smoke") {
        let w = ui.as_weak();
        Timer::single_shot(Duration::from_millis(1400), move || {
            if let Some(ui) = w.upgrade() {
                if let Some(path) = std::env::args().skip_while(|s| s != "--smoke").nth(1) {
                    let image = ui.window().take_snapshot().unwrap();
                    measure::save(
                        &path,
                        image.width(),
                        image.height(),
                        png::ColorType::Rgba,
                        image.as_bytes(),
                    );
                }
                println!(
                    "SMOKE loaded={} expanded={}",
                    ui.get_loaded(),
                    ui.get_expanded()
                );
                ui.hide().unwrap();
            }
        });
    }
    ui.run().unwrap();
}
