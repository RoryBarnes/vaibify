//! What is lost when a container is created again: every file outside its volumes and the folders
//! of this computer that it mounts.
#![forbid(unsafe_code)]

use crate::containerMemory::current::fsFormatBytes;

/// Read the size of `/tmp` from the last line of `du -sxk /tmp`.
pub(crate) fn foptionaliReadSize(sOutput: &str) -> Option<i128> {
    let sTotal = sOutput.lines().rev().find(|sLine| !sLine.trim().is_empty())?.split_whitespace().next()?;
    sTotal.parse::<i128>().ok()?.checked_mul(1024)
}

/// Say what is lost. `sState` tells how the measurement of `/tmp` went; one that was not tried is
/// `notMeasured`. A size is named only if there is one.
pub(crate) fn fsDescribeLoss(sState: &str, optionaliBytes: Option<i128>, sReason: &str) -> String {
    let fsGive = |sDefault: &'static str| if sReason.is_empty() { sDefault.to_string() } else { sReason.to_string() };
    let (sWhat, sNote) = match (sState, optionaliBytes) {
        ("measured", Some(iBytes)) => (format!("{} in /tmp", fsFormatBytes(iBytes)), String::new()),
        ("notMeasured", _) => ("/tmp".into(), String::new()),
        ("timeout", _) => ("/tmp".into(), fsGive("the container did not answer in time")),
        ("notRunning", _) => ("/tmp".into(), "the container is not running".into()),
        _ => ("/tmp".into(), fsGive("it could not be read")),
    };
    let sNote = if sNote.is_empty() { sNote } else { format!(" (the size of /tmp could not be measured: {sNote})") };
    format!("Files in the container's writable layer, including {sWhat}, are discarded{sNote}; mounted volumes and host directories are preserved.")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadTheLastLineAsTheSize() {
        for (sOutput, optionaliExpected) in [("4\t/tmp\n", Some(4096)), ("du: x\n12 /tmp\n \n", Some(12288)), ("", None), ("du: cannot read\n", None), ("5 /tmp\nword", None)] { assert_eq!(foptionaliReadSize(sOutput), optionaliExpected, "{sOutput}"); }
    }

    #[test]
    fn fnNameASizeOnlyIfThereIsOne() {
        assert_eq!(fsDescribeLoss("measured", Some(2 << 20), ""), "Files in the container's writable layer, including 2 MB in /tmp, are discarded; mounted volumes and host directories are preserved.");
        assert_eq!(fsDescribeLoss("notMeasured", Some(1), "x"), "Files in the container's writable layer, including /tmp, are discarded; mounted volumes and host directories are preserved.");
        for (sState, sReason, sExpected) in [("timeout", "", "the container did not answer in time"), ("timeout", "slow", "slow"), ("notRunning", "x", "the container is not running"), ("measured", "", "it could not be read"), ("unreadable", "denied", "denied")] {
            assert!(fsDescribeLoss(sState, None, sReason).contains(&format!("discarded (the size of /tmp could not be measured: {sExpected}); mounted")), "{sState}");
        }
    }
}
