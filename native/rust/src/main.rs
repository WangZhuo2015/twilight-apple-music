use std::path::Path;
use std::process::ExitCode;
use twilight_amcore::{Client, Error};
fn probe() -> Result<(), Error> {
    let mut args = std::env::args_os().skip(1);
    let program = args.next().ok_or(Error::Invalid)?;
    if args.next().is_some() {
        return Err(Error::Invalid);
    }
    let mut client = Client::open(Path::new(&program))?;
    let c = client.capabilities()?;
    let state = client.state()?;
    println!(
        "protocol=1 alac={} aac={} helper={} session={}",
        c.alac, c.aac, c.helper_present, c.session_present
    );
    println!("status={:?} volume={}", state.status, state.volume);
    client.close()?;
    c.check()?;
    println!("prerequisites_present playback_unverified");
    Ok(())
}
fn main() -> ExitCode {
    match probe() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            println!("blocked={e:?}");
            ExitCode::from(2)
        }
    }
}
