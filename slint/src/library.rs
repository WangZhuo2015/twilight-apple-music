use serde_json::{Value, json};
use std::path::Path;
pub type Result<T> = std::result::Result<T, &'static str>;

pub fn xml(path: &Path) -> Result<Value> {
    let plist = plist::Value::from_file(path).map_err(|_| "无法读取资料库 XML")?;
    let tracks = plist
        .as_dictionary()
        .and_then(|x| x.get("Tracks"))
        .and_then(|x| x.as_dictionary())
        .ok_or("请使用音乐 App 导出的资料库 XML")?;
    let mut rows = Vec::new();
    for (_, item) in tracks {
        let Some(d) = item.as_dictionary() else {
            continue;
        };
        if d.contains_key("Video Kind")
            || d.get("Has Video").and_then(|v| v.as_boolean()) == Some(true)
        {
            continue;
        }
        let s = |key: &str| d.get(key).and_then(|v| v.as_string()).unwrap_or("");
        if s("Name").is_empty() {
            continue;
        }
        let duration = d
            .get("Total Time")
            .and_then(|v| v.as_unsigned_integer())
            .unwrap_or_default()
            / 1000;
        rows.push(json!([s("Name"), s("Artist"), s("Album"), duration]));
    }
    if rows.is_empty() {
        return Err("资料库中没有可浏览的歌曲");
    }
    Ok(json!({"rows":rows,"mode":"xml"}))
}

pub fn request(op: &str, arg: &str) -> Result<Value> {
    #[cfg(target_os = "macos")]
    {
        use std::process::Command;
        if op == "xml" {
            let o=Command::new("/usr/bin/osascript").args(["-e","POSIX path of (choose file with prompt \"选择音乐资料库 XML\" of type {\"public.xml\"})"]).output().map_err(|_|"无法打开文件选择器")?;
            if !o.status.success() {
                return Err("");
            }
            return xml(Path::new(
                std::str::from_utf8(&o.stdout)
                    .map_err(|_| "文件路径无效")?
                    .trim_end(),
            ));
        }
        let out = Command::new("/usr/bin/osascript")
            .args([
                "-l",
                "JavaScript",
                "-e",
                include_str!("music.js"),
                "--",
                op,
                arg,
            ])
            .output()
            .map_err(|_| "无法打开 macOS 音乐")?;
        if !out.status.success() {
            return Err("未能访问音乐，请检查自动化权限并重试");
        }
        let data: Value = serde_json::from_slice(&out.stdout).map_err(|_| "无法读取音乐状态")?;
        if data["rows"].as_array().is_some_and(|a| a.is_empty()) {
            return Err("音乐资料库为空");
        }
        if data["error"] == true {
            return Err("曲目已更改，请重新连接音乐");
        }
        Ok(data)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (op, arg);
        Err("请使用 --library 指定本地 XML")
    }
}

pub fn lrc(text: &str) -> Vec<(f32, String)> {
    let mut out = Vec::new();
    for line in text.lines() {
        let mut times = vec![];
        let mut rest = line.trim().trim_start_matches('\u{feff}');
        while let Some((tag, body)) = rest.strip_prefix('[').and_then(|s| s.split_once(']')) {
            let Some((m, s)) = tag.split_once(':') else {
                break;
            };
            let (Ok(m), Ok(s)) = (m.parse::<u32>(), s.parse::<f32>()) else {
                break;
            };
            if !(0.0..60.).contains(&s) {
                break;
            }
            times.push(m as f32 * 60. + s);
            rest = body;
        }
        if !rest.trim().is_empty() {
            for t in times {
                out.push((t, rest.trim().to_string()));
            }
        }
    }
    out.sort_by(|a, b| a.0.total_cmp(&b.0));
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn times() {
        assert_eq!(
            lrc("[00:04.08]B\n[00:01][00:03]A\n[ar:x]y\n[00:NaN]x"),
            [(1., "A".into()), (3., "A".into()), (4.08, "B".into())]
        );
    }
    #[test]
    fn data_boundary() {
        let f = std::env::temp_dir().join(format!("music-{}.xml", std::process::id()));
        let mut file = std::fs::File::create_new(&f).unwrap();
        use std::io::Write;
        file.write_all(br#"<plist version="1.0"><dict><key>Tracks</key><dict><key>10</key><dict><key>Name</key><string>test</string><key>Location</key><string>private</string><key>Total Time</key><integer>123456</integer></dict></dict></dict></plist>"#).unwrap();
        let result = xml(&f);
        std::fs::remove_file(f).unwrap();
        let result = result.unwrap();
        assert_eq!(result["rows"][0], json!(["test", "", "", 123]));
        assert!(!result.to_string().contains("private"));
    }
}
