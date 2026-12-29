//! Private newline-JSON service. Only fixed catalog operations cross the
//! transport boundary. Playback remains the responsibility of the host.
mod cache;
mod catalog;
#[cfg(test)]
mod tests;
use cache::Cache;
use catalog::{Api, KINDS, ROWS};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    io::{self, BufRead, Read, Write},
};

type Result<T> = std::result::Result<T, &'static str>;
fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn digest(s: &str) -> String {
    format!("{:x}", Sha256::digest(s.as_bytes()))
}
fn checked(v: Value) -> Result<Value> {
    match text(&v["code"]) {
        "ok" => Ok(v),
        "denied" => Err("denied"),
        "login" => Err("login"),
        "subscription" => Err("subscription"),
        "limited" => Err("limited"),
        "missing" => Err("missing"),
        "starting" => Err("starting"),
        "cancelled" => Err("cancelled"),
        "timeout" => Err("timeout"),
        _ => Err("network"),
    }
}
fn valid_handle(v: &Value) -> bool {
    let s = text(v);
    s.len() == 24 && s.bytes().all(|c| c.is_ascii_hexdigit())
}
fn verified(page: &Value) -> Result<&[Value]> {
    let rows = page["rows"].as_array().ok_or("missing")?;
    if rows.len() > ROWS
        || rows.iter().any(|r| {
            let key = text(&r["identity"]);
            key.len() != 64
                || !key.bytes().all(|b| b.is_ascii_hexdigit())
                || !matches!(
                    text(&r["type"]),
                    "albums" | "artists" | "playlists" | "songs"
                )
                || text(&r["title"]).is_empty()
                || !r["available"].is_boolean()
        })
    {
        return Err("missing");
    }
    Ok(rows)
}
fn signature(page: &Value) -> Result<String> {
    let ordered: Vec<_> = verified(page)?
        .iter()
        .map(|r| (&r["identity"], &r["type"], &r["duration"], &r["available"]))
        .collect();
    Ok(digest(&json!([page["region"], ordered]).to_string()))
}

struct Page {
    query: Value,
    proof: String,
    signed: bool,
    next: Option<u64>,
    rows: Vec<Value>,
    parent: Option<(u64, usize)>,
    // Web handles are valid for one private player only.
    handles: Option<Vec<String>>,
}
fn player_handles(rows: &[Value]) -> Result<Vec<String>> {
    rows.iter()
        .map(|r| {
            if valid_handle(&r["ref"]) {
                Ok(text(&r["ref"]).into())
            } else {
                Err("missing")
            }
        })
        .collect()
}
type Bridge<'a> = dyn FnMut(Value) -> Result<Value> + 'a;
struct Engine {
    cache: Cache,
    api: Option<Api>,
    pages: HashMap<u64, Page>,
    serial: u64,
    region: String,
}
impl Engine {
    fn new(path: &str, scope: &str, config: &Value) -> Result<Self> {
        let api = Api::new(config)?;
        let cache = Cache::open(path, scope).map_err(|_| "cache")?;
        Ok(Self {
            cache,
            api,
            pages: HashMap::new(),
            serial: 0,
            region: String::new(),
        })
    }
    fn clear(&mut self) {
        self.pages.clear();
        self.region.clear();
        let _ = self.cache.clear();
    }
    fn locate(&self, local: &Value) -> Result<(u64, usize)> {
        let (page, row) = text(local).split_once(':').ok_or("missing")?;
        let p = page.parse().map_err(|_| "missing")?;
        let i = row.parse::<usize>().map_err(|_| "missing")?;
        self.pages
            .get(&p)
            .and_then(|v| v.rows.get(i))
            .ok_or("missing")?;
        Ok((p, i))
    }
    fn web_query(&mut self, q: &Value, bridge: &mut Bridge) -> Result<Value> {
        let mut req = q.clone();
        if q["kind"] == "children" {
            let (p, i) = self.locate(&q["ref"])?;
            self.bind(p, bridge)?;
            req["ref"] = json!(self.pages[&p].handles.as_ref().unwrap()[i]);
        }
        Ok(req)
    }
    fn bind(&mut self, p: u64, bridge: &mut Bridge) -> Result<()> {
        let page = self.pages.get(&p).ok_or("missing")?;
        if page.handles.is_some() {
            return Ok(());
        }
        let q = page.query.clone();
        let query = self.web_query(&q, bridge)?;
        let live = checked(bridge(query)?)?;
        if live["signed"] != true {
            self.clear();
            return Err("login");
        }
        if signature(&live)? != self.pages[&p].proof {
            self.clear();
            return Err("missing");
        }
        let handles = player_handles(verified(&live)?)?;
        self.pages.get_mut(&p).unwrap().handles = Some(handles);
        Ok(())
    }
    fn list(&mut self, query: &Value, bridge: &mut Bridge) -> Result<Value> {
        let mut q = query.clone();
        let kind = text(&query["kind"]);
        if !KINDS.contains(&kind) || query["offset"].as_u64().unwrap_or(0) > 1_000_000 {
            return Err("unsupported");
        }
        let refresh = q.as_object_mut().ok_or("missing")?.remove("refresh") == Some(json!(true));
        let parent = if kind == "children" {
            Some(self.locate(&q["ref"])?)
        } else {
            None
        };
        let parent_row = parent
            .map(|(p, i)| self.pages[&p].rows[i].clone())
            .unwrap_or(Value::Null);
        let mut cache_key = q.clone();
        if parent.is_some() {
            cache_key["ref"] = parent_row["identity"].clone()
        }
        let key = digest(&cache_key.to_string());
        let search = matches!(kind, "mine" | "find" | "findLists" | "findAlbums");
        // Search terms and private API resources are session-only.
        let stored = (!search && !refresh && self.api.is_none())
            .then(|| self.cache.get(&key))
            .flatten();
        let (raw, origin) = if let Some(stored) = stored {
            (stored, "cache")
        } else {
            let direct = match self.api.as_ref() {
                Some(api) if parent.is_none() || parent_row["id"].is_string() => {
                    api.list(&q, &parent_row)
                }
                _ => Err("bridge"),
            };
            match direct {
                Ok(page) => (page, "api"),
                Err("bridge") => {
                    let mut req = self.web_query(&q, bridge)?;
                    if refresh {
                        req["refresh"] = json!(true)
                    }
                    (checked(bridge(req)?)?, "player")
                }
                Err(e) => return Err(e),
            }
        };
        if origin == "player" && raw["signed"] != true {
            let had_private = self.pages.values().any(|p| p.signed);
            let _ = self.cache.clear();
            if had_private {
                self.clear();
                return Err("login");
            }
        }
        let region = text(&raw["region"]);
        if region.len() != 2 || !region.bytes().all(|c| c.is_ascii_lowercase()) {
            return Err("missing");
        }
        if !self.region.is_empty() && self.region != region {
            self.clear();
            return Err("missing");
        }
        self.region = region.to_owned();
        let proof = signature(&raw)?;
        let rows = verified(&raw)?;
        let handles = if origin == "player" {
            Some(player_handles(rows)?)
        } else {
            None
        };
        if origin == "player" && raw["signed"] == true && !search && self.api.is_none() {
            let ttl = match kind {
                "history" => 15,
                "songs" | "artists" | "albums" | "playlists" => 43200,
                _ => 600,
            };
            let _ = self.cache.put(&key, &raw, ttl);
        }
        self.serial += 1;
        let number = self.serial;
        let mut view = Vec::new();
        let mut entries = Vec::new();
        for (i, row) in rows.iter().enumerate() {
            let mut card = json!({"ref":format!("{number}:{i}")});
            for k in [
                "title",
                "type",
                "subtitle",
                "duration",
                "available",
                "color",
                "hasCover",
            ] {
                if !row[k].is_null() {
                    card[k] = row[k].clone()
                }
            }
            let id = text(&row["identity"]);
            if let Some(cover) = row["cover"].as_str() {
                card["cover"] = json!(cover);
                if raw["signed"] == true {
                    let _ = self.cache.save_image(id, cover);
                }
            } else if !refresh
                && raw["signed"] == true
                && let Some(art) = self.cache.image(id)
            {
                card["cover"] = json!(art)
            }
            if origin == "cache" && !card["cover"].is_string() {
                card["hasCover"] = json!(false)
            }
            view.push(card);
            let mut entry = row.clone();
            entry.as_object_mut().unwrap().remove("cover");
            entries.push(entry);
        }
        let more = raw["more"]
            .as_u64()
            .filter(|n| *n <= 1_000_000 && *n > q["offset"].as_u64().unwrap_or(0))
            .unwrap_or(0);
        self.pages.insert(
            number,
            Page {
                query: q,
                proof,
                signed: raw["signed"] == true,
                rows: entries,
                parent,
                handles,
                next: (more > 0).then_some(more),
            },
        );
        Ok(json!({"code":"ok","rows":view,"more":more,"origin":origin,"page":number}))
    }
    fn select(&mut self, local: &Value, bridge: &mut Bridge) -> Result<Value> {
        let (p, index) = self.locate(local)?;
        self.bind(p, bridge)?;
        let page = &self.pages[&p];
        let handles = page.handles.as_ref().ok_or("missing")?;
        let row = &page.rows[index];
        if row["available"] != true {
            return Err("unavailable");
        }
        let mut play = json!({"kind":"all","ref":handles[index]});
        if row["type"] == "songs" {
            play["kind"] = json!("play");
            let following: Vec<_> = page
                .rows
                .iter()
                .zip(handles)
                .skip(index + 1)
                .filter(|(r, _)| r["type"] == "songs" && r["available"] == true)
                .map(|(_, h)| h)
                .collect();
            if !following.is_empty() {
                play["following"] = json!(following)
            }
            let q = page.query.clone();
            if matches!(
                text(&q["kind"]),
                "songs" | "history" | "charts" | "find" | "mine" | "children"
            ) {
                let mut source = self.web_query(&q, bridge)?;
                if let Some(more) = self.pages[&p].next {
                    source["offset"] = json!(more);
                    play["source"] = source;
                }
            }
        }
        Ok(json!({"code":"ok","command":play}))
    }
    fn thumbs(&mut self, refs: &Value, response: &Value) -> Result<Value> {
        let refs = refs.as_array().ok_or("missing")?;
        if refs.is_empty() || refs.len() > 6 {
            return Err("missing");
        }
        let mut answer = json!({});
        let mut web = Vec::new();
        let mut images = Vec::new();
        for r in refs {
            let (p, i) = self.locate(r)?;
            let row = &self.pages[&p].rows[i];
            let key = text(&row["identity"]);
            let page = &self.pages[&p];
            if let Some(jpeg) = self
                .cache
                .image(key)
                .filter(|_| page.signed && row["hasCover"] != true)
            {
                answer[text(r)] = json!(jpeg);
            } else if let Some(t) = row["template"].as_str().filter(|s| !s.is_empty()) {
                images.push((text(r), key, t, row["type"] != "songs"));
            } else if let Some(handles) = &page.handles {
                let id = &handles[i];
                if response.is_null() {
                    if !web.contains(id) {
                        web.push(id.clone());
                    }
                } else if let Some(jpeg) = response[id].as_str() {
                    if page.signed {
                        let _ = self.cache.save_image(key, jpeg);
                    }
                    answer[text(r)] = json!(jpeg);
                }
            } else if page.signed
                && let Some(jpeg) = self.cache.image(key)
            {
                answer[text(r)] = json!(jpeg);
            }
        }
        // Let the host yield the pipe to play and navigation during Web I/O.
        if !web.is_empty() {
            return Ok(json!({"code":"ok","web":web}));
        }
        if let Some(api) = &self.api {
            for pair in images.chunks(2) {
                std::thread::scope(|scope| {
                    let workers: Vec<_> = pair
                        .iter()
                        .map(|&(r, key, t, tile)| (r, key, scope.spawn(move || api.cover(t, tile))))
                        .collect();
                    for (r, key, job) in workers {
                        if let Ok(Ok(jpeg)) = job.join() {
                            let _ = self.cache.save_image(key, &jpeg);
                            answer[r] = json!(jpeg);
                        }
                    }
                });
            }
        }
        Ok(json!({"code":"ok","covers":answer}))
    }
    fn run(&mut self, cmd: Value, bridge: &mut Bridge) -> Result<Value> {
        match text(&cmd["op"]) {
            "list" => self.list(&cmd["query"], bridge),
            "prime" => {
                let page = cmd["page"].as_u64().ok_or("missing")?;
                self.bind(page, bridge)?;
                Ok(json!({"code":"ok"}))
            }
            "select" => self.select(&cmd["ref"], bridge),
            "thumbs" => self.thumbs(&cmd["refs"], &cmd["covers"]),
            "keep" => {
                let mut keep = std::collections::HashSet::new();
                for key in cmd["pages"].as_array().ok_or("missing")? {
                    let mut next = key.as_u64();
                    while let Some(p) = next {
                        if !keep.insert(p) {
                            break;
                        }
                        next = self.pages.get(&p).and_then(|v| v.parent.map(|(n, _)| n));
                    }
                }
                self.pages.retain(|k, _| keep.contains(k));
                Ok(json!({"code":"ok"}))
            }
            "clear" => {
                self.clear();
                Ok(json!({"code":"ok"}))
            }
            _ => Err("unsupported"),
        }
    }
}

fn receive(input: &mut impl BufRead) -> Result<Value> {
    let mut line = Vec::new();
    input
        .take(512 * 1024)
        .read_until(b'\n', &mut line)
        .map_err(|_| "io")?;
    if line.last() != Some(&b'\n') {
        return Err("io");
    }
    serde_json::from_slice(&line).map_err(|_| "invalid")
}
fn send(value: &Value) -> Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")
        .and_then(|_| out.flush())
        .map_err(|_| "io")
}
fn serve() -> Result<()> {
    let mut input = io::stdin().lock();
    let init = receive(&mut input)?;
    let path = std::env::args().nth(1).unwrap_or(":memory:".to_owned());
    let mut engine = Engine::new(&path, text(&init["scope"]), &init["config"])?;
    drop(init);
    send(&json!({"code":"ok"}))?;
    while let Ok(cmd) = receive(&mut input) {
        if cmd["op"] == "close" {
            engine
                .cache
                .seal(text(&cmd["scope"]))
                .map_err(|_| "cache")?;
            return send(&json!({"code":"ok"}));
        }
        // Suspend a player read at the pipe boundary. A selection from an
        // already verified page can pass a slow search or refresh. Recheck
        // the parent and the exact query before accepting each response.
        let mut cmd = cmd;
        let mut reply = cmd.as_object_mut().and_then(|m| m.remove("reply"));
        let mut pending = None;
        let result = engine.run(cmd, &mut |request| {
            if let Some(mut value) = reply.take() {
                if value["query"] != request {
                    return Err("cancelled");
                }
                return Ok(value["result"].take());
            }
            pending = Some(request);
            Err("pending")
        });
        if let Some(query) = pending {
            send(&json!({"ask":query}))?;
            continue;
        }
        if matches!(result, Err("denied" | "login" | "subscription")) {
            engine.clear()
        }
        send(&result.unwrap_or_else(|code| json!({"code":code})))?;
    }
    Ok(())
}
fn main() {
    if let Err(code) = serve() {
        let _ = send(&json!({"code":code}));
        std::process::exit(1)
    }
}
