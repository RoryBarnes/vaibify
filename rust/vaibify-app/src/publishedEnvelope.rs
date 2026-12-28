//! Whether a remote's copy of the files needed to rebuild a project is known to
//! match the files here now.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::Value;
use crate::calendarClock::{foptionaliReadUtcMicroseconds, I_MICROSECONDS_PER_DAY};

/// How long a comparison with a remote is trusted.
const I_LONGEST_TRUST: i64 = I_MICROSECONDS_PER_DAY;

/// Read a time that names its zone, as microseconds in UTC. Nothing if no such moment exists.
pub(crate) fn foptionaliReadMoment(sTime: &str) -> Option<i64> { foptionaliReadUtcMicroseconds(&sTime.replace('Z', "+00:00")) }

/// Report whether a comparison was made no more than a day before `sNow`. A time
/// that cannot be read, or that names no time zone, is too old.
pub(crate) fn fbIsRecent(sVerified: &str, sNow: &str) -> bool {
    foptionaliReadMoment(sNow).zip(foptionaliReadMoment(sVerified)).is_some_and(|(iNow, iVerified)| iNow - iVerified <= I_LONGEST_TRUST)
}

/// Read the paths that the last comparison covered and those that differed.
/// Nothing is returned for a list with an entry that cannot be read, because
/// that entry could be a difference.
pub(crate) fn foptionaltReadPaths(jsonStatus: &Value) -> Option<(BTreeSet<&str>, BTreeSet<&str>)> {
    let foptionallistRead = |sField: &str| match &jsonStatus[sField] {
        Value::Null => Some(&[][..]),
        jsonList => jsonList.as_array().map(Vec::as_slice),
    };
    let setCompared = foptionallistRead("listComparedPaths")?.iter().map(Value::as_str).collect::<Option<_>>()?;
    let setDiverged = foptionallistRead("listDiverged")?.iter().map(|jsonEntry| jsonEntry["sPath"].as_str()).collect::<Option<_>>()?;
    Some((setCompared, setDiverged))
}

/// Report whether the remote is known to hold the same bytes as every file in
/// `saOnDisk`, the rebuild files that exist here. `jsonStatus` is the record of
/// the last comparison, and `dictHashes` holds the files' hashes now. A file that
/// was not compared, or whose bytes changed since, does not match. Neither does
/// one that cannot be hashed. With no such file here there is nothing to differ,
/// and another check reports their absence.
pub(crate) fn fbMatchesPublishedCopy(jsonStatus: &Value, sNow: &str, saOnDisk: &[&str], dictHashes: &BTreeMap<String, String>) -> bool {
    if !jsonStatus["sLastVerified"].as_str().is_some_and(|sVerified| fbIsRecent(sVerified, sNow)) { return false; }
    let Some((setCompared, setDiverged)) = foptionaltReadPaths(jsonStatus) else { return false; };
    saOnDisk.iter().all(|sPath| {
        let bAgreed = setCompared.contains(sPath) && !setDiverged.contains(sPath);
        bAgreed && dictHashes.get(*sPath).is_some_and(|sHash| !sHash.is_empty() && jsonStatus["dictComparedHashes"][*sPath] == **sHash)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const S_NOW: &str = "2026-12-27T12:00:00+00:00";

    /// Compare two files, `a` and `b`, after changing one field of a good record.
    fn fbMatchAfter(sField: &str, jsonValue: Value) -> bool {
        let mut jsonStatus = json!({"sLastVerified":"2026-12-27T11:00:00Z", "listComparedPaths":["a", "b", "c"], "listDiverged":[{"sPath":"c"}], "dictComparedHashes":{"a":"1", "b":"2", "c":"3"}});
        jsonStatus[sField] = jsonValue;
        fbMatchesPublishedCopy(&jsonStatus, S_NOW, &["a", "b"], &BTreeMap::from([("a".into(), "1".into()), ("b".into(), "2".into())]))
    }

    #[test]
    fn fnMatchOnlyWhatWasComparedAndAgreed() {
        assert!(fbMatchAfter("unused", Value::Null));
        for (sField, jsonValue) in [
            ("listComparedPaths", json!(["a"])), ("listComparedPaths", Value::Null), ("listComparedPaths", json!("ab")), ("listComparedPaths", json!(["a", "b", 3])),
            ("listDiverged", json!([{"sPath":"b"}])), ("listDiverged", json!([{}])), ("listDiverged", json!({})),
            ("dictComparedHashes", json!({"a":"1", "b":"old"})), ("dictComparedHashes", json!({"a":"1"})), ("dictComparedHashes", Value::Null),
        ] {
            assert!(!fbMatchAfter(sField, jsonValue.clone()), "{sField} {jsonValue}");
        }
        assert!(fbMatchAfter("listDiverged", Value::Null));
    }

    #[test]
    fn fnTrustAComparisonForOneDay() {
        for (sVerified, bExpected) in [
            ("2026-12-26T12:00:00Z", true), ("2026-12-26T11:59:59Z", false), ("2026-12-26T11:59:59.999999+00:00", false), ("2026-12-26T13:00:00+01:00", true),
            ("2026-12-28T12:00:00Z", true), ("2026-12-27T11:00:00", false), ("yesterday", false), ("", false),
        ] {
            assert_eq!(fbMatchAfter("sLastVerified", json!(sVerified)), bExpected, "{sVerified}");
        }
        for jsonVerified in [Value::Null, json!(3)] { assert!(!fbMatchAfter("sLastVerified", jsonVerified)); }
    }

    #[test]
    fn fnNeverMatchAFileThatCannotBeHashed() {
        let jsonStatus = json!({"sLastVerified":"2026-12-27T11:00:00Z", "listComparedPaths":["a"], "dictComparedHashes":{"a":""}});
        for dictHashes in [BTreeMap::new(), BTreeMap::from([("a".to_string(), String::new())])] {
            assert!(!fbMatchesPublishedCopy(&jsonStatus, S_NOW, &["a"], &dictHashes));
        }
        assert!(fbMatchesPublishedCopy(&jsonStatus, S_NOW, &[], &BTreeMap::new()));
        for jsonNone in [Value::Null, json!({}), json!([])] { assert!(!fbMatchesPublishedCopy(&jsonNone, S_NOW, &[], &BTreeMap::new())); }
    }
}
