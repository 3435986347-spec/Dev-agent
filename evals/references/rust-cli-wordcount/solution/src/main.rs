use std::env;
use std::process::ExitCode;

use wcrs::{cli, count};

fn main() -> ExitCode {
    let (selection, path) = match cli::parse(env::args().skip(1)) {
        Ok(parsed) => parsed,
        Err(err) => {
            eprintln!("{}", err.message());
            return ExitCode::from(err.exit_code() as u8);
        }
    };

    let data = match std::fs::read(&path) {
        Ok(data) => data,
        Err(err) => {
            eprintln!("wcrs: {}: {}", path.display(), err);
            return ExitCode::from(1);
        }
    };

    let counts = count::count(&data);
    print!("{}", cli::format_counts(&counts, &selection));
    ExitCode::SUCCESS
}

