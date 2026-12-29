// Local music service client. One inherited full-duplex channel. Artwork is
// decoded on the reader thread; no JPEG decoding on the presentation path.
use super::*;
use base64::prelude::{BASE64_STANDARD, Engine as _};
use std::{
    collections::HashMap,
    io::{BufRead, BufReader, Write},
    os::{fd::FromRawFd, unix::net::UnixStream},
};
type Bitmap = slint::SharedPixelBuffer<slint::Rgb8Pixel>;
type Assets = HashMap<String, Bitmap>;
fn decode(data: &Value) -> Option<Bitmap> {
    let encoded = data.as_str()?.strip_prefix("data:image/jpeg;base64,")?;
    if encoded.len() > 97000 {
        return None;
    }
    let bytes = BASE64_STANDARD.decode(encoded).ok()?;
    let mut reader =
        image::ImageReader::with_format(std::io::Cursor::new(bytes), image::ImageFormat::Jpeg);
    let mut limit = image::Limits::default();
    limit.max_image_width = Some(1280);
    limit.max_image_height = Some(1280);
    reader.limits(limit);
    let img = reader.decode().ok()?.into_rgb8();
    Some(Bitmap::clone_from_slice(
        img.as_raw(),
        img.width(),
        img.height(),
    ))
}
fn title(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn num(v: &Value) -> i32 {
    v.as_i64().unwrap_or_default() as i32
}
fn section(kind: &str) -> &str {
    match kind {
        "songs" => "歌曲",
        "albums" => "专辑",
        "artists" => "艺人",
        "playlists" => "歌单",
        "recent" => "最近添加",
        "history" => "最近播放",
        "charts" => "排行榜",
        "mine" => "资料库搜索",
        "find" => "搜索歌曲",
        "findAlbums" => "搜索专辑",
        "findLists" => "搜索歌单",
        "children" => "详情",
        _ => "资料库",
    }
}
#[derive(Default)]
struct Cursor {
    page: i32,
    queue: i32,
    generation: u64,
}
pub struct Client {
    replies: mpsc::Receiver<(Value, Assets)>,
    staged: Option<(Instant, Value, Assets)>,
    sender: mpsc::Sender<Value>,
    cursor: Rc<RefCell<Cursor>>,
    rows: Vec<Song>,
    refs: Vec<String>,
    selected: String,
    pub artwork_revision: u64,
    pub hold: bool,
    pub repaint: bool,
}
impl Client {
    pub fn connect(ui: &Player) -> Self {
        let fd: i32 = std::env::var("TWILIGHT_MUSIC").unwrap().parse().unwrap();
        assert!(fd >= 3);
        // This stream is inherited once and is owned only by the two workers.
        let mut socket = unsafe { UnixStream::from_raw_fd(fd) };
        let input = socket.try_clone().unwrap();
        let (sender, rx) = mpsc::channel::<Value>();
        let (tx, replies) = mpsc::sync_channel(12);
        std::thread::spawn(move || {
            for msg in rx {
                if writeln!(socket, "{msg}").is_err() {
                    break;
                }
            }
        });
        std::thread::spawn(move || {
            for line in BufReader::new(input).lines().map_while(Result::ok) {
                let Ok(v) = serde_json::from_str::<Value>(&line) else {
                    break;
                };
                let mut images = Assets::new();
                for section in ["page", "queue"] {
                    for row in v[section]["rows"].as_array().into_iter().flatten() {
                        if let Some(px) = decode(&row["cover"]) {
                            images.insert(title(&row["ref"]).to_owned(), px);
                        }
                    }
                }
                for (id, cover) in v["thumbs"].as_object().into_iter().flatten() {
                    if let Some(px) = decode(cover) {
                        images.insert(id.clone(), px);
                    }
                }
                if let Some(px) = decode(&v["art"]["jacket"]) {
                    images.insert("art".into(), px);
                }
                if tx.send((v, images)).is_err() {
                    break;
                }
            }
        });
        let cursor = Rc::new(RefCell::new(Cursor::default()));
        ui.set_device(true);
        ui.set_source_label("登录与账户".into());
        ui.set_heading("资料库".into());
        ui.set_order_label("待播列表".into());
        ui.on_pop_char(|s| {
            let mut s = s.to_string();
            s.pop();
            s.into()
        });
        let tx = sender.clone();
        ui.on_source(move |_| {
            let _ = tx.send(json!(["tab", 0]));
        });
        let (tx, c, w) = (sender.clone(), cursor.clone(), ui.as_weak());
        ui.on_choose(move |index| {
            use slint::Model;
            if let Some(ui) = w.upgrade() {
                if let Some(row) = ui.get_songs().row_data(index as usize) {
                    if row.album == "歌曲" {
                        ui.set_pending_name(row.title);
                        ui.set_pending_cover(row.cover);
                    }
                }
            }
            let _ = tx.send(json!(["pick",{"id":c.borrow().page,"index":index}]));
        });
        let (tx, c, w) = (sender.clone(), cursor.clone(), ui.as_weak());
        ui.on_command(move |op, f| {
            let Some(ui) = w.upgrade() else { return };
            if ui.get_buffering() && op != "volume" {
                return;
            }
            if matches!(op.as_str(), "next" | "previous") {
                ui.set_backwards(op == "previous");
            }
            let arg = match op.as_str() {
                "shuffle" => json!((!ui.get_shuffle()) as u8),
                "repeat" => json!((ui.get_repeat_mode() + 1) % 3),
                _ => json!(f.clamp(0., 1.)),
            };
            let _ = tx.send(json!([op.as_str(),{"value":arg,"generation":c.borrow().generation}]));
        });
        let (tx, c) = (sender.clone(), cursor.clone());
        ui.on_remote(move |op, index, term| {
            let c = c.borrow();
            let arg = match op.as_str() {
                "all" | "jump" => json!({"id":if op=="jump"{c.queue}else{c.page},"index":index}),
                "search" => json!({"term":term.as_str(),"scope":index}),
                "ime" => json!(term.as_str()),
                "commit" => json!({"raw":term.as_str(),"index":index}),
                "account" => json!({}),
                "queue" if index < 0 => Value::Null,
                _ => json!(index),
            };
            let _ = tx.send(json!([op.as_str(), arg]));
        });
        Self {
            replies,
            staged: None,
            sender,
            cursor,
            rows: vec![],
            refs: vec![],
            selected: String::new(),
            artwork_revision: 0,
            hold: false,
            repaint: false,
        }
    }
    pub fn drain(&mut self, ui: &Player, state: &State) {
        // Coalesce a verified song change with cached artwork and queue
        // replies. Never sleep the input loop waiting for network artwork.
        if let Some((until, _, _)) = &self.staged {
            if Instant::now() < *until {
                return;
            }
            let (_, v, assets) = self.staged.take().unwrap();
            self.accept(ui, &mut state.borrow_mut(), v, assets);
        }
        loop {
            match self.replies.try_recv() {
                Ok((v, assets)) => {
                    let incoming = v["status"]["generation"].as_u64().unwrap_or(0);
                    if incoming != 0
                        && incoming != self.cursor.borrow().generation
                        && ui.get_expanded()
                    {
                        self.staged = Some((Instant::now() + Duration::from_millis(96), v, assets));
                        break;
                    }
                    self.accept(ui, &mut state.borrow_mut(), v, assets);
                }
                Err(mpsc::TryRecvError::Empty) => break,
                Err(_) => {
                    ui.set_closing(true);
                    break;
                }
            }
        }
    }
    fn rows(s: &Store, page: &Value, assets: &Assets) -> Vec<Song> {
        page["rows"]
            .as_array()
            .into_iter()
            .flatten()
            .enumerate()
            .map(|(i, r)| {
                let key = title(&r["ref"]);
                let cover = assets
                    .get(key)
                    .cloned()
                    .map(Image::from_rgb8)
                    .unwrap_or_else(|| s.thumbs[i % 8].clone());
                let seconds = num(&r["duration"]) as f32;
                Song {
                    id: i as i32,
                    title: title(&r["title"]).into(),
                    artist: title(&r["subtitle"]).into(),
                    album: section(title(&r["type"])).into(),
                    cover,
                    seconds,
                    duration: if seconds > 0. {
                        clock(seconds)
                    } else {
                        "".into()
                    },
                }
            })
            .collect()
    }
    fn highlight(&self, ui: &Player) {
        let mut song = ui.get_current();
        song.id = self
            .refs
            .iter()
            .position(|id| *id == self.selected)
            .map_or(-1, |i| i as i32);
        ui.set_current(song);
    }
    fn accept(&mut self, ui: &Player, s: &mut Store, v: Value, mut assets: Assets) {
        if let Some(hold) = v["hold"].as_bool() {
            self.hold = hold;
            if hold {
                let _ = self.sender.send(json!(["held", 0]));
            } else {
                self.repaint = true;
            }
        }
        if v["clear"] == true {
            self.rows.clear();
            self.refs.clear();
            self.selected.clear();
            s.lines.clear();
            ui.set_songs(model(vec![]));
            ui.set_lyrics(model(vec![]));
            ui.set_queue(model(vec![]));
            ui.set_loaded(false);
            ui.set_playing(false);
            ui.set_live_track(false);
            ui.set_buffering(false);
            ui.set_pending_name("".into());
            ui.set_pending_cover(Image::default());
            ui.set_playable(false);
            ui.set_current(Song::default());
            ui.set_expanded(false);
            ui.set_has_more(false);
            ui.set_has_back(false);
            ui.set_full_verse("".into());
            ui.set_access_preview(false);
            ui.set_query("".into());
            ui.set_summary("".into());
            ui.set_heading("资料库".into());
            ui.set_tab(0);
            ui.set_art(Image::from_rgb8(art::jacket(0, 416)));
            ui.set_wash(art::wash(0));
            *self.cursor.borrow_mut() = Cursor::default();
        }
        if let Some(e) = v["error"].as_str() {
            message(ui, s, e);
        }
        if let Some(x) = v["canPrime"].as_bool() {
            ui.set_can_prime(x);
        }
        if let Some(x) = v["priming"].as_bool() {
            ui.set_priming(x);
        }
        if let Some(x) = v["busy"].as_bool() {
            ui.set_busy(x);
        }
        if let Some(x) = v["buffering"].as_bool() {
            ui.set_buffering(x);
        }
        if let Some(x) = v["working"].as_bool() {
            ui.set_working(x);
            if !x {
                ui.set_pending_name("".into());
                ui.set_pending_cover(Image::default());
            }
        }
        if let Some(x) = v["raw"].as_str() {
            if x == ui.get_spelling().as_str() {
                if let Some(word) = v["word"].as_str() {
                    let consumed = num(&v["consumed"]) as usize;
                    let Some(rest) = x.get(consumed..) else {
                        return;
                    };
                    ui.set_query(format!("{}{word}", ui.get_query()).into());
                    ui.set_spelling(rest.into());
                    ui.set_candidates(0);
                    let _ = self.sender.send(json!(["ime", rest]));
                }
                ui.set_choices(model(
                    v["words"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|x| title(x).into())
                        .collect(),
                ));
            }
        }
        if let Some(p) = v.get("page") {
            self.cursor.borrow_mut().page = num(&p["id"]);
            self.rows = Self::rows(s, p, &assets);
            self.refs = p["rows"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|r| title(&r["ref"]).to_string())
                .collect();
            let q = &p["query"];
            let kind = title(&q["kind"]);
            let group = matches!(
                kind,
                "albums" | "artists" | "playlists" | "findAlbums" | "findLists"
            ) || (kind == "children"
                && self.rows.iter().all(|song| song.album != "歌曲"));
            ui.set_gallery(group);
            ui.set_artist_grid(kind == "artists");
            ui.set_grid_position(0.);
            ui.set_heading(section(kind).into());
            let offset = num(&q["offset"]);
            let origin = match title(&p["origin"]) {
                "cache" => "本机缓存 · ",
                "api" => "直连 · ",
                _ => "",
            };
            ui.set_summary(if self.rows.is_empty() {
                format!("{origin}暂无内容").into()
            } else {
                format!("{origin}第 {} – {} 项", offset + 1, offset + self.rows.len() as i32).into()
            });
            ui.set_has_back(v["back"] == true);
            ui.set_has_more(num(&p["more"]) > offset);
            ui.set_loaded(true);
            ui.set_offset(0.);
            ui.set_songs(model(self.rows.clone()));
            self.highlight(ui);
        }
        if v.get("thumbs").is_some() && num(&v["id"]) == self.cursor.borrow().page {
            use slint::Model;
            for (i, id) in self.refs.iter().enumerate() {
                if let Some(px) = assets.remove(id) {
                    self.rows[i].cover = Image::from_rgb8(px);
                    ui.get_songs().set_row_data(i, self.rows[i].clone());
                }
            }
        }
        if let Some(p) = v.get("status") {
            let generation = p["generation"].as_u64().unwrap_or(0);
            let live = generation != 0;
            if generation != self.cursor.borrow().generation {
                self.cursor.borrow_mut().generation = generation;
                ui.set_full_verse("".into());
                self.selected = title(&p["ref"]).to_owned();
                let k = (generation % 8) as usize;
                self.artwork_revision += 1;
                let image = self
                    .refs
                    .iter()
                    .position(|id| id == &self.selected)
                    .map(|i| self.rows[i].cover.clone())
                    .unwrap_or_else(|| Image::from_rgb8(art::jacket(k, 416)));
                ui.set_art(image);
                if !live {
                    ui.set_wash(art::wash(k));
                }
                ui.set_queue(model(vec![]));
                ui.set_order_label("待播列表".into());
                ui.set_queue_more(0);
                ui.set_queue_offset(0);
                ui.set_lyrics(model(vec![]));
                s.lines.clear();
                ui.set_queue_selected(-1);
                ui.set_shuffle(false);
                ui.set_repeat_mode(0);
                if !live {
                    ui.set_expanded(false);
                }
            }
            let mut song = ui.get_current();
            if !p["ref"].is_null() {
                self.selected = title(&p["ref"]).to_owned();
            }
            if song.title != title(&p["title"]) {
                song.album = "".into();
            }
            song.title = title(&p["title"]).into();
            song.artist = title(&p["artist"]).into();
            song.seconds = num(&p["length"]) as f32;
            song.duration = clock(song.seconds);
            song.id = self
                .refs
                .iter()
                .position(|id| id == &self.selected)
                .map_or(-1, |i| i as i32);
            if ui.get_current() != song {
                ui.set_current(song);
            }
            ui.set_live_track(live);
            ui.set_playable(live);
            ui.set_can_seek(p["canSeek"] == true);
            ui.set_can_next(p["canNext"] == true);
            ui.set_can_previous(p["canPrevious"] == true);
            ui.set_access_preview(p["preview"] == true);
            ui.set_playing(p["status"] == "Playing");
            ui.set_volume(num(&p["volume"]) as f32 / 100.);
            tick_time(
                ui,
                s,
                p["positionMs"]
                    .as_f64()
                    .map_or(num(&p["position"]) as f32, |t| t as f32 / 1000.),
            );
            s.timer = Instant::now();
        }
        let generation = self.cursor.borrow().generation;
        if generation == 0 {
            return;
        }
        if let Some(q) = v.get("queue") {
            if q["generation"] != generation {
                return;
            }
            self.cursor.borrow_mut().queue = num(&q["id"]);
            ui.set_queue(model(Self::rows(s, q, &assets)));
            ui.set_queue_offset(num(&q["offset"]));
            ui.set_queue_more(num(&q["more"]));
            ui.set_queue_selected(
                q["rows"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .position(|r| r["slot"] == q["position"])
                    .map_or(-1, |i| i as i32),
            );
            ui.set_order_label(
                format!("待播  {} / {}", num(&q["position"]) + 1, num(&q["total"])).into(),
            );
            ui.set_shuffle(q["shuffle"] == 1);
            ui.set_repeat_mode(num(&q["repeat"]));
        }
        if v["generation"] != generation {
            return;
        }
        if let Some(m) = v.get("modes") {
            if let Some(x) = m["shuffle"].as_i64() {
                ui.set_shuffle(x == 1);
            }
            if let Some(x) = m["repeat"].as_i64() {
                ui.set_repeat_mode(x as i32);
            }
        }
        if let Some(a) = v.get("art") {
            let mut song = ui.get_current();
            song.album = title(&a["album"]).into();
            ui.set_current(song);
            if let Some(px) = assets.remove("art") {
                ui.set_art(Image::from_rgb8(px));
            }
            if let Some(tones) = a["tones"].as_array() {
                let colors = tones
                    .iter()
                    .filter_map(|v| u32::from_str_radix(title(v), 16).ok())
                    .collect::<Vec<_>>();
                if colors.len() == 3 {
                    ui.set_wash(art::tones(&colors));
                }
            }
        }
        if let Some(lines) = v["lines"].as_array() {
            if v["offset"] == 0 {
                s.lines.clear();
            }
            s.lines.extend(lines.iter().map(|l| Verse {
                line: title(&l[1]).into(),
                start: num(&l[0]) as f32 / 1000.,
            }));
            ui.set_lyrics(model(s.lines.clone()));
            tick_time(ui, s, ui.get_elapsed());
        }
    }
}
