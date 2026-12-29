//! Browser-independent, single-owner client for amcore protocol v1.
//! Keep the blocking client on the transport worker, off the UI thread.
use serde_json::{Value, json};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

const LIMIT: u64 = 65536;
const TIMEOUT: Duration = Duration::from_secs(4);

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Error {
    Transport,
    Timeout,
    Protocol,
    MissingHelper,
    NeedsSignIn,
    Setup,
    Unsupported,
    UnsafeVolume,
    Busy,
    Invalid,
    Unavailable,
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub struct Capabilities {
    pub helper_present: bool,
    pub session_present: bool,
    pub alac: bool,
    pub aac: bool,
}

impl Capabilities {
    /// A positive result only means the prerequisites are present.
    pub fn check(&self) -> Result<(), Error> {
        if !self.helper_present {
            return Err(Error::MissingHelper);
        }
        if !self.session_present {
            return Err(Error::NeedsSignIn);
        }
        if !self.alac {
            return Err(Error::Unsupported);
        }
        Ok(())
    }
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Status {
    Idle,
    Buffering,
    Playing,
    Paused,
    Ended,
    Error,
}

#[derive(Clone, Copy)]
pub struct State {
    pub status: Status,
    track_id: Option<u64>,
    pub position_ms: u64,
    pub duration_ms: u64,
    pub volume: f64,
}

impl State {
    /// No track identifiers in diagnostics or debug logs.
    pub fn playing_track(&self, requested: u64) -> bool {
        requested != 0
            && self.track_id == Some(requested)
            && self.status == Status::Playing
            && self.duration_ms > 0
            && self.position_ms <= self.duration_ms
            && self.volume > 0.0
    }
}

/// Track the first playing state and confirm clock movement on the same track.
/// Times are relative to the start of the request, not speaker output times.
pub struct PlaybackTiming {
    requested: u64,
    first: Option<(Duration, u64)>,
}
impl PlaybackTiming {
    pub fn new(requested: u64) -> Self {
        Self {
            requested,
            first: None,
        }
    }

    pub fn observe(&mut self, elapsed: Duration, state: State) -> Option<(Duration, Duration)> {
        if !state.playing_track(self.requested) {
            self.first = None;
            return None;
        }
        let (at, pos) = *self.first.get_or_insert((elapsed, state.position_ms));
        if elapsed < at || state.position_ms < pos {
            self.first = Some((elapsed, state.position_ms));
            return None;
        }
        (state.position_ms - pos >= 1000).then_some((at, elapsed))
    }
}

fn reply(raw: &[u8], id: u64) -> Result<Value, Error> {
    let v: Value = serde_json::from_slice(raw).map_err(|_| Error::Protocol)?;
    if v["id"].as_u64() != Some(id) {
        return Err(Error::Protocol);
    }
    match v["ok"].as_bool() {
        Some(true) => v.get("result").cloned().ok_or(Error::Protocol),
        Some(false) => Err(match v["error"]["code"].as_str() {
            Some("signIn") => Error::NeedsSignIn,
            Some("setup") => Error::Setup,
            Some("unsupported") => Error::Unsupported,
            Some("busy") => Error::Busy,
            Some("invalid") => Error::Invalid,
            Some("unavailable") => Error::Unavailable,
            _ => Error::Protocol,
        }),
        None => Err(Error::Protocol),
    }
}

fn decode_state(v: &Value) -> Result<State, Error> {
    let status = match v["status"].as_str() {
        Some("idle") => Status::Idle,
        Some("buffering") => Status::Buffering,
        Some("playing") => Status::Playing,
        Some("paused") => Status::Paused,
        Some("ended") => Status::Ended,
        Some("error") => Status::Error,
        _ => return Err(Error::Protocol),
    };
    let volume = v["volume"].as_f64().ok_or(Error::UnsafeVolume)?;
    if !(0.0..=1.0).contains(&volume) {
        return Err(Error::UnsafeVolume);
    }
    Ok(State {
        status,
        track_id: v["trackId"].as_str().and_then(|id| id.parse().ok()),
        volume,
        position_ms: v["position"].as_u64().unwrap_or_default(),
        duration_ms: v["duration"].as_u64().unwrap_or_default(),
    })
}

pub struct Client {
    child: Child,
    lines: Receiver<Vec<u8>>,
    id: u64,
    finished: bool,
}

impl Client {
    /// Spawn a fresh service. Only this child's gain is changed.
    pub fn open(executable: &Path) -> Result<Self, Error> {
        let mut child = Command::new(executable)
            .arg("serve")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| Error::Transport)?;
        let mut input = BufReader::new(child.stdout.take().unwrap());
        let (tx, lines) = mpsc::sync_channel(1);
        let mut client = Self {
            child,
            lines,
            id: 0,
            finished: false,
        };
        std::thread::Builder::new()
            .spawn(move || {
                loop {
                    let mut buf = Vec::new();
                    if input
                        .by_ref()
                        .take(LIMIT + 1)
                        .read_until(b'\n', &mut buf)
                        .is_err()
                        || buf.len() > LIMIT as usize
                        || !buf.ends_with(b"\n")
                        || tx.send(buf).is_err()
                    {
                        break;
                    }
                }
            })
            .map_err(|_| Error::Transport)?;
        let hello = client.call("hello", json!({}))?;
        if hello["protocol"].as_u64() != Some(1) {
            return Err(Error::Unsupported);
        }
        client.call("volume", json!({"percent":1}))?;
        client.state()?;
        Ok(client)
    }

    fn call(&mut self, method: &str, params: Value) -> Result<Value, Error> {
        if self.finished {
            return Err(Error::Transport);
        }
        self.id += 1;
        let request = json!({"id":self.id,"method":method,"params":params});
        let result = (|| {
            let pipe = self.child.stdin.as_mut().ok_or(Error::Transport)?;
            writeln!(pipe, "{request}").map_err(|_| Error::Transport)?;
            let line = self.lines.recv_timeout(TIMEOUT).map_err(|e| match e {
                mpsc::RecvTimeoutError::Timeout => Error::Timeout,
                _ => Error::Transport,
            })?;
            reply(&line, self.id)
        })();
        if matches!(
            result,
            Err(Error::Timeout | Error::Transport | Error::Protocol)
        ) {
            self.terminate();
        }
        result
    }

    pub fn capabilities(&mut self) -> Result<Capabilities, Error> {
        let hello = self.call("hello", json!({}))?;
        let formats = hello["formats"].as_array().ok_or(Error::Protocol)?;
        let d = self.call("doctor", json!({}))?;
        Ok(Capabilities {
            helper_present: d["helperPresent"].as_bool().ok_or(Error::Protocol)?,
            session_present: d["sessionPresent"].as_bool().ok_or(Error::Protocol)?,
            alac: formats.iter().any(|s| s == "alac"),
            aac: formats.iter().any(|s| s == "aac"),
        })
    }
    pub fn state(&mut self) -> Result<State, Error> {
        let result = decode_state(&self.call("state", json!({}))?);
        if result.is_err() {
            self.terminate();
        }
        result
    }

    /// Control an existing authorized native library. An acknowledgement may
    /// only mean buffering. No credential handling or web fallback.
    pub fn play(&mut self, track_id: u64, next: Option<u64>) -> Result<State, Error> {
        if track_id == 0 || next == Some(0) {
            return Err(Error::Invalid);
        }
        self.capabilities()?.check()?;
        self.state()?;
        let mut params = json!({"trackId":track_id.to_string(),"quality":"lossless"});
        if let Some(id) = next {
            params["nextTrackId"] = Value::String(id.to_string());
        }
        self.call("play", params)?;
        self.state()
    }

    pub fn pause(&mut self) -> Result<(), Error> {
        self.call("pause", json!({})).map(drop)
    }
    pub fn resume(&mut self) -> Result<(), Error> {
        self.capabilities()?.check()?;
        self.state()?;
        self.call("resume", json!({})).map(drop)
    }
    pub fn stop(&mut self) -> Result<(), Error> {
        self.call("stop", json!({})).map(drop)
    }

    pub fn close(mut self) -> Result<(), Error> {
        self.call("close", json!({}))?;
        self.child.stdin.take();
        let deadline = Instant::now() + TIMEOUT;
        loop {
            if let Some(code) = self.child.try_wait().map_err(|_| Error::Transport)? {
                self.finished = true;
                return if code.success() {
                    Ok(())
                } else {
                    Err(Error::Transport)
                };
            }
            if Instant::now() >= deadline {
                return Err(Error::Timeout);
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    }
    fn terminate(&mut self) {
        if !self.finished {
            self.child.stdin.take();
            let _ = self.child.kill();
            let _ = self.child.wait();
            self.finished = true;
        }
    }
}
impl Drop for Client {
    fn drop(&mut self) {
        self.terminate();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prerequisite_checks_are_independent() {
        let mut caps = Capabilities {
            alac: true,
            aac: false,
            helper_present: false,
            session_present: true,
        };
        assert_eq!(caps.check(), Err(Error::MissingHelper));
        caps.helper_present = true;
        caps.session_present = false;
        assert_eq!(caps.check(), Err(Error::NeedsSignIn));
        caps.session_present = true;
        assert_eq!(caps.check(), Ok(()));
    }

    #[test]
    fn response_ids_and_errors_are_checked() {
        let data = br#"{"id":7,"ok":true,"result":{"status":"idle"}}"#;
        assert_eq!(reply(data, 8), Err(Error::Protocol));
        assert_eq!(reply(data, 7).unwrap()["status"], "idle");
        let denied = br#"{"id":7,"ok":false,"error":{"code":"signIn","message":"private"}}"#;
        assert_eq!(reply(denied, 7), Err(Error::NeedsSignIn));
        assert_eq!(reply(b"{}", 7), Err(Error::Protocol));
    }

    #[test]
    fn missing_or_high_volume_is_rejected() {
        for v in [Value::Null, json!(-1), json!(1.1), json!(100)] {
            assert!(matches!(
                decode_state(&json!({"status":"idle","volume":v})),
                Err(Error::UnsafeVolume)
            ));
        }
    }

    #[test]
    fn buffering_stale_and_static_clocks_do_not_count() {
        let mut timing = PlaybackTiming::new(2);
        let mut state = decode_state(&json!({"status":"playing","trackId":"1","volume":1,
            "duration":200000,"position":45000}))
        .unwrap();
        let ms = Duration::from_millis;
        assert_eq!(timing.observe(ms(10), state), None);
        state.track_id = Some(2);
        state.status = Status::Buffering;
        assert_eq!(timing.observe(ms(100), state), None);
        state.status = Status::Playing;
        state.position_ms = 0;
        assert_eq!(timing.observe(ms(700), state), None);
        assert_eq!(timing.observe(ms(900), state), None);
        state.position_ms = 1000;
        assert_eq!(timing.observe(ms(1700), state), Some((ms(700), ms(1700))));
        state.position_ms = 1;
        assert_eq!(timing.observe(ms(1800), state), None);
        state.volume = 0.0;
        assert_eq!(timing.observe(ms(3000), state), None);
    }
}
