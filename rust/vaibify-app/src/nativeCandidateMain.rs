//! Cargo-only opt-in candidate; no public alias or installed RustBin change.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::io::Write;

fn main() {
    let saArguments: Vec<OsString> = std::env::args_os().skip(1).collect();
    let resultOutput = if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("step-name") {
        vaibify_app::nativeBootstrap::fsDescribeStepName(&saArguments)
    } else {
        vaibify_app::nativeBootstrap::fsDescribeStepLabels(&saArguments)
    };
    let (iExitCode, resultWritten) = match resultOutput {
        Ok(sOutput) => (0, writeln!(std::io::stdout(), "{sOutput}")
            .and_then(|_| std::io::stdout().flush())),
        Err(sError) => (64, writeln!(std::io::stderr(), "{sError}")
            .and_then(|_| std::io::stderr().flush())),
    };
    std::process::exit(if resultWritten.is_ok() { iExitCode } else { 74 });
}
