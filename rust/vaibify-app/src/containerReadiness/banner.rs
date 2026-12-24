//! Assemble the terminal readiness reply from the caller's observations.
use super::{ReadinessReport, startupObservations::foptionaltDescribeCode};
use serde_json::{Map, Value, json};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

pub(crate) struct ReadinessDetails {
    pub(crate) saBuiltDrift: Vec<String>,
    pub(crate) saPinnedDrift: Vec<String>,
    pub(crate) saContainerDisplayLines: Vec<String>,
    pub(crate) saBindMountDrift: Vec<String>,
    pub(crate) saResourceLimitDrift: Vec<String>,
    pub(crate) saResourceAdvisories: Vec<String>,
    pub(crate) dictNetwork: Map<String, Value>,
    pub(crate) saSecretWarnings: Vec<String>,
    pub(crate) saHostDisplayLines: Vec<String>,
}

impl ReadinessReport {
    /// A host returns its own immediate report. Only a terminal container
    /// answer needs the additional daemon and configuration observations.
    pub(crate) async fn fjsonBuildReadinessReply<F>(mut self, genericCollect: F) -> Result<Value, serde_json::Error>
    where F: AsyncFnOnce() -> ReadinessDetails {
        if self.bHostProject || !self.fbHasSettled() { return serde_json::to_value(self); }
        let mut recordDetails = genericCollect().await;
        let sState = recordDetails.dictNetwork.get("sContainerState").and_then(Value::as_str).unwrap_or("");
        self.fnApplyObservedNetworkState(sState);
        self.saWarnings.extend(recordDetails.saSecretWarnings);
        self.saWarnings.extend(recordDetails.saHostDisplayLines);
        self.iWarningCount = self.saWarnings.len();
        let listParsed: Vec<_> = self.saWarnings.iter().map(|sLine| fjsonParseWarning(sLine)).collect();
        let mut jsonReply = serde_json::to_value(self)?;
        recordDetails.saBuiltDrift.extend(recordDetails.saContainerDisplayLines);
        recordDetails.saBuiltDrift.extend(recordDetails.saBindMountDrift);
        jsonReply["listConfigurationDrift"] = json!(recordDetails.saBuiltDrift);
        jsonReply["listPinnedEnvironmentDrift"] = json!(recordDetails.saPinnedDrift);
        jsonReply["listResourceLimitDrift"] = json!(recordDetails.saResourceLimitDrift);
        jsonReply["listResourceAdvisories"] = json!(recordDetails.saResourceAdvisories);
        jsonReply["dictNetwork"] = Value::Object(recordDetails.dictNetwork);
        jsonReply["listParsedWarnings"] = Value::Array(listParsed);
        Ok(jsonReply)
    }
}

fn fsaExtractDroppedPackages(sReason: &str) -> Vec<String> {
    let Some((_, sPackages)) = sReason.rsplit_once(": ") else { return Vec::new(); };
    let mut saDropped = Vec::new();
    for sToken in sPackages.split(|sChar| fbIsPythonWhitespace(sChar as u32)) {
        if !sToken.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
            || !sToken.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || matches!(iByte, b'.' | b'_' | b'-')) {
            continue;
        }
        let sNormalized = sToken.to_ascii_lowercase().replace('_', "-");
        if !saDropped.contains(&sNormalized) { saDropped.push(sNormalized); }
    }
    saDropped
}

fn fjsonParseWarning(sLine: &str) -> Value {
    let mut iterParts = sLine.splitn(3, ": ");
    let sSubject = iterParts.next().unwrap_or("");
    let sCode = iterParts.next().unwrap_or("");
    let Some(sReason) = iterParts.next().filter(|_| foptionaltDescribeCode(sCode).is_some()) else {
        return json!({"sLine":sLine,"sSubject":"","sCode":"","sReason":sLine,"sAction":"","listDroppedPackages":[]});
    };
    let saDropped = if sCode == "requirements-dropped" { fsaExtractDroppedPackages(sReason) } else { Vec::new() };
    let sAction = match sCode {
        "requirements-dropped" if !saDropped.is_empty() => "add-packages",
        "pip-not-a-package" => "set-reference",
        "clone-branch" => "change-branch",
        "c-build" | "pip-install" | "pip-requirements" | "clone-auth" | "clone-network" | "clone-unknown" => "view-log",
        _ => "",
    };
    json!({
        "sLine": sLine, "sSubject": sSubject.trim_matches(|sChar| fbIsPythonWhitespace(sChar as u32)),
        "sCode": sCode, "sReason": sReason.trim_matches(|sChar| fbIsPythonWhitespace(sChar as u32)),
        "sAction": sAction, "listDroppedPackages": saDropped,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;

    fn frecordCollectFixture(sState: &str) -> ReadinessDetails {
        let mut dictNetwork = Map::new();
        dictNetwork.insert("sContainerState".into(), json!(sState));
        dictNetwork.insert("bSealed".into(), json!(sState != "sealed"));
        dictNetwork.insert("listRefused".into(), json!(["prior"]));
        ReadinessDetails {
            saBuiltDrift: vec!["configuration".into()], saPinnedDrift: vec!["pinned".into()],
            saContainerDisplayLines: vec!["container display".into()], saBindMountDrift: vec!["mount".into()],
            saResourceLimitDrift: vec!["limit".into()], saResourceAdvisories: vec!["advisory".into()],
            dictNetwork, saSecretWarnings: vec!["host notice".into()], saHostDisplayLines: vec!["host display".into()],
        }
    }

    #[tokio::test]
    async fn fnSkipExtraObservationsForHostAndBootingProjects() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        for recordReport in [ReadinessReport::frecordDescribeHost(),
            ReadinessReport::foptionalrecordReadProbe(0, "NOTHING", recordPolicy).unwrap(),
            ReadinessReport::foptionalrecordReadProbe(0, r#"{"sStatus":"booting"}"#, recordPolicy).unwrap()] {
            let jsonBefore = serde_json::to_value(&recordReport).unwrap();
            let jsonReply = recordReport.fjsonBuildReadinessReply(async || {
                panic!("unexpected collection before a container's terminal answer")
            }).await.unwrap();
            assert_eq!(jsonReply, jsonBefore);
        }
    }

    #[tokio::test]
    async fn fnKeepCurrentDriftSeparateFromStartupAndHostWarnings() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        let jsonMarker = json!({"sStatus":"failed","sReason":"reason","saWarnings":[
            "a: dns-resolution-failed: detail","b: pip-install: detail"]});
        for (sState, iWarnings) in [("sealed", 3), ("open", 4)] {
            let recordReport = ReadinessReport::foptionalrecordReadProbe(0, &jsonMarker.to_string(), recordPolicy).unwrap();
            let jsonReply = recordReport.fjsonBuildReadinessReply(async || frecordCollectFixture(sState)).await.unwrap();
            assert_eq!(jsonReply["sStatus"], "failed");
            assert_eq!(jsonReply["sReason"], "reason");
            assert_eq!(jsonReply["listConfigurationDrift"], json!(["configuration", "container display", "mount"]));
            assert_eq!(jsonReply["listPinnedEnvironmentDrift"], json!(["pinned"]));
            assert_eq!(jsonReply["listResourceLimitDrift"], json!(["limit"]));
            assert_eq!(jsonReply["listResourceAdvisories"], json!(["advisory"]));
            assert_eq!(jsonReply["dictNetwork"]["listRefused"], json!(["prior"]));
            assert_eq!(jsonReply["iWarningCount"], iWarnings);
            let listWarnings = jsonReply["saWarnings"].as_array().unwrap();
            assert_eq!(listWarnings.len(), iWarnings);
            assert_eq!(listWarnings[iWarnings - 2], "host notice");
            assert_eq!(listWarnings[iWarnings - 1], "host display");
            let listParsed = jsonReply["listParsedWarnings"].as_array().unwrap();
            assert_eq!(listParsed.len(), iWarnings);
            assert_eq!(listParsed[iWarnings - 3]["sAction"], "view-log");
            assert_eq!(listParsed[iWarnings - 1]["sLine"], "host display");
        }
    }

    #[tokio::test]
    async fn fnCarryCurrentLimitsAndAdviceThroughTheSettledReport() {
        use crate::containerLimits::DesiredContainerLimits;
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        for (iGigabytes, iCount) in [(1, 1), (6, 0)] {
            let recordReport = ReadinessReport::foptionalrecordReadProbe(0, "MARKER_PRESENT\n{}", recordPolicy)
                .unwrap();
            let jsonReply = recordReport.fjsonBuildReadinessReply(async || {
                let mut recordDetails = frecordCollectFixture("open");
                let recordInspection = serde_json::from_value(json!({"HostConfig":{"Memory":6442450944_i64}})).unwrap();
                let recordLimits = DesiredContainerLimits::foptionalrecordResolve("1", 4, f64::from(iGigabytes)).unwrap();
                recordDetails.saResourceLimitDrift = recordLimits.fsaDescribeDrift(&recordInspection);
                recordDetails.saResourceAdvisories = recordLimits.fsaDescribeAdvisories(true);
                recordDetails
            }).await.unwrap();
            let listDrift = jsonReply["listResourceLimitDrift"].as_array().unwrap();
            let listAdvice = jsonReply["listResourceAdvisories"].as_array().unwrap();
            assert_eq!(listDrift.len(), iCount);
            assert_eq!(listAdvice.len(), iCount);
            if iCount > 0 {
                assert!(listDrift[0].as_str().unwrap().contains("6 GB memory limit"));
                assert!(listAdvice[0].as_str().unwrap().contains("1 GB memory limit"));
            }
        }
    }

    #[test]
    fn fnChooseActionsOnlyForRecognizedWarningLines() {
        for (sCode, sExpected) in [
            ("pip-not-a-package","set-reference"), ("clone-branch","change-branch"), ("c-build","view-log"),
            ("clone-auth","view-log"), ("clone-network","view-log"), ("clone-unknown","view-log"),
            ("pip-install","view-log"), ("pip-requirements","view-log"), ("dns-resolved",""),
        ] {
            let jsonRow = fjsonParseWarning(&format!("\tproject  : {sCode}:  reason: other \n"));
            assert_eq!(jsonRow["sSubject"], "project");
            assert_eq!(jsonRow["sCode"], sCode);
            assert_eq!(jsonRow["sReason"], "reason: other");
            assert_eq!(jsonRow["sAction"], sExpected);
        }
        for sLine in ["plain text", "project: c-build", "project: future: details", "project:  clone-auth: detail"] {
            assert_eq!(fjsonParseWarning(sLine), json!({"sLine":sLine,"sSubject":"","sCode":"","sReason":sLine,
                "sAction":"","listDroppedPackages":[]}));
        }
    }

    #[test]
    fn fnOfferOnlyTheListedPackagesInFirstMentionOrder() {
        let jsonRow = fjsonParseWarning("source: requirements-dropped: list: skip these: B_Name a.b b-name 0X -bad _bad a!=3 ä");
        assert_eq!(jsonRow["listDroppedPackages"], json!(["b-name","a.b","0x"]));
        assert_eq!(jsonRow["sAction"], "add-packages");
        for sReason in ["no colon", "missing: -bad", "list: alias: +bad", "list: "] {
            let jsonOther = fjsonParseWarning(&format!("source: requirements-dropped: {sReason}"));
            assert_eq!(jsonOther["sAction"], "");
            assert_eq!(jsonOther["listDroppedPackages"], json!([]));
        }
    }
}
