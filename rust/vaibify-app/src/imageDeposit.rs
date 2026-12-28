//! Whether a permanent archive holds the container image that made the results.
//! Only the recorded facts are judged; nothing is downloaded or asked for.
//! A field of the wrong type never passes a check. A hash or DOI with a line
//! break or a digit from another script is refused, though Python accepts some.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;

fn fsReadText<'a>(jsonRecord: &'a Value, sField: &str) -> &'a str { jsonRecord[sField].as_str().unwrap_or_default() }

pub(crate) fn fsTrim(sText: &str) -> &str { sText.trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))) }

pub(crate) fn fbIsContentHash(sHash: &str) -> bool { sHash.strip_prefix("sha256:").is_some_and(|sDigits| fbIsLowercaseHexIdentifier(sDigits, 64)) }

/// Report whether text is a DOI prefix, such as `10.5281`.
fn fbIsDoiPrefix(sPrefix: &str) -> bool {
    sPrefix.strip_prefix("10.").is_some_and(|sDigits| (4..=9).contains(&sDigits.len()) && sDigits.bytes().all(|iByte| iByte.is_ascii_digit()))
}

fn fbIsDoi(sDoi: &str) -> bool {
    sDoi.split_once('/').is_some_and(|(sPrefix, sName)| {
        fbIsDoiPrefix(sPrefix) && !sName.is_empty() && sName.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"-._;()/:".contains(&iByte))
    })
}

/// Report whether text is a Zenodo DOI, alone or at the end of a link.
pub(crate) fn fbIsZenodoDoi(sDoi: &str) -> bool {
    sDoi.rsplit_once("/zenodo.").is_some_and(|(sFront, sNumber)| {
        !sNumber.is_empty() && sNumber.bytes().all(|iByte| iByte.is_ascii_digit()) && sFront.rsplit('/').next().is_some_and(fbIsDoiPrefix)
    })
}

/// Report whether Python counts a value as no answer at all.
pub(crate) fn fbIsBlank(jsonValue: &Value) -> bool {
    match jsonValue {
        Value::Null => true,
        Value::Bool(bAnswer) => !bAnswer,
        Value::Number(jsonNumber) => jsonNumber.as_f64() == Some(0.0),
        Value::String(sText) => sText.is_empty(),
        Value::Array(listValues) => listValues.is_empty(),
        Value::Object(dictValues) => dictValues.is_empty(),
    }
}

/// Take the first of two fields, or the second when the first is blank. The one
/// taken is judged as it is: text in the other never stands in for it.
fn fjsonTakeFirst<'a>(jsonFirst: &'a Value, jsonSecond: &'a Value) -> &'a Value {
    if fbIsBlank(jsonFirst) { jsonSecond } else { jsonFirst }
}

/// Say whether a deposit is `permanent`, in Zenodo's `sandbox`, or `unknown`.
/// The service it was made with decides, when one is recorded; otherwise its DOI
/// does. The image and the project record name both fields differently.
pub(crate) fn fsClassifyDeposit(jsonRecord: &Value) -> &'static str {
    let jsonService = fjsonTakeFirst(&jsonRecord["sZenodoService"], &jsonRecord["sService"]);
    match jsonService.as_str().map(fsTrim) {
        Some("sandbox") => return "sandbox",
        Some("zenodo") => return "permanent",
        Some("") => {}
        None if fbIsBlank(jsonService) => {}
        _ => return "unknown",
    }
    let sDoi = fsTrim(fjsonTakeFirst(&jsonRecord["sVersionDoi"], &jsonRecord["sDoi"]).as_str().unwrap_or_default());
    if sDoi.starts_with("10.5072/") { "sandbox" } else if fbIsZenodoDoi(sDoi) { "permanent" } else { "unknown" }
}

/// Report whether the environment record names its image by content, not by a
/// tag that can move.
pub(crate) fn fbPinsImageByContent(jsonEnvironment: &Value) -> bool {
    let sDigest = fjsonTakeFirst(&jsonEnvironment["dictContainer"]["sImageDigest"], &jsonEnvironment["sImageDigest"]).as_str().unwrap_or_default();
    sDigest.contains("@sha256:") || fbIsContentHash(sDigest)
}

/// List the reasons the recorded deposit does not hold the image that the
/// environment record names. An empty list means that it does. An error means
/// that they could not be compared, which is not a mismatch and never a match.
pub(crate) fn flistDescribeArchiveMismatch(jsonEnvironment: &Value) -> Result<Vec<String>, String> {
    let jsonContainer = &jsonEnvironment["dictContainer"];
    if !jsonContainer.is_object() { return Err("This project has no environment snapshot yet, so there is nothing to compare a deposit against.".into()); }
    let (sDigest, sArchitecture) = (fsReadText(jsonContainer, "sImageDigest"), fsReadText(jsonContainer, "sArchitecture"));
    if sDigest.is_empty() {
        return Err("The environment snapshot pins no image, so there is nothing a deposit could be checked against. Regenerate the envelope while the container is running.".into());
    }
    let jsonRecord = &jsonContainer["dictImageArchive"];
    if !jsonRecord.is_object() {
        let sEarlier = fsReadText(&jsonContainer["dictImageArchiveLineage"], "sVersionDoi");
        return Ok(vec![if sEarlier.is_empty() { "No image archive has been deposited for this envelope.".into() } else {
            format!("The image this envelope pins has not been deposited yet. This project's earlier deposit, {sEarlier}, holds a previous image.")
        }]);
    }
    if sArchitecture.is_empty() {
        return Err("The environment snapshot records no architecture, so the deposit on record cannot be checked against it. Regenerate the envelope while the container is running.".into());
    }
    let sVersionDoi = fsReadText(jsonRecord, "sVersionDoi");
    let sDeposited = fsReadText(jsonRecord, "sArchitecture");
    let listProblems = [
        (!fbIsDoi(sVersionDoi), "The deposit records no version DOI.".to_string()),
        (fbIsDoi(sVersionDoi) && sVersionDoi == fsReadText(jsonRecord, "sConceptDoi"), "The deposit records Zenodo's CONCEPT DOI, which always resolves to the newest version of the record rather than to the environment that produced these results. Record the version DOI of the specific deposit.".into()),
        (!fbIsContentHash(fsReadText(jsonRecord, "sTarballSha256")), "The deposit records no sha256 of the uploaded tarball, so nothing binds the archived bytes to this project.".into()),
        (!jsonRecord["iTarballBytes"].as_u64().is_some_and(|iBytes| iBytes > 0), "The deposit records no tarball size.".into()),
        (!["original", "verified-equivalent"].contains(&fsReadText(jsonRecord, "sProvenance")), "The deposit does not say whether the archived environment IS the one that produced these results or merely reproduces them.".into()),
        (fsReadText(jsonRecord, "sImageDigest") != sDigest, "The deposit covers a different image than the envelope pins. Deposit the image the envelope now records.".into()),
        (sDeposited != sArchitecture, format!("The deposit covers the {} build of this image and the envelope records {sArchitecture}.", if sDeposited.is_empty() { "unrecorded" } else { sDeposited })),
    ];
    Ok(listProblems.into_iter().filter(|(bApplies, _)| *bApplies).map(|(_, sReason)| sReason).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fsMakeHash(sDigit: &str) -> String { format!("sha256:{}", sDigit.repeat(64)) }

    /// Change one field of a deposit that covers its image, and list the first
    /// words of each reason given, or of the error.
    fn fsSummarize(sPart: &str, sField: &str, jsonValue: Value) -> String {
        let mut jsonEnvironment = json!({"dictContainer":{"sImageDigest":"i@sha256:1", "sArchitecture":"arm64", "dictImageArchiveLineage":{"sVersionDoi":"10.5281/zenodo.1"},
            "dictImageArchive":{"sVersionDoi":"10.5281/zenodo.7", "sConceptDoi":"10.5281/zenodo.6", "sTarballSha256":fsMakeHash("a"), "iTarballBytes":9, "sProvenance":"original", "sImageDigest":"i@sha256:1", "sArchitecture":"arm64"}}});
        jsonEnvironment.pointer_mut(sPart).unwrap()[sField] = jsonValue;
        let fsShorten = |sReason: &String| sReason.split(' ').take(5).collect::<Vec<_>>().join(" ");
        match flistDescribeArchiveMismatch(&jsonEnvironment) {
            Ok(saReasons) => saReasons.iter().map(fsShorten).collect::<Vec<_>>().join("; "),
            Err(sError) => format!("? {}", fsShorten(&sError)),
        }
    }

    #[test]
    fn fnGiveEveryReasonADepositDoesNotCount() {
        let sRecord = "/dictContainer/dictImageArchive";
        for (sField, jsonValue, sExpected) in [
            ("unused", json!(1), ""), ("sProvenance", json!("verified-equivalent"), ""),
            ("sVersionDoi", json!("doi:10.5281/zenodo.7"), "The deposit records no version"), ("sVersionDoi", json!("10.528/x"), "The deposit records no version"), ("sVersionDoi", json!("10.5281/a b"), "The deposit records no version"),
            ("sConceptDoi", json!("10.5281/zenodo.7"), "The deposit records Zenodo's CONCEPT"), ("sTarballSha256", json!("a".repeat(64)), "The deposit records no sha256"),
            ("sTarballSha256", json!(fsMakeHash("A")), "The deposit records no sha256"), ("iTarballBytes", json!(0), "The deposit records no tarball"), ("iTarballBytes", json!(true), "The deposit records no tarball"),
            ("iTarballBytes", json!(9.0), "The deposit records no tarball"), ("sProvenance", json!("copy"), "The deposit does not say"), ("sImageDigest", json!("i@sha256:2"), "The deposit covers a different"),
            ("sArchitecture", json!("amd64"), "The deposit covers the amd64"), ("sArchitecture", Value::Null, "The deposit covers the unrecorded"),
        ] {
            assert_eq!(fsSummarize(sRecord, sField, jsonValue.clone()), sExpected, "{sField} {jsonValue}");
        }
        assert_eq!(fsSummarize("/dictContainer", "dictImageArchive", json!({})).matches("; ").count(), 5);
    }

    #[test]
    fn fnSeparateNoDepositFromNothingToCompare() {
        assert_eq!(fsSummarize("", "dictContainer", Value::Null), "? This project has no environment");
        assert_eq!(fsSummarize("/dictContainer", "sImageDigest", json!("")), "? The environment snapshot pins no");
        assert_eq!(fsSummarize("/dictContainer", "sArchitecture", json!("")), "? The environment snapshot records no");
        assert_eq!(fsSummarize("/dictContainer", "dictImageArchive", Value::Null), "The image this envelope pins");
        let jsonNone = json!({"dictContainer":{"sImageDigest":"i@sha256:1"}});
        assert_eq!(flistDescribeArchiveMismatch(&jsonNone).unwrap(), ["No image archive has been deposited for this envelope."]);
    }

    #[test]
    fn fnCallOnlyAKnownDepositPermanent() {
        for (jsonRecord, sExpected) in [
            (json!({"sZenodoService":"sandbox", "sVersionDoi":"10.5281/zenodo.7"}), "sandbox"), (json!({"sService":" zenodo ", "sDoi":"10.5072/zenodo.7"}), "permanent"), (json!({"sZenodoService":"figshare", "sDoi":"10.5281/zenodo.7"}), "unknown"),
            (json!({"sZenodoService":false, "sVersionDoi":"10.5072/zenodo.1"}), "sandbox"), (json!({"sZenodoService":0, "sService":"sandbox"}), "sandbox"), (json!({"sZenodoService":[], "sService":{}, "sDoi":"10.5072/zenodo.1"}), "sandbox"),
            (json!({"sVersionDoi":5, "sDoi":"10.5281/zenodo.7"}), "unknown"), (json!({"sZenodoService":true, "sService":"zenodo"}), "unknown"), (json!({"sDoi":"10.1234567890/zenodo.7"}), "unknown"),
            (json!({"sZenodoService":3, "sDoi":"10.5281/zenodo.7"}), "unknown"), (json!({"sZenodoService":"", "sService":"sandbox"}), "sandbox"), (json!({"sDoi":"10.5072/zenodo.7"}), "sandbox"),
            (json!({"sVersionDoi":"", "sDoi":" https://doi.org/10.5281/zenodo.7\n"}), "permanent"), (json!({"sDoi":"10.5281/zenodo."}), "unknown"), (json!({"sDoi":"10.5281/zenodo.7a"}), "unknown"),
            (json!({"sDoi":"x10.5281/zenodo.7"}), "unknown"), (json!({"sDoi":"10.1000/other.7"}), "unknown"), (json!({}), "unknown"), (Value::Null, "unknown"),
        ] {
            assert_eq!(fsClassifyDeposit(&jsonRecord), sExpected, "{jsonRecord}");
        }
    }

    #[test]
    fn fnAcceptOnlyAnImageNamedByContent() {
        for (jsonEnvironment, bExpected) in [
            (json!({"dictContainer":{"sImageDigest":"i@sha256:1"}}), true), (json!({"dictContainer":{"sImageDigest":fsMakeHash("0")}}), true), (json!({"sImageDigest":fsMakeHash("0")}), true),
            (json!({"dictContainer":{"sImageDigest":5}, "sImageDigest":fsMakeHash("0")}), false), (json!({"dictContainer":{"sImageDigest":false}, "sImageDigest":fsMakeHash("0")}), true),
            (json!({"dictContainer":{"sImageDigest":"i:latest"}, "sImageDigest":fsMakeHash("0")}), false), (json!({"sImageDigest":"sha256:0"}), false), (json!({}), false), (Value::Null, false),
        ] {
            assert_eq!(fbPinsImageByContent(&jsonEnvironment), bExpected, "{jsonEnvironment}");
        }
    }
}
