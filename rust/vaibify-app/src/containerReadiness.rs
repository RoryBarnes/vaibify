//! Interpret the existing entrypoint probe after a completed read.
//! Startup observations describe the last start, never live health.
#![forbid(unsafe_code)]

pub(crate) mod banner;
mod startupObservations;

use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};
use crate::journalJsonValue::{fbHasPythonJsonTruth, fjsonDecodeJournalJsonValue};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::pythonCharacters::foptionalsNormalizePythonNumber;

const I_STALE_IMAGE_THRESHOLD_SECONDS: u64 = 30;
const S_EXPECTED_ENTRYPOINT_VERSION: &str = "2";

#[derive(Debug, PartialEq)]
enum ReadinessProbe<'probe> {
    Missing,
    StaleImage,
    Present(&'probe str),
}

fn fbIsStaleDirectory(sLine: &str, recordPolicy: JournalIntegerDigitPolicy) -> bool {
    let Some(sField) = sLine.split(|sChar| fbIsPythonWhitespace(sChar as u32))
        .filter(|sPart| !sPart.is_empty()).nth(1) else { return false; };
    let Some(sAge) = foptionalsNormalizePythonNumber(sField) else { return false; };
    let sDigits = sAge.strip_prefix('+').unwrap_or(&sAge);
    let iMaximum = recordPolicy.fiReadMaximumDigits();
    if sDigits.is_empty() || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit())
        || (iMaximum != 0 && sDigits.len() > iMaximum) { return false; }
    // A positive integer too large for u64 is necessarily past the threshold.
    sDigits.parse::<u64>().unwrap_or(u64::MAX) >= I_STALE_IMAGE_THRESHOLD_SECONDS
}

fn frecordReadProbe(iExitCode: i32, sOutput: &str, recordPolicy: JournalIntegerDigitPolicy) -> ReadinessProbe<'_> {
    if iExitCode != 0 { return ReadinessProbe::Missing; }
    let sStripped = sOutput.trim_start_matches(|sChar| fbIsPythonWhitespace(sChar as u32));
    if sStripped.is_empty() { return ReadinessProbe::Present(""); }
    if let Some(sBody) = sStripped.strip_prefix("MARKER_PRESENT") {
        return ReadinessProbe::Present(sBody.trim_start_matches('\n'));
    }
    if sStripped.starts_with("DIR_ONLY") {
        return if fbIsStaleDirectory(sStripped, recordPolicy) {
            ReadinessProbe::StaleImage
        } else { ReadinessProbe::Missing };
    }
    if sStripped.starts_with("NOTHING") { return ReadinessProbe::Missing; }
    ReadinessProbe::Present(sOutput)
}

#[derive(Debug, serde::Serialize)]
pub(crate) struct ReadinessReport {
    #[serde(skip)]
    bHostProject: bool,
    bReady: bool,
    sStatus: String,
    sReason: String,
    saWarnings: Vec<String>,
    iWarningCount: usize,
    #[serde(rename = "listStartupObservations", skip_serializing_if = "Option::is_none")]
    optionallistStartupObservations: Option<Vec<serde_json::Value>>,
}

impl ReadinessReport {
    fn frecordCreate(sStatus: &str, sReason: &str) -> Self {
        Self {
            bHostProject: false, bReady: matches!(sStatus, "ok" | "failed" | "stale-image" | "stale-version"),
            sStatus: sStatus.into(), sReason: sReason.into(), saWarnings: Vec::new(),
            iWarningCount: 0, optionallistStartupObservations: None,
        }
    }

    pub(crate) fn frecordDescribeHost() -> Self {
        Self { bHostProject: true, ..Self::frecordCreate("ok", "") }
    }

    pub(crate) fn frecordDescribeTimeout() -> Self {
        Self::frecordCreate("stalled", "container is running but not responding to exec. Try `vaibify stop && vaibify start`.")
    }

    pub(crate) fn frecordDescribeFailure(sReason: &str) -> Self {
        Self::frecordCreate("error", &format!("readiness probe failed: {sReason}"))
    }

    pub(crate) fn fbHasSettled(&self) -> bool {
        self.bReady || matches!(self.sStatus.as_str(), "failed" | "stalled" | "error")
    }

    /// Interpret the completed probe, including the empty legacy marker.
    /// None leaves an unsupported marker shape for the caller to resolve.
    pub(crate) fn foptionalrecordReadProbe(
        iExitCode: i32, sOutput: &str, recordPolicy: JournalIntegerDigitPolicy,
    ) -> Option<Self> {
        let sBody = match frecordReadProbe(iExitCode, sOutput, recordPolicy) {
            ReadinessProbe::Missing => return Some(Self::frecordCreate("booting", "")),
            ReadinessProbe::StaleImage => return Some(Self::frecordCreate("stale-image",
                "Container's image predates the readiness-marker entrypoint. Reconnects will be slow until \
                 you rebuild the image (kebab menu → Rebuild).")),
            ReadinessProbe::Present(sBody) => sBody.trim_matches(|sChar| fbIsPythonWhitespace(sChar as u32)),
        };
        let jsonMarker = match fjsonDecodeJournalJsonValue(sBody.as_bytes(), recordPolicy) {
            Ok(jsonValue) => jsonValue,
            Err(_) => DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()),
        };
        match &jsonMarker {
            DecodedJournalValue::Object(dictMarker) => Self::foptionalrecordReadMarker(dictMarker),
            _ => Some(Self::frecordDescribeFailure(&format!("'{}' object has no attribute 'get'",
                fsDescribePythonType(&jsonMarker)))),
        }
    }

    fn foptionalrecordReadMarker(dictMarker: &DecodedJournalObject) -> Option<Self> {
        let sVersion = foptionalsReadField(dictMarker, "sEntrypointVersion", "")?;
        let listWarnings = foptionallistReadEntries(dictMarker, "saWarnings")?;
        let listObservations = foptionallistReadEntries(dictMarker, "listObservations")?;
        if !sVersion.is_empty() && sVersion != S_EXPECTED_ENTRYPOINT_VERSION {
            return Some(Self::frecordCreate("stale-version", &format!(
                "Container entrypoint reports version \"{sVersion}\"; host expects \"{S_EXPECTED_ENTRYPOINT_VERSION}\". \
                 Some features may behave incorrectly until you rebuild the image (kebab menu → Rebuild).")));
        }
        let sStatus = foptionalsReadField(dictMarker, "sStatus", "ok")?;
        let saWarnings = listWarnings.iter().map(|jsonWarning| match jsonWarning {
            DecodedJournalValue::String(sText) => foptionalsReadUnicode(sText),
            _ => None,
        }).collect::<Option<Vec<_>>>()?;
        Some(Self {
            bHostProject: false, bReady: matches!(sStatus.as_str(), "ok" | "failed"), sStatus,
            sReason: foptionalsReadField(dictMarker, "sReason", "")?,
            iWarningCount: saWarnings.len(), saWarnings,
            optionallistStartupObservations: Some(startupObservations::foptionallistDescribe(listObservations)?),
        })
    }
}

fn fsDescribePythonType(jsonValue: &DecodedJournalValue) -> &'static str {
    match jsonValue {
        DecodedJournalValue::Null => "NoneType",
        DecodedJournalValue::Boolean(_) => "bool",
        DecodedJournalValue::Integer(_) => "int",
        DecodedJournalValue::Float(_) => "float",
        DecodedJournalValue::String(_) => "str",
        DecodedJournalValue::Array(_) => "list",
        DecodedJournalValue::Object(_) => "dict",
    }
}

fn foptionalsReadUnicode(sValue: &PythonString) -> Option<String> {
    sValue.flistBorrowCodepoints().iter().map(|&iCodepoint| char::from_u32(iCodepoint)).collect()
}

fn foptionalsReadField(dictMarker: &DecodedJournalObject, sKey: &str, sDefault: &str) -> Option<String> {
    match dictMarker.foptionaljsonFind(sKey).filter(|jsonValue| fbHasPythonJsonTruth(jsonValue)) {
        None => Some(sDefault.to_owned()),
        Some(DecodedJournalValue::String(sText)) => foptionalsReadUnicode(sText),
        Some(DecodedJournalValue::Integer(iValue)) => Some(iValue.fsBorrowCanonicalDecimal().to_owned()),
        Some(DecodedJournalValue::Boolean(true)) => Some("True".into()),
        _ => None,
    }
}

fn foptionallistReadEntries<'marker>(
    dictMarker: &'marker DecodedJournalObject, sKey: &str,
) -> Option<&'marker [DecodedJournalValue]> {
    match dictMarker.foptionaljsonFind(sKey).filter(|jsonValue| fbHasPythonJsonTruth(jsonValue)) {
        None => Some(&[]),
        Some(DecodedJournalValue::Array(listEntries)) => Some(listEntries),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn frecordReadFixture(iExit: i32, sProbe: &str) -> ReadinessReport {
        ReadinessReport::foptionalrecordReadProbe(iExit, sProbe, JournalIntegerDigitPolicy::frecordCreate(4300).unwrap())
            .expect("supported readiness fixture")
    }

    #[test]
    fn fnTrustMarkerContentsOnlyAfterASuccessfulProbe() {
        for (iExit, sOutput) in [(1, "MARKER_PRESENT\n{}"), (7, "DIR_ONLY 90"), (0, "NOTHING\n"),
            (0, "DIR_ONLY"), (0, "DIR_ONLY 29"), (0, "DIR_ONLY -97"), (0, "DIR_ONLY 30.0"),
            (0, "DIR_ONLY +3__0"), (0, "DIR_ONLY 30x")] {
            let recordReport = frecordReadFixture(iExit, sOutput);
            assert_eq!(recordReport.sStatus, "booting");
            assert!(!recordReport.bReady);
            assert!(!recordReport.fbHasSettled());
            assert!(recordReport.optionallistStartupObservations.is_none());
        }
        for sLine in ["DIR_ONLY 30", " DIR_ONLY +0_30", "DIR_ONLY ٣٠", "DIR_ONLY 18446744073709551616"] {
            let recordReport = frecordReadFixture(0, sLine);
            assert_eq!(recordReport.sStatus, "stale-image");
            assert!(recordReport.bReady && recordReport.fbHasSettled());
            assert!(recordReport.sReason.contains("Rebuild"));
        }
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(640).unwrap();
        assert_eq!(frecordReadProbe(0, &format!("DIR_ONLY {}", "9".repeat(641)), recordPolicy), ReadinessProbe::Missing);
    }

    #[test]
    fn fnKeepLegacyEmptyMarkersSeparateFromMissingMarkersAndHostReadiness() {
        for sRaw in ["", " \n", "MARKER_PRESENT\n", "MARKER_PRESENT\nnot JSON", "{}",
            r#"{"sEntrypointVersion":"","listObservations":null}"#] {
            let recordReply = frecordReadFixture(0, sRaw);
            assert_eq!(serde_json::to_value(recordReply).unwrap(), json!({
                "bReady":true, "sStatus":"ok", "sReason":"", "saWarnings":[],
                "iWarningCount":0, "listStartupObservations":[]
            }));
        }
        let recordHost = ReadinessReport::frecordDescribeHost();
        assert!(recordHost.fbHasSettled());
        assert_eq!(serde_json::to_value(recordHost).unwrap(), json!({
            "bReady":true, "sStatus":"ok", "sReason":"", "saWarnings":[], "iWarningCount":0
        }));
    }

    #[test]
    fn fnGiveAnExplicitMismatchedVersionPrecedenceOverStatusAndWarnings() {
        let recordOld = frecordReadFixture(0, r#"{"sStatus":"failed","sEntrypointVersion":"1","saWarnings":["old"]}"#);
        assert!(recordOld.bReady);
        assert_eq!(recordOld.sStatus, "stale-version");
        assert!(recordOld.sReason.contains("version \"1\"; host expects \"2\""));
        assert_eq!(recordOld.iWarningCount, 0);
        assert!(recordOld.optionallistStartupObservations.is_none());
        for (sStatus, bReady, bSettled) in [
            ("booting", false, false), ("failed", true, true), ("ok", true, true),
            ("error", false, true), ("other", false, false), ("stale-image", false, false),
        ] {
            let jsonMarker = json!({"sStatus":sStatus,"sReason":"reported","saWarnings":["one","two"],"sEntrypointVersion":"2"});
            let recordReply = frecordReadFixture(0, &format!(" \nMARKER_PRESENT\n\n{jsonMarker}"));
            assert_eq!(recordReply.bReady, bReady);
            assert_eq!(recordReply.fbHasSettled(), bSettled);
            assert_eq!(recordReply.sStatus, sStatus);
            assert_eq!(recordReply.sReason, "reported");
            assert_eq!(recordReply.saWarnings, ["one", "two"]);
            assert_eq!(recordReply.iWarningCount, 2);
        }
    }

    #[test]
    fn fnDistinguishTimeoutAndNonobjectMarkersFromBooting() {
        let recordStalled = ReadinessReport::frecordDescribeTimeout();
        assert!(!recordStalled.bReady && recordStalled.fbHasSettled());
        assert_eq!(recordStalled.sStatus, "stalled");
        assert!(recordStalled.sReason.contains("not responding"));
        for (sMarker, sType) in [("null", "NoneType"), ("[]", "list"), ("1", "int"), ("false", "bool"),
            ("3.25", "float"), ("\"ok\"", "str")] {
            let recordReport = frecordReadFixture(0, sMarker);
            assert_eq!(recordReport.sStatus, "error");
            assert!(!recordReport.bReady && recordReport.fbHasSettled());
            assert_eq!(recordReport.sReason, format!("readiness probe failed: '{sType}' object has no attribute 'get'"));
        }
    }

    #[test]
    fn fnReinterpretOnlyTheHistoricalResolverFailureOnAConfirmedSeal() {
        let jsonMarker = json!({"saWarnings":["a: dns-resolution-failed: detail", "b: c-build: dns-resolution-failed"],
            "listObservations":[null, {"sCode":"dns-resolution-failed", "sVerdict":"warn", "sSubject":"a",
                "sIso":"earlier", "sProbeVersion":"1"}, {"sCode":"c-build", "sVerdict":"warn"},
                {"sCode":"future's code","sVerdict":"unknown"}]});
        let mut recordReply = frecordReadFixture(0, &jsonMarker.to_string());
        recordReply.fnApplyObservedNetworkState("open");
        let jsonBefore = serde_json::to_value(&recordReply).unwrap();
        assert_eq!(jsonBefore["iWarningCount"], 2);
        assert_eq!(jsonBefore["listStartupObservations"][0]["sVerdict"], "warn");
        recordReply.fnApplyObservedNetworkState("sealed");
        let jsonSealed = serde_json::to_value(&recordReply).unwrap();
        assert_eq!(jsonSealed["saWarnings"], json!(["b: c-build: dns-resolution-failed"]));
        assert_eq!(jsonSealed["iWarningCount"], 1);
        let listEntries = jsonSealed["listStartupObservations"].as_array().unwrap();
        assert_eq!(listEntries.len(), 3);
        assert_eq!(listEntries[0]["sCode"], "dns-resolution-failed");
        assert_eq!(listEntries[0]["sVerdict"], "info");
        assert_eq!(listEntries[0]["sIso"], "earlier");
        assert_eq!(listEntries[0]["sSubject"], "a");
        assert_eq!(listEntries[0]["sProbeVersion"], "1");
        assert!(listEntries[0]["sSummary"].as_str().unwrap().contains("proxy"));
        assert_eq!(listEntries[0]["sRemedy"], "");
        assert_eq!(listEntries[1], jsonBefore["listStartupObservations"][1]);
        assert_eq!(listEntries[1]["bRecognised"], true);
        assert_eq!(listEntries[2]["bRecognised"], false);
        assert!(listEntries[2]["sSummary"].as_str().unwrap().contains("(\"future's code\")"));
        recordReply.fnApplyObservedNetworkState("sealed");
        assert_eq!(serde_json::to_value(recordReply).unwrap(), jsonSealed);
    }
}
