mod research_news;

fn main() -> std::process::ExitCode {
    match feed_core::run_cli(research_news::DATASETS) {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error:#}");
            std::process::ExitCode::FAILURE
        }
    }
}
