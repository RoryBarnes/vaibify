//! The fixed installed journal helper; the Python CLI remains the public CLI.
fn main() {
    let listArguments: Vec<_> = std::env::args_os().collect();
    if listArguments.len() != 2 || listArguments[1] != "--journal-v1"
        || vaibify_runtime::journalBridge::fnRunJournal().is_err()
    {
        eprintln!("INVALID_REQUEST");
        std::process::exit(64);
    }
}
