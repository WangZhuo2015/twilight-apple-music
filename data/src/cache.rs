//! Per-profile preview cache. No browser references, credentials, media,
//! search text, remote URLs or API identifiers belong in SQLite.
use super::{Result, text};
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::{Value, json};

pub struct Cache(Connection);
impl Cache {
    pub fn open(path: &str, scope: &str) -> rusqlite::Result<Self> {
        let db = Connection::open(path)?;
        db.execute_batch(
            "
           PRAGMA journal_mode=MEMORY;
           PRAGMA temp_store=MEMORY;
           PRAGMA secure_delete=ON;
           PRAGMA trusted_schema=OFF;
           PRAGMA cache_size=-512;
           CREATE TABLE IF NOT EXISTS seal(scope TEXT PRIMARY KEY);
           CREATE TABLE IF NOT EXISTS pages(key TEXT PRIMARY KEY, expires INTEGER, page TEXT);
           CREATE TABLE IF NOT EXISTS art(key TEXT PRIMARY KEY, expires INTEGER, jpeg TEXT);
        ",
        )?;
        let cache = Self(db);
        let saved: Option<String> = cache
            .0
            .query_row("SELECT scope FROM seal", [], |r| r.get(0))
            .optional()?;
        // Opening consumes the seal. A crash, account change or unclean
        // shutdown forces a fresh signed read on the next launch.
        cache.0.execute("DELETE FROM seal", [])?;
        if scope.is_empty() || saved.as_deref() != Some(scope) {
            cache.clear()?
        }
        cache
            .0
            .execute("DELETE FROM pages WHERE expires<=unixepoch()", [])?;
        cache
            .0
            .execute("DELETE FROM art WHERE expires<=unixepoch()", [])?;
        Ok(cache)
    }
    pub fn seal(&self, scope: &str) -> rusqlite::Result<()> {
        if !scope.is_empty() {
            self.0.execute("INSERT INTO seal VALUES(?)", [scope])?;
        }
        Ok(())
    }
    pub fn clear(&self) -> rusqlite::Result<()> {
        self.0
            .execute_batch("DELETE FROM pages; DELETE FROM art; DELETE FROM seal;")
    }
    pub fn get(&self, key: &str) -> Option<Value> {
        let s: String = self
            .0
            .query_row(
                "SELECT page FROM pages WHERE key=? AND expires>unixepoch()",
                [key],
                |r| r.get(0),
            )
            .ok()?;
        serde_json::from_str(&s).ok()
    }
    pub fn image(&self, key: &str) -> Option<String> {
        self.0
            .query_row(
                "SELECT jpeg FROM art WHERE key=? AND expires>unixepoch()",
                [key],
                |r| r.get(0),
            )
            .ok()
    }
    pub fn save_image(&self, key: &str, jpeg: &str) -> rusqlite::Result<()> {
        if key.len() == 64 && jpeg.starts_with("data:image/jpeg;base64,/9j/") && jpeg.len() <= 15000
        {
            self.0.execute(
                "INSERT OR REPLACE INTO art VALUES(?,unixepoch()+43200,?)",
                [key, jpeg],
            )?;
            self.0.execute("DELETE FROM art WHERE rowid IN (SELECT rowid FROM art ORDER BY rowid DESC LIMIT -1 OFFSET 256)",[])?;
        }
        Ok(())
    }
    pub fn put(&self, key: &str, page: &Value, ttl: i64) -> Result<()> {
        let rows = page["rows"].as_array().ok_or("missing")?;
        let mut snapshot = json!({"rows":[],"region":page["region"],"more":page["more"],"signed":true,"code":"ok"});
        for r in rows {
            if text(&r["identity"]).len() != 64 {
                return Err("missing");
            }
            let mut card = json!({});
            for field in [
                "title",
                "type",
                "subtitle",
                "duration",
                "identity",
                "available",
                "color",
                "hasCover",
            ] {
                if !r[field].is_null() {
                    card[field] = r[field].clone();
                }
            }
            snapshot["rows"].as_array_mut().unwrap().push(card);
        }
        self.0
            .execute(
                "INSERT OR REPLACE INTO pages VALUES(?,unixepoch()+?,?)",
                params![key, ttl, snapshot.to_string()],
            )
            .map_err(|_| "cache")?;
        self.0.execute("DELETE FROM pages WHERE rowid IN (SELECT rowid FROM pages ORDER BY rowid DESC LIMIT -1 OFFSET 96)",[]).map_err(|_|"cache")?;
        Ok(())
    }
}
