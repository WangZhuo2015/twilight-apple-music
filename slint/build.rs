#[path = "src/palette.rs"]
mod palette;
fn main() {
    use std::{fs::File, io::Write, path::PathBuf};
    println!("cargo:rerun-if-changed=src/palette.rs");
    let dir = PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
    let mut out = File::create(dir.join("jackets.rgb")).unwrap();
    for index in 0..8 {
        for size in [96, 416] {
            out.write_all(&palette::jacket(index, size)).unwrap();
        }
        out.write_all(&palette::wash(index)).unwrap();
    }
}
