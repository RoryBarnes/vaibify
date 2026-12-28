//! When vaibify next compares the projects with their published copies by itself, and which
//! files such a comparison covers for a manuscript.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use crate::calendarClock::{foptionaliReadUtcMicroseconds, I_UNIX_EPOCH_MICROSECONDS};

/// Read when the last pass ended. Damaged JSON reads as "never". A text that is no time is given
/// as it stands, for the page to show; the plan of the first pass takes it as "never".
pub(crate) fn fsReadLastPass(sFile: &str) -> String {
    let jsonState = serde_json::from_str::<Value>(sFile).unwrap_or(Value::Null);
    jsonState["sLastReverifyIso"].as_str().unwrap_or_default().to_string()
}

/// Describe the schedule for the page, which shows when no pass has ever ended.
pub(crate) fn fjsonDescribeSchedule(sLastPass: &str, dCadenceHours: f64) -> Value {
    json!({"sLastReverifyIso": sLastPass, "bEverRan": !sLastPass.is_empty(), "fHoursCadence": dCadenceHours})
}

/// Give the seconds until the first pass after a start. It is never immediate, so that many
/// restarts do not ask the servers many times; `dRandom` from 0 to 1 spreads it further. If a
/// pass ended before, the rest of the cadence counts. A time in the future proves no pass.
pub(crate) fn fdPlanFirstPass(dCadenceHours: f64, sLastPass: &str, dNow: f64, dRandom: f64) -> f64 {
    let dSoon = 90.0 + 90.0 * dRandom.clamp(0.0, 1.0);
    let Some(iLast) = sLastPass.strip_suffix('Z').filter(|sTime| sTime.len() == 19).and_then(|sTime| foptionaliReadUtcMicroseconds(&format!("{sTime}+00:00"))) else { return dSoon };
    let dElapsed = dNow - (iLast - I_UNIX_EPOCH_MICROSECONDS) as f64 / 1e6;
    if dElapsed >= 0.0 { (dCadenceHours.max(0.0) * 3600.0 - dElapsed).max(dSoon) } else { dSoon }
}

/// Keep only the figures that were sent to Overleaf: a manuscript holds no other files. A
/// comparison of nothing is refused, because it would look like agreement.
pub(crate) fn fdictKeepSentFigures(dictHashes: &BTreeMap<String, String>, setSent: &BTreeSet<String>, sService: &str) -> Result<BTreeMap<String, String>, String> {
    if setSent.is_empty() { return Err(format!("No Overleaf-pushed figures recorded — push manuscript figures to Overleaf before verifying against {sService}")); }
    let dictKept: BTreeMap<String, String> = dictHashes.iter().filter(|tFile| setSent.contains(tFile.0)).map(|tFile| (tFile.0.clone(), tFile.1.clone())).collect();
    if dictKept.is_empty() { return Err(format!("None of the {} pushed figures are among the workflow's declared outputs on disk — check the step's saPlotFiles declarations. A verify with no expected hashes would record a vacuous \"0 of 0 matching\".", setSent.len())); }
    Ok(dictKept)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadTheLastPassOrNever() {
        assert_eq!(fsReadLastPass(r#"{"sLastReverifyIso":"t"}"#), "t");
        for sFile in ["", "{", "[]", "{}", r#"{"sLastReverifyIso":7}"#] { assert_eq!(fsReadLastPass(sFile), "", "{sFile}"); }
        assert_eq!((fjsonDescribeSchedule("", 6.0), fjsonDescribeSchedule("t", 6.0)["bEverRan"].clone()), (json!({"sLastReverifyIso":"", "bEverRan":false, "fHoursCadence":6.0}), json!(true)));
    }

    #[test]
    fn fnPlanTheFirstPassAfterAStart() {
        let (sLast, dLast) = ("2026-12-28T00:00:00Z", 1_798_416_000.0);
        for (dNow, dRandom, dWait) in [(dLast + 3600.0, 0.5, 18000.0), (dLast + 21590.0, 0.0, 90.0), (dLast + 99999.0, 1.0, 180.0), (dLast - 1.0, 0.5, 135.0), (dLast, 9.0, 21600.0)] { assert_eq!(fdPlanFirstPass(6.0, sLast, dNow, dRandom), dWait, "{dNow}"); }
        for sTime in ["", "yesterday", "2026-12-28", "2026-12-28Z", "2026-12-28T00:00:00+00:00", "2026-12-28T00:00:00.500000Z", "2026-12-28T00:00Z"] { assert_eq!(fdPlanFirstPass(6.0, sTime, dLast + 1.0, 0.0), 90.0, "{sTime}"); }
        assert_eq!(fdPlanFirstPass(-1.0, sLast, dLast, 2.0), 180.0);
    }

    #[test]
    fn fnCompareOnlyFiguresThatWereSent() {
        let dictHashes: BTreeMap<String, String> = [("a.pdf", "1"), ("b.csv", "2")].map(|tFile| (tFile.0.to_string(), tFile.1.to_string())).into();
        let fsetSent = |saNames: &[&str]| saNames.iter().map(|sName| sName.to_string()).collect::<BTreeSet<String>>();
        assert_eq!(fdictKeepSentFigures(&dictHashes, &fsetSent(&["a.pdf", "c.pdf"]), "arxiv").unwrap().into_keys().collect::<Vec<_>>(), ["a.pdf"]);
        assert!(fdictKeepSentFigures(&dictHashes, &fsetSent(&[]), "arxiv").unwrap_err().ends_with("against arxiv"));
        assert!(fdictKeepSentFigures(&dictHashes, &fsetSent(&["c.pdf"]), "arxiv").unwrap_err().starts_with("None of the 1 pushed"));
    }
}
