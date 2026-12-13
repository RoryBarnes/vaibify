//! Cargo-only opt-in candidate; no public alias or installed RustBin change.
#![forbid(unsafe_code)]

use std::ffi::OsString;

fn main() {
    let saArguments: Vec<OsString> = std::env::args_os().skip(1).collect();
    match vaibify_app::nativeBootstrap::fsDescribeStepLabels(&saArguments) {
        Ok(sOutput) => println!("{sOutput}"),
        Err(sError) => {
            eprintln!("{sError}");
            std::process::exit(64);
        }
    }
}
