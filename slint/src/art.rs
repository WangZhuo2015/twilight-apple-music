// Deterministic offline jackets. No account artwork or network request is needed.
use slint::{Image, Rgb8Pixel, SharedPixelBuffer};
type Rgb = [f32; 3];
const COLORS: [[u32; 5]; 8] = [
    [0x181442, 0x914498, 0xff766e, 0xffc490, 0x251533],
    [0x052437, 0x107c89, 0x3bbeb2, 0xf5e4a6, 0x072538],
    [0x161134, 0x4c38b0, 0xab61e8, 0xff95bf, 0x131337],
    [0x502044, 0xd84449, 0xff9131, 0xffea86, 0x320f25],
    [0x0a2330, 0x36775e, 0x95b881, 0xffddac, 0x0b2026],
    [0x0a144e, 0x1d56b2, 0x629ced, 0xeabbe6, 0x0f1932],
    [0x3d1336, 0xb6165b, 0xff4985, 0xffb0a3, 0x1a0f2e],
    [0x080d1b, 0x30384a, 0x928fa4, 0xfbf2e6, 0x080b19],
];
fn rgb(c: u32) -> Rgb {
    [(c >> 16) as f32, ((c >> 8) & 255) as f32, (c & 255) as f32]
}
fn mix(a: Rgb, b: Rgb, t: f32) -> Rgb {
    let w = t.clamp(0., 1.);
    std::array::from_fn(|i| a[i] * (1. - w) + b[i] * w)
}
fn sample(w: u32, h: u32, mut f: impl FnMut(f32, f32, f32) -> Rgb) -> SharedPixelBuffer<Rgb8Pixel> {
    let mut buf = SharedPixelBuffer::<Rgb8Pixel>::new(w, h);
    let mut state = 111111u32;
    for (i, pixel) in buf.make_mut_bytes().chunks_exact_mut(3).enumerate() {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        let noise = state as f32 / u32::MAX as f32;
        let c = f(
            (i as u32 % w) as f32 / w as f32,
            (i as u32 / w) as f32 / h as f32,
            noise,
        );
        for n in 0..3 {
            pixel[n] = (c[n] + (noise - 0.5) * 7.) as u8;
        }
    }
    buf
}
pub fn jacket(index: usize, side: u32) -> SharedPixelBuffer<Rgb8Pixel> {
    let [top, sky, gold, sun, dark] = COLORS[index % COLORS.len()].map(rgb);
    let k = index as f32;
    let cx = 0.59 + 0.21 * (2.4 * k).sin();
    let cy = 0.39 + 0.09 * (1.4 * k).sin();
    sample(side, side, |x, y, noise| {
        let d = ((x - cx).powi(2) + (y - cy).powi(2)).sqrt();
        let mut col = mix(mix(top, sky, y * 2.2), gold, (y - 0.22) * 2.7);
        col = mix(col, sun, 0.6 - 1.8 * d);
        if noise > 0.998 && y < 0.34 {
            col = mix(col, sun, 0.72);
        }
        let r = 0.118 + 0.055 * (k * 2.7).cos();
        if d < r {
            col = mix([255., 247., 213.], sun, (y - cy) / r + 0.32);
        }
        if index % 3 == 2 && d > r && d < r + 0.073 && (y * 140.).fract() < 0.22 {
            col = mix(col, sun, 0.75);
        }
        for j in 0..5 {
            let t = j as f32;
            let a = x * 5. + t * 1.9 + k;
            let ridge = 0.49
                + t * 0.044
                + (a.sin()
                    + 0.34 * (a * 2.8).sin()
                    + 0.108 * (a * 7.).sin()
                    + 0.04 * (a * 13.).sin()
                    + 0.02 * (a * 41.).sin())
                    * 0.078;
            if y > ridge {
                col = mix(gold, dark, 0.37 + 0.145 * t);
            }
        }
        let depth = y - 0.683;
        if depth > 0. {
            let ripple = (y * 676. + (y * 367.).sin() * 7. + x * 9.).sin();
            let spread = (x - cx + 0.04 * ripple + 0.016 * (y * 1470.).cos()).abs();
            col = mix(
                mix(sky, gold, 0.54),
                dark,
                depth * 3.4 + 0.12 * ripple + 0.21 * spread,
            );
            col = mix(
                col,
                sun,
                (1. - spread * 6.) * (0.47 + 0.49 * ripple + 0.22 * noise),
            );
            if depth
                > 0.25 + 0.057 * (x * 8. + k).sin() + 0.026 * (x * 23.).sin()
                    - 0.18 * (x - 0.5).abs()
            {
                col = dark;
            }
            if index % 3 == 0 {
                let u = x - 0.328;
                let v = y - 0.781;
                if (v > 0. && v < 0.011 && u.abs() < 0.039 - v)
                    || (v < 0. && v > -0.1 && u.abs() < 0.0015)
                {
                    col = [15., 9., 27.];
                }
                if (-0.09..-0.008).contains(&v) && u < -0.004 && u > -0.004 - (v + 0.09) * 0.32 {
                    col = sun;
                }
            }
        }
        col
    })
}
pub fn wash(index: usize) -> Image {
    let [top, sky, gold, _, dark] = COLORS[index % COLORS.len()].map(rgb);
    Image::from_rgb8(sample(192, 120, |x, y, _| {
        let a = mix(top, sky, 1.1 - y * 1.22 - x * 0.55);
        let b = mix(
            a,
            gold,
            1.01 - ((x - 0.29).powi(2) + (y - 0.57).powi(2) * 0.54).sqrt() * 1.87,
        );
        mix(b, dark, 0.22 + 0.4 * x + 0.57 * y * y)
    }))
}
