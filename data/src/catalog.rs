//! Fixed Apple Music API operations. No playback URLs or browser storage.
use super::{Result, digest, text};
use base64::{Engine, engine::general_purpose::STANDARD};
use image::{ImageReader, Limits, codecs::jpeg::JpegEncoder};
use serde_json::{Value, json};
use std::{
    io::{Cursor, Read},
    time::Duration,
};
use url::Url;

pub(crate) const ROWS: usize = 12;
pub(crate) const KINDS: &[&str] = &[
    "songs",
    "albums",
    "artists",
    "playlists",
    "recent",
    "history",
    "charts",
    "mine",
    "find",
    "findAlbums",
    "findLists",
    "children",
];

pub(crate) fn valid_id(id: &str) -> bool {
    !matches!(id, "" | "." | "..")
        && id.len() <= 128
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-'))
}

fn clean(s: &str, n: usize) -> String {
    s.chars()
        .filter(|c| {
            !c.is_control() && !matches!(*c, '\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
        })
        .take(n)
        .collect::<String>()
        .trim()
        .to_string()
}

fn media(kind: &str) -> Result<&str> {
    match kind.strip_prefix("library-").unwrap_or(kind) {
        g @ ("artists" | "albums" | "playlists" | "songs") => Ok(g),
        _ => Err("unsupported"),
    }
}

pub(crate) struct Api {
    agent: ureq::Agent,
    region: String,
    developer: String,
    user: String,
}

impl Api {
    pub fn new(config: &Value) -> Result<Option<Self>> {
        if config.is_null() {
            return Ok(None);
        }
        let region = text(&config["storefront"]);
        let developer = text(&config["developerToken"]);
        let user = text(&config["musicUserToken"]);
        if region.len() != 2
            || !region.bytes().all(|b| b.is_ascii_lowercase())
            || developer.is_empty()
            || [developer, user]
                .iter()
                .any(|s| s.len() > 16384 || !s.bytes().all(|c| c.is_ascii_graphic()))
        {
            return Err("configuration");
        }
        Ok(Some(Self {
            agent: ureq::AgentBuilder::new()
                .redirects(0)
                .timeout(Duration::from_secs(9))
                .build(),
            region: region.into(),
            developer: developer.into(),
            user: user.into(),
        }))
    }

    fn route(&self, q: &Value, parent: &Value) -> Result<Url> {
        let k = text(&q["kind"]);
        let library = "/v1/me/library";
        let catalog = format!("/v1/catalog/{}", self.region);
        let mut types = None;
        let mut search = false;
        let path = match k {
            "songs" | "albums" | "artists" | "playlists" => format!("{library}/{k}"),
            "recent" => format!("{library}/recently-added"),
            "history" => "/v1/me/recent/played/tracks".into(),
            "charts" => {
                types = Some("songs");
                format!("{catalog}/charts")
            }
            "find" | "findAlbums" | "findLists" | "mine" => {
                search = true;
                types = Some(match k {
                    "mine" => "library-songs",
                    "findAlbums" => "albums",
                    "findLists" => "playlists",
                    _ => "songs",
                });
                let base = if k == "mine" { library } else { &catalog };
                format!("{base}/search")
            }
            "children" => {
                let kind = text(&parent["resource"]);
                let id = text(&parent["id"]);
                let group = media(kind)?;
                if group == "songs" || !valid_id(id) {
                    return Err("missing");
                }
                let base = if kind.starts_with("library-") {
                    library
                } else {
                    &catalog
                };
                let rel = if group == "artists" {
                    "albums"
                } else {
                    "tracks"
                };
                format!("{base}/{group}/{id}/{rel}")
            }
            _ => return Err("unsupported"),
        };
        if path.starts_with("/v1/me/") && self.user.is_empty() {
            return Err("bridge");
        }
        let mut url = Url::parse("https://api.music.apple.com/").unwrap();
        url.set_path(&path);
        let mut params = url.query_pairs_mut();
        params
            .append_pair("limit", "12")
            .append_pair("offset", &q["offset"].as_u64().unwrap_or(0).to_string());
        if let Some(group) = types {
            params.append_pair("types", group);
        }
        if search {
            let term = text(&q["term"]).trim();
            if term.is_empty() {
                return Err("missing");
            }
            params.append_pair("term", term);
        }
        drop(params);
        Ok(url)
    }

    pub fn list(&self, q: &Value, parent: &Value) -> Result<Value> {
        let url = self.route(q, parent)?;
        let mut request = self
            .agent
            .get(url.as_str())
            .set("Authorization", &format!("Bearer {}", self.developer))
            .set("Accept", "application/json");
        if url.path().starts_with("/v1/me/") {
            request = request.set("Music-User-Token", &self.user);
        }
        let reply = request.call().map_err(|e| match e {
            ureq::Error::Status(401 | 403, _) => "denied",
            ureq::Error::Status(429, _) => "limited",
            ureq::Error::Status(404, _) => "missing",
            _ => "network",
        })?;
        if reply.status() != 200 {
            return Err("network");
        }
        let bytes = bounded(reply.into_reader(), 4 * 1024 * 1024)?;
        let doc: Value = serde_json::from_slice(&bytes).map_err(|_| "network")?;
        decode_page(&doc, q, &self.region)
    }

    pub fn cover(&self, template: &str, tile: bool) -> Result<String> {
        let url = cover_url(template, tile)?;
        // A separate unauthenticated request, no redirects or forwarded credentials.
        let reply = self
            .agent
            .get(url.as_str())
            .timeout(Duration::from_millis(1800))
            .call()
            .map_err(|_| "network")?;
        if reply.status() != 200 {
            return Err("network");
        }
        thumbnail(&bounded(reply.into_reader(), 256 * 1024)?, tile)
    }
}

fn bounded(reader: impl Read, max: usize) -> Result<Vec<u8>> {
    let mut buf = Vec::new();
    reader
        .take(max as u64 + 1)
        .read_to_end(&mut buf)
        .map_err(|_| "network")?;
    if buf.len() > max {
        return Err("limited");
    }
    Ok(buf)
}

fn cover_url(template: &str, tile: bool) -> Result<Url> {
    if template.len() > 1200 {
        return Err("missing");
    }
    let size = if tile { "224" } else { "112" };
    let rendered = template
        .replace("{w}", size)
        .replace("{h}", size)
        .replace("{f}", "jpg");
    let url = Url::parse(&rendered).map_err(|_| "missing")?;
    if url.scheme() != "https"
        || !url.host_str().is_some_and(|h| h.ends_with(".mzstatic.com"))
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
        || !url.path().starts_with("/image/thumb/")
        || !url
            .path()
            .rsplit('/')
            .next()
            .unwrap_or("")
            .starts_with(&format!("{size}x{size}"))
    {
        return Err("missing");
    }
    Ok(url)
}

fn thumbnail(bytes: &[u8], tile: bool) -> Result<String> {
    let mut reader = ImageReader::new(Cursor::new(bytes))
        .with_guessed_format()
        .map_err(|_| "missing")?;
    let mut limits = Limits::default();
    limits.max_image_width = Some(512);
    limits.max_image_height = Some(512);
    limits.max_alloc = Some(8 * 1024 * 1024);
    reader.limits(limits);
    let decoded = reader.decode().map_err(|_| "missing")?;
    for side in [if tile { 208 } else { 96 }, 80, 64] {
        let pixels = decoded.thumbnail(side, side).to_rgb8();
        let mut jpeg = Vec::new();
        JpegEncoder::new_with_quality(&mut jpeg, 76)
            .encode_image(&pixels)
            .map_err(|_| "missing")?;
        if jpeg.len() <= if tile { 11000 } else { 4800 } {
            return Ok(format!("data:image/jpeg;base64,{}", STANDARD.encode(jpeg)));
        }
    }
    Err("limited")
}

fn decode_page(doc: &Value, q: &Value, region: &str) -> Result<Value> {
    let k = text(&q["kind"]);
    let page = match k {
        "charts" => &doc["results"]["songs"][0],
        "find" => &doc["results"]["songs"],
        "findAlbums" => &doc["results"]["albums"],
        "findLists" => &doc["results"]["playlists"],
        "mine" => &doc["results"]["library-songs"],
        _ => doc,
    };
    let empty = Vec::new();
    let rows = match page["data"].as_array() {
        Some(a) => a,
        None if page.is_null() && doc["results"].is_object() => &empty,
        _ => return Err("network"),
    };
    let mut cards = Vec::new();
    for r in rows.iter().take(ROWS) {
        let kind = text(&r["type"]);
        let id = text(&r["id"]);
        let Ok(group) = media(kind) else { continue };
        let a = &r["attributes"];
        let title = clean(text(&a["name"]), 110);
        if !valid_id(id) || title.is_empty() {
            continue;
        }
        let subtitle = clean(
            a["artistName"].as_str().unwrap_or(text(&a["curatorName"])),
            100,
        );
        let image = text(&a["artwork"]["url"]);
        let template = if cover_url(image, group != "songs").is_ok() {
            image
        } else {
            ""
        };
        cards.push(json!({"type":group,"title":title,"subtitle":subtitle,
            "duration": (a["durationInMillis"].as_u64().unwrap_or(0).min(604800000)+500)/1000,
            "available":group!="songs" || a["playParams"].is_object() || a["previews"].as_array().is_some_and(|v|!v.is_empty()),
            "color":text(&a["artwork"]["bgColor"]).chars().filter(char::is_ascii_hexdigit).take(6).collect::<String>(),
            "hasCover":!template.is_empty(), "identity":digest(&format!("{kind}/{id}")),
            "id":id,"resource":kind,"template":template}));
    }
    let offset = q["offset"].as_u64().unwrap_or(0);
    // Never follow a server-supplied URL. Only advance the numeric cursor.
    let more = if !rows.is_empty() && !text(&page["next"]).is_empty() {
        Url::parse("https://api.music.apple.com")
            .unwrap()
            .join(text(&page["next"]))
            .ok()
            .and_then(|url| {
                url.query_pairs()
                    .find(|(k, _)| k == "offset")?
                    .1
                    .parse::<u64>()
                    .ok()
            })
            .filter(|&n| n > offset && n <= offset + ROWS as u64)
            .unwrap_or(offset + rows.len().min(ROWS) as u64)
    } else {
        0
    };
    Ok(json!({"region":region,"code":"ok","signed":true,"rows":cards,"more":more}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fixed_routes_and_permissions() {
        let api = Api::new(&json!({"storefront":"jp","developerToken":"test"}))
            .unwrap()
            .unwrap();
        assert_eq!(
            api.route(&json!({"kind":"songs"}), &Value::Null),
            Err("bridge")
        );
        let u = api
            .route(
                &json!({"kind":"find","term":"雨 & +","offset":12}),
                &Value::Null,
            )
            .unwrap();
        assert_eq!(u.path(), "/v1/catalog/jp/search");
        assert_eq!(
            u.query_pairs().find(|(k, _)| k == "term").unwrap().1,
            "雨 & +"
        );
        assert!(
            api.route(
                &json!({"kind":"children"}),
                &json!({"id":"../me","resource":"albums"})
            )
            .is_err()
        );
        let u = api
            .route(
                &json!({"kind":"children"}),
                &json!({"id":"a","resource":"artists"}),
            )
            .unwrap();
        assert_eq!(u.path(), "/v1/catalog/jp/artists/a/albums");
    }
    #[test]
    fn metadata_only_and_bounded_cursor() {
        let doc = json!({"results":{"library-songs":{"next":"https://invalid.example/?offset=999","data":[
            {"id":"i.x","type":"library-songs","attributes":{"name":"Coast","durationInMillis":34500,"playParams":{},"url":"ignored"}},
            {"id":"../bad","type":"songs","attributes":{"name":"skip"}}]}}});
        let p = decode_page(&doc, &json!({"kind":"mine"}), "us").unwrap();
        assert_eq!(p["more"], 2);
        assert_eq!(p["rows"][0]["identity"], digest("library-songs/i.x"));
        assert_eq!(p["rows"][0]["duration"], 35);
        assert_eq!(p["rows"].as_array().unwrap().len(), 1);
        assert!(!p.to_string().contains("ignored"));
    }
    #[test]
    fn artwork_is_bounded_and_unauthenticated() {
        let u = "https://is1-ssl.mzstatic.com/image/thumb/album/{w}x{h}bb.jpg";
        assert!(
            cover_url(u, false)
                .unwrap()
                .path()
                .ends_with("112x112bb.jpg")
        );
        for bad in [
            u.replace("https:", "http:"),
            u.replace(".com/", ".com.example/"),
            format!("{u}?ignored"),
            u.replace("//", "//user@"),
        ] {
            assert!(cover_url(&bad, false).is_err());
        }
        assert_eq!(bounded(&b"abc"[..], 2), Err("limited"));
        assert!(thumbnail(b"invalid", false).is_err());
    }
}
