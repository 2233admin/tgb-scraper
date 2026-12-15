mod macro_rates;

fn main() -> std::process::ExitCode {
    match feed_core::run_cli(macro_rates::DATASETS) {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error:#}");
            std::process::ExitCode::FAILURE
        }
    }
}
