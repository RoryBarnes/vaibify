//! Exact text for reported command exit codes; this measures no cause.
#![forbid(unsafe_code)]

use alloc::format;
use alloc::string::String;
use crate::pythonWhitespace::fbIsPythonWhitespace;

fn fsReadCommandFirstWord(sCommand: &str) -> String {
    let sProgram: String = sCommand.chars().map(u32::from)
        .skip_while(|iCodepoint| fbIsPythonWhitespace(*iCodepoint))
        .take_while(|iCodepoint| !fbIsPythonWhitespace(*iCodepoint))
        .filter_map(char::from_u32).collect();
    if sProgram.is_empty() { String::from("the program") } else { sProgram }
}

/// Project an integer code and scalar command text, without shell parsing or I/O.
pub fn fsExplainExitCode(iExitCode: i64, sCommand: &str, bHostProject: bool) -> String {
    let sProgram = fsReadCommandFirstWord(sCommand);
    if iExitCode == 127 {
        if sProgram.contains('/') {
            return format!(concat!(
                "Exit 127 means the shell found no file at {sProgram}. ",
                "That path is relative to the step's own directory, not the ",
                "repository root -- check the file exists there and is built.",
            ), sProgram = sProgram);
        }
        if bHostProject {
            return format!(concat!(
                "Exit 127 means the shell could not find {sProgram} on this ",
                "machine. Run `which {sProgram}` to check, then install it or ",
                "put it on PATH. A command written for a container can fail ",
                "here, because the image provides programs your machine may not.",
            ), sProgram = sProgram);
        }
        return format!(concat!(
            "Exit 127 means the shell could not find {sProgram} in the ",
            "container. Run `which {sProgram}` in the terminal to check; if ",
            "it is missing, add it to the project's packages and rebuild the image.",
        ), sProgram = sProgram);
    }
    if iExitCode == 126 {
        let sWhere = if bHostProject { "on this machine" } else { "in the container" };
        return format!(concat!(
            "Exit 126 means {sProgram} was found {sWhere} but could not be run ",
            "-- usually a missing execute bit, or a script whose interpreter ",
            "line names something absent.",
        ), sProgram = sProgram, sWhere = sWhere);
    }
    if (129..=192).contains(&iExitCode) {
        let iSignal = iExitCode - 128;
        let sName: String = match iSignal {
            2 => String::from("SIGINT"),
            9 => String::from("SIGKILL"),
            15 => String::from("SIGTERM"),
            _ => format!("signal {iSignal}"),
        };
        return format!(concat!(
            "Exit {iExitCode} means the command was killed by {sName}. ",
            "For SIGKILL this is most often the memory limit; vaibify does ",
            "not distinguish an out-of-memory kill from any other, so this ",
            "names the signal and not a cause.",
        ), iExitCode = iExitCode, sName = sName);
    }
    String::new()
}
