// Isolated tests. No framebuffer, account, microphone or device input access.
use super::*;
use slint::platform::{
    self, Platform, PointerEventButton, WindowAdapter, WindowEvent,
    software_renderer::{MinimalSoftwareWindow, RenderingRotation, RepaintBufferType},
};
use slint::{LogicalPosition, PhysicalSize, Rgb8Pixel, SharedPixelBuffer};
use std::path::Path;
pub fn save(path: &str, w: u32, h: u32, kind: png::ColorType, bytes: &[u8]) {
    let file = std::fs::File::create_new(path).unwrap();
    let mut enc = png::Encoder::new(std::io::BufWriter::new(file), w, h);
    enc.set_color(kind);
    enc.set_depth(png::BitDepth::Eight);
    enc.write_header().unwrap().write_image_data(bytes).unwrap();
}
struct Display(Rc<MinimalSoftwareWindow>);
impl Platform for Display {
    fn create_window_adapter(&self) -> Result<Rc<dyn WindowAdapter>, slint::PlatformError> {
        Ok(self.0.clone())
    }
}
#[cfg(target_os = "linux")]
fn fonts() {
    use slint::fontique_012::{fontique, set_shared_collection};
    let mut catalog = fontique::Collection::new(fontique::CollectionOptions {
        shared: true,
        system_fonts: false,
    });
    let mut ids = Vec::new();
    for path in [
        "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
        "/usr/share/fonts/opensans/OpenSans-SemiBold.ttf",
    ] {
        if let Ok(bytes) = std::fs::read(path) {
            ids.extend(
                catalog
                    .register_fonts(bytes.into(), None)
                    .iter()
                    .map(|f| f.0),
            );
        }
    }
    assert!(!ids.is_empty(), "Device fonts missing");
    for f in [
        fontique::GenericFamily::SansSerif,
        fontique::GenericFamily::SystemUi,
    ] {
        catalog.set_generic_families(f, ids.iter().copied());
    }
    set_shared_collection(catalog).unwrap();
}
struct Surface {
    w: Rc<MinimalSoftwareWindow>,
    buf: SharedPixelBuffer<Rgb8Pixel>,
    rot: bool,
}
impl Surface {
    fn render(&mut self) {
        platform::update_timers_and_animations();
        self.w.draw_if_needed(|r| {
            if self.rot {
                r.set_rendering_rotation(RenderingRotation::Rotate270);
            }
            let width = self.buf.width() as usize;
            r.render(self.buf.make_mut_slice(), width);
        });
    }
    fn image(&mut self, path: &str) {
        self.render();
        save(
            path,
            self.buf.width(),
            self.buf.height(),
            png::ColorType::Rgb,
            self.buf.as_bytes(),
        );
    }
    fn hash(&self, opening: bool) -> u64 {
        let bytes = self.buf.as_bytes();
        let mut h = 0u64;
        let (x0, x1) = if opening { (50, 600) } else { (320, 600) };
        for y in (136..660).step_by(13) {
            for x in (x0..x1).step_by(19) {
                let p = if self.rot {
                    (1279 - x) * 800 + y
                } else {
                    y * 1280 + x
                };
                h = h.wrapping_mul(16777619) ^ bytes[3 * p + 1] as u64;
            }
        }
        h
    }
    fn touch(&self, kind: u8, x: f32, y: f32) {
        let position = LogicalPosition::new(x, y);
        let button = PointerEventButton::Left;
        self.w.dispatch_event(match kind {
            0 => WindowEvent::PointerPressed { position, button },
            1 => WindowEvent::PointerMoved { position },
            _ => WindowEvent::PointerReleased { position, button },
        });
    }
    fn settle(&mut self, ms: u64) {
        let t = Instant::now();
        while t.elapsed() < Duration::from_millis(ms) {
            self.render();
            std::thread::sleep(Duration::from_millis(8));
        }
        self.render();
    }
}
fn stats(mut v: Vec<f64>) -> String {
    if v.is_empty() {
        return "n/a".into();
    }
    v.sort_by(f64::total_cmp);
    let p = |q: f64| v[(q * v.len() as f64).ceil() as usize - 1] * 1000.;
    format!("{:.2}/{:.2}/{:.2}", p(0.5), p(0.95), p(1.))
}
pub fn run(out: Option<String>, rotate: bool) {
    #[cfg(target_os = "linux")]
    fonts();
    let win = MinimalSoftwareWindow::new(RepaintBufferType::ReusedBuffer);
    platform::set_platform(Box::new(Display(win.clone()))).unwrap();
    let ui = Player::new().unwrap();
    ui.set_direct_paint(true);
    win.set_size(PhysicalSize::new(1280, 800));
    let (state, _timer) = setup(&ui, None);
    apply(&ui, &mut state.borrow_mut(), &fixture());
    ui.show().unwrap();
    let buf = if rotate {
        SharedPixelBuffer::new(800, 1280)
    } else {
        SharedPixelBuffer::new(1280, 800)
    };
    let mut screen = Surface {
        w: win,
        buf,
        rot: rotate,
    };
    screen.settle(150);
    if let Some(dir) = out {
        let dir = Path::new(&dir);
        std::fs::create_dir_all(dir).unwrap();
        let path = |s: &str| dir.join(s).to_str().unwrap().to_string();
        screen.image(&path("library.png"));
        ui.set_expanded(true);
        screen.settle(550);
        screen.image(&path("lyrics.png"));
        ui.set_show_queue(true);
        screen.settle(60);
        screen.image(&path("queue.png"));
        ui.set_expanded(false);
        screen.settle(450);
        let art = art::jacket(0, 416);
        save(
            &path("jacket.png"),
            416,
            416,
            png::ColorType::Rgb,
            art.as_bytes(),
        );
        for i in 0..8 {
            let thumb = art::jacket(i, 96);
            save(
                &path(&format!("art{i}.png")),
                96,
                96,
                png::ColorType::Rgb,
                thumb.as_bytes(),
            );
        }
        return;
    }
    println!(
        "Slint software, 1280x800, rotation={}, 48 rows, 4 x 444px, 60 inputs/s",
        rotate
    );
    let mut gaps = vec![];
    let mut costs = vec![];
    let mut counts = vec![];
    for j in 0..4 {
        ui.set_offset(-(j as f32) * 540.);
        screen.settle(120);
        let before = ui.get_offset();
        screen.touch(0, 862., 618.);
        let mut hash = screen.hash(false);
        let mut count = 0;
        let mut prev = 0.;
        let start = Instant::now();
        for n in 1..=72 {
            let due = Duration::from_secs_f64(n as f64 / 60.);
            let now = start.elapsed();
            if now < due {
                std::thread::sleep(due - now);
            }
            screen.touch(1, 862., 618. - (444. * n as f32 / 72.).round());
            let next_due = Duration::from_secs_f64((n + 1) as f64 / 60.);
            if n < 72 && start.elapsed() >= next_due {
                continue;
            }
            let t = Instant::now();
            screen.render();
            let cost = t.elapsed().as_secs_f64();
            let now = start.elapsed().as_secs_f64();
            let next = screen.hash(false);
            if hash != next && now <= 1.2 {
                if count > 0 {
                    gaps.push(now - prev);
                }
                costs.push(cost);
                count += 1;
                prev = now;
                hash = next;
            }
        }
        screen.touch(2, 862., 174.);
        let delta = (before - ui.get_offset()).abs();
        println!(
            "drag {} changed={} distance={:.1} wall={:.3}",
            j + 1,
            count,
            delta,
            start.elapsed().as_secs_f32()
        );
        assert!(
            delta > 350. && count > 3 && !ui.get_expanded(),
            "drag failed"
        );
        counts.push(count);
        screen.settle(650);
    }
    println!(
        "changed_fps={:.2} interval_ms_p50_p95_max={} render_ms_p50_p95_max={}",
        counts.iter().sum::<usize>() as f64 / 4.8,
        stats(gaps),
        stats(costs)
    );
    let mut h = screen.hash(true);
    let mut frames = vec![];
    let mut times = vec![];
    screen.touch(0, 454., 735.);
    screen.touch(2, 454., 735.);
    let t = Instant::now();
    while t.elapsed().as_millis() < 750 {
        let started = Instant::now();
        screen.render();
        let now = t.elapsed().as_secs_f64();
        let new = screen.hash(true);
        if h != new {
            frames.push(now);
            times.push(started.elapsed().as_secs_f64());
            h = new;
        }
        std::thread::sleep(Duration::from_millis(1));
    }
    assert!(ui.get_expanded());
    println!("expand_render_ms={}", stats(times));
    println!(
        "expand_samples_ms={:?}",
        frames
            .iter()
            .map(|x| (x * 1000.).round() as u32)
            .collect::<Vec<_>>()
    );
    screen.touch(0, 250., 200.);
    screen.touch(1, 250., 303.);
    screen.touch(2, 250., 303.);
    assert!(!ui.get_expanded(), "swipe down");
    screen.settle(430);
    let at = ui.get_offset();
    for _ in 0..2 {
        screen.touch(0, 703., 735.);
        screen.touch(2, 703., 735.);
        screen.settle(95);
    }
    screen.settle(425);
    assert!(!ui.get_expanded(), "reverse open animation");
    assert_eq!(ui.get_current().id, 0, "no tap through");
    assert!((at - ui.get_offset()).abs() < 1.);
    screen.touch(0, 703., 735.);
    screen.touch(1, 703., 590.);
    screen.touch(2, 703., 590.);
    screen.settle(435);
    assert!(ui.get_expanded(), "pull open");
    screen.touch(0, 640., 25.);
    screen.touch(1, 640., 175.);
    screen.touch(2, 640., 175.);
    screen.settle(435);
    assert!(!ui.get_expanded(), "pull close");
    ui.set_tab(1);
    ui.invoke_filter();
    assert_eq!(slint::Model::row_count(&ui.get_songs()), 8);
    ui.invoke_enter_group(0);
    assert_eq!(slint::Model::row_count(&ui.get_songs()), 6);
    ui.invoke_enter_group(-1);
    ui.set_tab(0);
    ui.set_query("林屿".into());
    ui.invoke_filter();
    assert_eq!(slint::Model::row_count(&ui.get_songs()), 12);
    ui.invoke_command("seek".into(), 0.5);
    assert_eq!(ui.get_elapsed(), 108.);
    ui.invoke_command("repeat".into(), 0.);
    assert_eq!(ui.get_repeat_mode(), 1);
    ui.invoke_command("shuffle".into(), 0.);
    assert!(ui.get_shuffle());
    ui.invoke_command("shuffle".into(), 0.);
    assert!(!ui.get_shuffle());
    ui.invoke_command("next".into(), 0.);
    assert_eq!(ui.get_current().id, 1);
    ui.invoke_command("previous".into(), 0.);
    assert_eq!(ui.get_current().id, 0);
    println!(
        "PASS search, seek, next, previous, shuffle, repeat, dock, rapid reversal, pull, album, swipe and four drags"
    );
}

#[cfg(unix)]
pub mod display;
#[cfg(unix)]
mod texture;

#[cfg(unix)]
mod jacket;
