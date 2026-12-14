//! Pure private quiet-view wire validation. No actor, authority, IO or handler.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use serde_json::{Map, Value};

const I_MAXIMUM_RECORD_BYTES: usize = 16384;

#[derive(Debug, PartialEq, Eq)]
pub(super) struct QuietViewRequest {
    pub(super) iRequestId: u64,
    pub(super) sFixtureId: String,
    pub(super) sName: String,
    pub(super) sId: String,
}

#[derive(Debug, PartialEq, Eq)]
pub(super) enum QuietViewReply {
    Observed {
        iRequestId: u64, sFixtureId: String, sName: String, sId: String,
        iHubInFlightRequests: u64, bProjectJournalBusy: bool,
        bProjectLiveMutationWork: bool,
    },
    Refused {
        iRequestId: u64, sFixtureId: String, sCode: String, sStage: String,
        bObservationUncertain: bool,
    },
}

fn fjsonReadCanonicalFrame(baFrame: &[u8]) -> Result<Value, &'static str> {
    if baFrame.is_empty() || baFrame.len() > I_MAXIMUM_RECORD_BYTES {
        return Err("FRAME_SIZE");
    }
    if !baFrame.ends_with(b"\n") { return Err("FRAMING"); }
    if std::str::from_utf8(baFrame).is_err() { return Err("UTF8"); }
    let jsonFrame: Value = serde_json::from_slice(&baFrame[..baFrame.len() - 1])
        .map_err(|_| "JSON")?;
    let mut baCanonical = serde_json::to_vec(&jsonFrame).map_err(|_| "JSON")?;
    baCanonical.push(b'\n');
    if baCanonical != baFrame { return Err("NONCANONICAL"); }
    Ok(jsonFrame)
}

fn fbHasExactKeys(dictValue: &Map<String, Value>, saKeys: &[&str]) -> bool {
    dictValue.len() == saKeys.len() && saKeys.iter().all(|sKey| dictValue.contains_key(*sKey))
}

fn fbIdentifierIsBounded(sValue: &str) -> bool {
    !sValue.is_empty() && sValue.len() <= 256 && !sValue.chars().any(char::is_control)
}

fn foptionalsReadIdentifier(jsonValue: &Value) -> Option<&str> {
    jsonValue.as_str().filter(|sValue| fbIdentifierIsBounded(sValue))
}

pub(super) fn frecordDecodeQuietViewRequest(
    baFrame: &[u8], sExpectedFixtureId: &str, sExpectedName: &str,
    sExpectedId: &str, iLastCompletedId: u64, optionaliOutstandingId: Option<u64>,
) -> Result<QuietViewRequest, &'static str> {
    let jsonFrame = fjsonReadCanonicalFrame(baFrame)?;
    if ![sExpectedFixtureId, sExpectedName, sExpectedId].into_iter().all(fbIdentifierIsBounded)
        || optionaliOutstandingId == Some(0) { return Err("CONTEXT"); }
    let dictFrame = jsonFrame.as_object().ok_or("SCHEMA")?;
    if !fbHasExactKeys(dictFrame, &["iProtocolVersion", "iRequestId", "sFixtureId",
                                 "sOperation", "dictArguments"]) { return Err("SCHEMA"); }
    if dictFrame["iProtocolVersion"].as_u64() != Some(1) { return Err("VERSION"); }
    let iRequestId = dictFrame["iRequestId"].as_u64().filter(|iValue| *iValue > 0)
        .ok_or("REQUEST_ID")?;
    let sFixtureId = foptionalsReadIdentifier(&dictFrame["sFixtureId"]).ok_or("FIXTURE")?;
    if sFixtureId != sExpectedFixtureId { return Err("FIXTURE"); }
    if dictFrame["sOperation"].as_str() != Some("quiet_view") { return Err("OPERATION"); }
    let dictArguments = dictFrame["dictArguments"].as_object().ok_or("ARGUMENTS")?;
    if !fbHasExactKeys(dictArguments, &["sName", "sId"]) { return Err("ARGUMENTS"); }
    let sName = foptionalsReadIdentifier(&dictArguments["sName"]).ok_or("ARGUMENTS")?;
    let sId = foptionalsReadIdentifier(&dictArguments["sId"]).ok_or("ARGUMENTS")?;
    if sName != sExpectedName || sId != sExpectedId { return Err("TARGET"); }
    if optionaliOutstandingId.is_some() { return Err("OUTSTANDING"); }
    if iRequestId <= iLastCompletedId { return Err("REPLAY_REFUSED"); }
    Ok(QuietViewRequest {
        iRequestId, sFixtureId: sFixtureId.to_owned(),
        sName: sName.to_owned(), sId: sId.to_owned(),
    })
}

pub(super) fn frecordDecodeQuietViewReply(
    baFrame: &[u8], sExpectedFixtureId: &str, sExpectedName: &str,
    sExpectedId: &str, iExpectedRequestId: u64,
) -> Result<QuietViewReply, &'static str> {
    let jsonFrame = fjsonReadCanonicalFrame(baFrame)?;
    if ![sExpectedFixtureId, sExpectedName, sExpectedId].into_iter().all(fbIdentifierIsBounded)
        || iExpectedRequestId == 0 { return Err("CONTEXT"); }
    let dictFrame = jsonFrame.as_object().ok_or("SCHEMA")?;
    if !fbHasExactKeys(dictFrame, &["iProtocolVersion", "iRequestId", "sFixtureId",
                                 "bSucceeded", "dictResult", "dictError"]) { return Err("SCHEMA"); }
    if dictFrame["iProtocolVersion"].as_u64() != Some(1) { return Err("VERSION"); }
    let iRequestId = dictFrame["iRequestId"].as_u64().filter(|iValue| *iValue > 0)
        .ok_or("REQUEST_ID")?;
    if iRequestId != iExpectedRequestId { return Err("REQUEST_ID"); }
    let sFixtureId = foptionalsReadIdentifier(&dictFrame["sFixtureId"]).ok_or("FIXTURE")?;
    if sFixtureId != sExpectedFixtureId { return Err("FIXTURE"); }
    match dictFrame["bSucceeded"].as_bool().ok_or("SCHEMA")? {
        true => {
            if !dictFrame["dictError"].is_null() { return Err("SCHEMA"); }
            let dictResult = dictFrame["dictResult"].as_object().ok_or("RESULT_SCHEMA")?;
            if !fbHasExactKeys(dictResult, &["sName", "sId", "iHubInFlightRequests",
                "bProjectJournalBusy", "bProjectLiveMutationWork"]) { return Err("RESULT_SCHEMA"); }
            let sName = foptionalsReadIdentifier(&dictResult["sName"]).ok_or("RESULT_SCHEMA")?;
            let sId = foptionalsReadIdentifier(&dictResult["sId"]).ok_or("RESULT_SCHEMA")?;
            if sName != sExpectedName || sId != sExpectedId { return Err("TARGET"); }
            Ok(QuietViewReply::Observed {
                iRequestId, sFixtureId: sFixtureId.to_owned(),
                sName: sName.to_owned(), sId: sId.to_owned(),
                iHubInFlightRequests: dictResult["iHubInFlightRequests"].as_u64().ok_or("RESULT_SCHEMA")?,
                bProjectJournalBusy: dictResult["bProjectJournalBusy"].as_bool().ok_or("RESULT_SCHEMA")?,
                bProjectLiveMutationWork: dictResult["bProjectLiveMutationWork"].as_bool().ok_or("RESULT_SCHEMA")?,
            })
        }
        false => {
            if !dictFrame["dictResult"].is_null() { return Err("SCHEMA"); }
            let dictError = dictFrame["dictError"].as_object().ok_or("ERROR_SCHEMA")?;
            if !fbHasExactKeys(dictError, &["sCode", "sStage", "bStateChanged",
                                           "bObservationUncertain"]) { return Err("ERROR_SCHEMA"); }
            let sCode = dictError["sCode"].as_str().ok_or("ERROR_SCHEMA")?;
            let (sStage, bUncertain) = match sCode {
                "INVALID_REQUEST" | "WRONG_FIXTURE" | "REPLAY_REFUSED" => ("validation", false),
                "NOT_READY" | "STALE_OWNER" => ("query", false),
                "BACKEND_ERROR" => ("query", true),
                _ => return Err("ERROR_SCHEMA"),
            };
            if dictError["sStage"].as_str() != Some(sStage)
                || dictError["bStateChanged"].as_bool() != Some(false)
                || dictError["bObservationUncertain"].as_bool() != Some(bUncertain) {
                return Err("ERROR_SCHEMA");
            }
            Ok(QuietViewReply::Refused {
                iRequestId, sFixtureId: sFixtureId.to_owned(), sCode: sCode.to_owned(),
                sStage: sStage.to_owned(), bObservationUncertain: bUncertain,
            })
        }
    }
}


#[cfg(test)]
mod tests {
    use super::{frecordDecodeQuietViewRequest, frecordDecodeQuietViewReply,
                QuietViewRequest, QuietViewReply};

    const S_FIXTURE: &str = "0123456789abcdef0123456789abcdef";
    const S_NAME: &str = "browser-lane-project";
    const S_ID: &str = "browserlane0container0id0000000000000000000000000000000000000000";

    #[test]
    fn fnDecodeOnlyTheDeclaredReadRequest() {
        assert_eq!(frecordDecodeQuietViewRequest(&b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), S_FIXTURE, S_NAME, S_ID, 0, None),
            Ok(QuietViewRequest { iRequestId: 1, sFixtureId: S_FIXTURE.to_owned(), sName: S_NAME.to_owned(), sId: S_ID.to_owned() }));
        assert_eq!(frecordDecodeQuietViewRequest(&b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":18446744073709551615,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), S_FIXTURE, S_NAME, S_ID, 18446744073709551614, None),
            Ok(QuietViewRequest { iRequestId: 18446744073709551615, sFixtureId: S_FIXTURE.to_owned(), sName: S_NAME.to_owned(), sId: S_ID.to_owned() }));
    }

    #[test]
    fn fnRefuseUnknownFramesTargetsAndRequestSequences() {
        let listCases: Vec<(&str, Vec<u8>, u64, Option<u64>, &str)> = vec![
            ("bound-before-parser", vec![b'x'; 16385], 0, None, "FRAME_SIZE"),
            ("missing-LF", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}".to_vec(), 0, None, "FRAMING"),
            ("invalid-UTF8", vec![255, 10], 0, None, "UTF8"),
            ("invalidJSON", b"{\n".to_vec(), 0, None, "JSON"),
            ("noncanonical-whitespace", b" {\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "NONCANONICAL"),
            ("duplicate-known-key", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":2,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "NONCANONICAL"),
            ("extra-envelope-key", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\",\"sRoot\":\"forbidden\"}\n".to_vec(), 0, None, "SCHEMA"),
            ("wrong-version", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":2,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "VERSION"),
            ("request-zero", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":0,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "REQUEST_ID"),
            ("request-float", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1.0,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "REQUEST_ID"),
            ("wrong-fixture-before-replay", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"other-fixture\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 9, None, "FIXTURE"),
            ("forbidden-initialize", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"initialize\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-serve", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"serve\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-mint_bootstrap", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"mint_bootstrap\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-owner_view", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"owner_view\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-release_if_quiet", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"release_if_quiet\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-shutdown", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"shutdown\"}\n".to_vec(), 0, None, "OPERATION"),
            ("forbidden-eval", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"eval\"}\n".to_vec(), 0, None, "OPERATION"),
            ("extra-argument-field", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\",\"sPath\":\"forbidden\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "ARGUMENTS"),
            ("wrong-distinct-id", b"{\"dictArguments\":{\"sId\":\"browser-lane-project\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, None, "TARGET"),
            ("one-outstanding", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 0, Some(4), "OUTSTANDING"),
            ("replay", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 1, None, "REPLAY_REFUSED"),
            ("exhausted-no-wrap", b"{\"dictArguments\":{\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":18446744073709551615,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\",\"sOperation\":\"quiet_view\"}\n".to_vec(), 18446744073709551615, None, "REPLAY_REFUSED"),
        ];
        for (sCase, baFrame, iLastCompleted, optionaliOutstanding, sExpected) in listCases {
            assert_eq!(frecordDecodeQuietViewRequest(&baFrame, S_FIXTURE, S_NAME, S_ID,
                iLastCompleted, optionaliOutstanding).err(), Some(sExpected), "{sCase}");
        }
    }

    #[test]
    fn fnPreserveReportedBusyAndUncertainObservations() {
        assert_eq!(frecordDecodeQuietViewReply(&b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), S_FIXTURE, S_NAME, S_ID, 1),
            Ok(QuietViewReply::Observed { iRequestId: 1, sFixtureId: S_FIXTURE.to_owned(), sName: S_NAME.to_owned(), sId: S_ID.to_owned(), iHubInFlightRequests: 3, bProjectJournalBusy: true, bProjectLiveMutationWork: false }));
        assert_eq!(frecordDecodeQuietViewReply(&b"{\"bSucceeded\":false,\"dictError\":{\"bObservationUncertain\":true,\"bStateChanged\":false,\"sCode\":\"BACKEND_ERROR\",\"sStage\":\"query\"},\"dictResult\":null,\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), S_FIXTURE, S_NAME, S_ID, 1),
            Ok(QuietViewReply::Refused { iRequestId: 1, sFixtureId: S_FIXTURE.to_owned(), sCode: "BACKEND_ERROR".to_owned(), sStage: "query".to_owned(), bObservationUncertain: true }));
    }

    #[test]
    fn fnRefuseInconsistentOrMismatchedObservationFrames() {
        let listCases: Vec<(&str, Vec<u8>, &str)> = vec![
            ("wrong-response-id", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":2,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "REQUEST_ID"),
            ("wrong-response-fixture", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"other\"}\n".to_vec(), "FIXTURE"),
            ("success-with-error", b"{\"bSucceeded\":true,\"dictError\":{\"bObservationUncertain\":true,\"bStateChanged\":false,\"sCode\":\"BACKEND_ERROR\",\"sStage\":\"query\"},\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "SCHEMA"),
            ("failure-with-result", b"{\"bSucceeded\":false,\"dictError\":{\"bObservationUncertain\":true,\"bStateChanged\":false,\"sCode\":\"BACKEND_ERROR\",\"sStage\":\"query\"},\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "SCHEMA"),
            ("extra-result-key", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"bQuiet\":true,\"iHubInFlightRequests\":3,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "RESULT_SCHEMA"),
            ("unknown-count", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":null,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "RESULT_SCHEMA"),
            ("bool-count", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":false,\"sId\":\"browserlane0container0id0000000000000000000000000000000000000000\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "RESULT_SCHEMA"),
            ("wrong-target", b"{\"bSucceeded\":true,\"dictError\":null,\"dictResult\":{\"bProjectJournalBusy\":true,\"bProjectLiveMutationWork\":false,\"iHubInFlightRequests\":3,\"sId\":\"browser-lane-project\",\"sName\":\"browser-lane-project\"},\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "TARGET"),
            ("changed-state-refusal", b"{\"bSucceeded\":false,\"dictError\":{\"bObservationUncertain\":true,\"bStateChanged\":true,\"sCode\":\"BACKEND_ERROR\",\"sStage\":\"query\"},\"dictResult\":null,\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "ERROR_SCHEMA"),
            ("backend-false-uncertainty", b"{\"bSucceeded\":false,\"dictError\":{\"bObservationUncertain\":false,\"bStateChanged\":false,\"sCode\":\"BACKEND_ERROR\",\"sStage\":\"query\"},\"dictResult\":null,\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "ERROR_SCHEMA"),
            ("effectful-error-not-supported", b"{\"bSucceeded\":false,\"dictError\":{\"bObservationUncertain\":true,\"bStateChanged\":false,\"sCode\":\"UNRESOLVED_SHUTDOWN\",\"sStage\":\"query\"},\"dictResult\":null,\"iProtocolVersion\":1,\"iRequestId\":1,\"sFixtureId\":\"0123456789abcdef0123456789abcdef\"}\n".to_vec(), "ERROR_SCHEMA"),
        ];
        for (sCase, baFrame, sExpected) in listCases {
            assert_eq!(frecordDecodeQuietViewReply(&baFrame, S_FIXTURE, S_NAME, S_ID, 1).err(),
                       Some(sExpected), "{sCase}");
        }
    }
}
