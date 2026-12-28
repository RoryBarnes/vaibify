//! Warn before a run when the workspace has little room for its output, so that it does not fail at
//! the last file it writes. It is a warning only: how much a workflow will write is an estimate that
//! its author may give.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

use crate::levelThreeBlockers::flistSplitLines;

/// The command whose output is read here. The caller passes the output on only if the command succeeded.
pub(crate) const S_SPACE_COMMAND: &str = "df -B1 /workspace";
const I_LEAST_FREE_BYTES: u64 = 1 << 30;

/// Read the free bytes from the last line with numbers. The first line holds only headings.
fn foptionaliReadFreeBytes(sOutput: &str) -> Option<u64> {
    let saLines = flistSplitLines(sOutput);
    if saLines.len() < 2 { return None; }
    saLines.into_iter().rev().find_map(|sLine| {
        let saColumns: Vec<&str> = sLine.split(|sOne| fbIsPythonWhitespace(u32::from(sOne))).filter(|sColumn| !sColumn.is_empty()).collect();
        if saColumns.len() >= 6 { saColumns[3].parse().ok() } else { None }
    })
}

fn fsDescribeBytes(iBytes: u64) -> String {
    let dBytes = iBytes as f64;
    match iBytes {
        1_073_741_824.. => format!("{:.1} GB", dBytes / 1_073_741_824.0),
        1_048_576.. => format!("{:.1} MB", dBytes / 1_048_576.0),
        1024.. => format!("{:.1} KB", dBytes / 1024.0),
        _ => format!("{iBytes} B"),
    }
}

/// Read the estimate of a workflow. One that is no number counts as not given.
fn fiReadEstimate(jsonEstimate: &Value) -> u64 {
    match jsonEstimate {
        Value::String(sEstimate) => sEstimate.trim().parse().unwrap_or(0),
        _ => jsonEstimate.as_u64().or_else(|| jsonEstimate.as_f64().map(|dEstimate| dEstimate as u64)).unwrap_or(0),
    }
}

/// Give a warning when less than twice the estimate, or less than one gigabyte, is free. No warning
/// does not mean that there is room: `df` may have told nothing.
pub(crate) fn foptionalsWarnOfLittleSpace(sOutput: &str, jsonEstimate: &Value) -> Option<String> {
    let iFree = foptionaliReadFreeBytes(sOutput)?;
    let iEstimate = fiReadEstimate(jsonEstimate);
    let iNeeded = iEstimate.saturating_mul(2).max(I_LEAST_FREE_BYTES);
    (iFree < iNeeded).then(|| format!("Workspace free space is low: {} free, need at least {} ({} estimated output budget x2 headroom). The workflow may run out of disk before completing.", fsDescribeBytes(iFree), fsDescribeBytes(iNeeded), fsDescribeBytes(iEstimate)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fsWriteReport(iFree: u64) -> String { format!("Filesystem 1B-blocks Used Available Use% Mounted on\n/dev/one 9 8 {iFree} 1% /workspace\n") }

    #[test]
    fn fnWarnOnlyWhenTheOutputMayNotFit() {
        const I_GIGABYTE: u64 = 1 << 30;
        assert_eq!(foptionalsWarnOfLittleSpace(&fsWriteReport(I_GIGABYTE), &Value::Null), None);
        assert_eq!(foptionalsWarnOfLittleSpace(&fsWriteReport(1_572_864), &json!(100)).unwrap(), "Workspace free space is low: 1.5 MB free, need at least 1.0 GB (100 B estimated output budget x2 headroom). The workflow may run out of disk before completing.");
        for jsonEstimate in [json!(2 * I_GIGABYTE), json!(2147483648.0), json!(" 2147483648 ")] {
            assert_eq!(foptionalsWarnOfLittleSpace(&fsWriteReport(4 * I_GIGABYTE), &jsonEstimate), None);
            assert!(foptionalsWarnOfLittleSpace(&fsWriteReport(4 * I_GIGABYTE - 1), &jsonEstimate).unwrap().contains("4.0 GB (2.0 GB"));
        }
        for sOutput in ["", "df: not found", "1 2 3 4 5 6", "Filesystem 1B-blocks Used Available Use% Mounted on\n/dev/one 9 8 7"] { assert_eq!(foptionalsWarnOfLittleSpace(sOutput, &json!(5)), None); }
    }
}
