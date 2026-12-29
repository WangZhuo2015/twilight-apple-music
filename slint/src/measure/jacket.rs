// Shared cover geometry in landscape coordinates. The source is the large
// painted card, never an enlarged copy of the 64 px dock thumbnail.
use super::Player;
use super::display::{HEIGHT, WIDTH};

#[derive(Clone, Copy, Default)]
pub struct Card {
    pub x: i32,
    pub y: i32,
    pub size: i32,
}
impl Card {
    pub fn read(ui: &Player) -> Self {
        Self {
            x: ui.get_cover_x().round() as _,
            y: ui.get_cover_y().round() as _,
            size: ui.get_cover_size().round() as _,
        }
    }
    fn inside(self) -> bool {
        self.size > 0
            && self.x >= 0
            && self.y >= 0
            && self.x + self.size <= HEIGHT as i32
            && self.y + self.size <= WIDTH as i32
    }
}
const STRIDE: usize = WIDTH * 3;
fn at(x: i32, y: i32) -> usize {
    (HEIGHT - 1 - x as usize) * STRIDE + y as usize * 3
}

pub fn transfer(
    out: &mut [u8],
    sheet: &[u8],
    base: &[u8],
    wash: &[u8],
    cards: [Card; 2],
    progress: f32,
) {
    let [small, big] = cards;
    if !big.inside() || !small.inside() || wash.len() != out.len() {
        return;
    }
    let top = ((1. - progress) * WIDTH as f32).round() as i32;
    // Erase the two stationary copies using their own backgrounds.
    let h = big.size.min(WIDTH as i32 - top - big.y);
    if h > 0 {
        for x in big.x..big.x + big.size {
            let from = at(x, big.y);
            let to = from + top as usize * 3;
            out[to..to + h as usize * 3].copy_from_slice(&wash[from..from + h as usize * 3]);
        }
    }
    let dock_h = small.size.min(top - small.y);
    if dock_h > 0 && small.x > 0 {
        let from = at(small.x - 1, small.y);
        for x in small.x..small.x + small.size {
            let to = at(x, small.y);
            out[to..to + dock_h as usize * 3]
                .copy_from_slice(&base[from..from + dock_h as usize * 3]);
        }
    }
    let p = progress;
    let lerp = |a: i32, b: i32| (a as f32 + (b - a) as f32 * p).round() as i32;
    let size = lerp(small.size, big.size);
    let x = lerp(small.x, big.x) + (42. * p * (1. - p)).round() as i32;
    let y = lerp(small.y, big.y) - (88. * p * (1. - p)).round() as i32;
    if x < 0 || y < 0 || x + size > HEIGHT as i32 || y + size > WIDTH as i32 {
        return;
    }
    let r = lerp(11, 20);
    let mut sample = [0usize; WIDTH];
    for j in 0..size {
        sample[j as usize] = ((2 * j + 1) * big.size / (size * 2)) as usize * 3;
    }
    for i in 0..size {
        let u = (r - i.min(size - 1 - i)).max(0);
        let cut = if u == 0 {
            0
        } else {
            r - ((r * r - u * u) as f32).sqrt().round() as i32
        };
        let from = at(big.x + sample[i as usize] as i32 / 3, big.y);
        let to = at(x + i, y);
        let column = &sheet[from..from + big.size as usize * 3];
        let dst = &mut out[to..to + size as usize * 3];
        for j in cut as usize..(size - cut) as usize {
            let pos = sample[j];
            dst[j * 3..j * 3 + 3].copy_from_slice(&column[pos..pos + 3]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn intermediate_card_replaces_both_stationary_images() {
        let mut base = vec![7; WIDTH * HEIGHT * 3];
        let mut sheet = vec![22; base.len()];
        let wash = sheet.clone();
        let dock = Card {
            x: 329,
            y: 703,
            size: 64,
        };
        let full = Card {
            x: 96,
            y: 55,
            size: 416,
        };
        for (image, card) in [(&mut base, dock), (&mut sheet, full)] {
            for x in card.x..card.x + card.size {
                let pos = at(x, card.y);
                image[pos..pos + card.size as usize * 3].fill(209);
            }
        }
        for step in 1..100 {
            let progress = step as f32 / 100.;
            let top = ((1. - progress) * WIDTH as f32).round() as usize * 3;
            let mut out = base.clone();
            for (dst, src) in out.chunks_exact_mut(STRIDE).zip(sheet.chunks_exact(STRIDE)) {
                dst[top..].copy_from_slice(&src[..STRIDE - top]);
            }
            transfer(&mut out, &sheet, &base, &wash, [dock, full], progress);
            let side = (64. + 352. * progress).round() as usize;
            let area = out.iter().filter(|v| **v == 209).count() / 3;
            assert!(area <= side * side && area > side * side - 600);
        }
    }
}
