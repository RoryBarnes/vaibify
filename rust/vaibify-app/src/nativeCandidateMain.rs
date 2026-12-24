//! Opt-in installed candidate; the public Python aliases remain unchanged.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::io::{Read, Write};
use vaibify_runtime::workflowPlanning::{fsPlanWorkflowText, I_MAX_WORKFLOW_INPUT_BYTES};

fn fsReadWorkflowDependencies(saArguments: &[OsString]) -> Result<String, (i32, String)> {
    if saArguments.len() != 1 {
        return Err((64, String::from("usage: vaibify-native-candidate workflow-dependencies < workflow.json")));
    }
    let mut baInput = Vec::new();
    std::io::stdin().take((I_MAX_WORKFLOW_INPUT_BYTES + 1) as u64).read_to_end(&mut baInput)
        .map_err(|_| (74, String::from("could not read workflow JSON from stdin")))?;
    if baInput.len() > I_MAX_WORKFLOW_INPUT_BYTES {
        return Err((65, String::from("workflow input exceeds the candidate 65536-byte limit")));
    }
    let sWorkflow = String::from_utf8(baInput)
        .map_err(|_| (65, String::from("workflow input must be valid UTF8")))?;
    fsPlanWorkflowText(&sWorkflow).map_err(|sError| (65, sError))
}

fn main() {
    let saArguments: Vec<OsString> = std::env::args_os().skip(1).collect();
    if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("bootstrap-server") {
        let resultLaunch = vaibify_app::nativeApplication::fnRunHeadlessBootstrapCandidate(&saArguments);
        let (iExitCode, resultWritten) = match resultLaunch {
            Ok(()) => (0, Ok(())),
            Err(errorLaunch) => {
                let resultWritten = if matches!(errorLaunch, vaibify_app::nativeApplication::NativeApplicationError::Arguments) {
                    let resultUsage = writeln!(std::io::stderr(), "usage: vaibify-native-candidate bootstrap-server --port <u16> --integer-digit-limit <0|640..2147483647> --no-browser");
                    if saArguments.len() > 6 {
                        resultUsage.and_then(|_| writeln!(std::io::stderr(), "fresh-host suffix: --fresh-host <name> --control-directory <absolute-existing-root> --project-directory <absolute-existing-root>"))
                    } else { resultUsage }
                } else {
                    writeln!(std::io::stderr(), "Native bootstrap candidate failed ({errorLaunch:?}).")
                }.and_then(|_| std::io::stderr().flush());
                (errorLaunch.fiReadExitCode(), resultWritten)
            }
        };
        std::process::exit(if resultWritten.is_ok() { iExitCode } else { 74 });
    }
    let resultOutput = if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("docker-exec-state") {
        vaibify_app::dockerExecRead::fsDescribeCandidateDockerExecState(&saArguments)
    } else if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("docker-container-state") {
        vaibify_app::dockerContainerRead::fsDescribeCandidateDockerContainerState(&saArguments)
    } else if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("docker-status") {
        vaibify_app::dockerDaemon::fsDescribeCandidateDockerStatus(&saArguments)
    } else if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("workflow-dependencies") {
        fsReadWorkflowDependencies(&saArguments)
    } else {
        let resultExisting = if saArguments.first().and_then(|sArgument| sArgument.to_str()) == Some("step-name") {
            vaibify_app::nativeBootstrap::fsDescribeStepName(&saArguments)
        } else {
            vaibify_app::nativeBootstrap::fsDescribeStepLabels(&saArguments)
        };
        resultExisting.map_err(|sError| (64, sError))
    };
    let (iExitCode, resultWritten) = match resultOutput {
        Ok(sOutput) => (0, writeln!(std::io::stdout(), "{sOutput}")
            .and_then(|_| std::io::stdout().flush())),
        Err((iErrorCode, sError)) => (iErrorCode, writeln!(std::io::stderr(), "{sError}")
            .and_then(|_| std::io::stderr().flush())),
    };
    std::process::exit(if resultWritten.is_ok() { iExitCode } else { 74 });
}
