//! The settings under which a run executes its steps: what the project's profile asks for, what
//! this processor can honor, and the date that figures and archives carry. The caller runs the
//! two readings in the container and passes on what they printed.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::imageDeposit::fbIsBlank;
use crate::levelThreeBlockers::flistSplitLines;
use crate::reproduceSteps::fsQuoteForShell;
use crate::rerunStart::{fbIsPlainSetting, LIST_SETTINGS};

pub(crate) const S_CAPABILITIES_MARK: &str = "VAIBIFY_RERUN_CAPABILITIES ";
pub(crate) const S_PROBE_MARK: &str = "VAIBIFY_RERUN_PROBE ";
const LIST_LEVELS: [&str; 3] = ["x86-64-v2", "x86-64-v3", "x86-64-v4"];
pub(crate) const S_NO_DATE: &str = "WARNING: SOURCE_DATE_EPOCH could not be derived from the project repository HEAD; this run's figures and archives are not byte-reproducible.";

/// Build the command that reads the processor. Every setting is unset for it, so that nothing
/// the image exports can change the reading.
pub(crate) fn flistBuildReading(jsonProfile: &Value, sProgram: &str) -> Vec<String> {
    let sFloorKeys = jsonProfile["listFloorKeys"].as_array().into_iter().flatten().filter_map(Value::as_str).collect::<Vec<_>>().join(",");
    let iterUnset = LIST_SETTINGS.iter().flat_map(|sKey| ["-u", *sKey]);
    ["env"].into_iter().chain(iterUnset).chain(["python3", "-I", "-c", sProgram, "capabilities", "--required-level", jsonProfile["sRequiredLevel"].as_str().unwrap_or_default(), "--floor-keys", &sFloorKeys, "--machine"]).map(String::from).collect()
}

/// Build the command that loads NumPy under exactly the prefix that every step gets.
pub(crate) fn flistBuildProbe(sPrefix: &str, sProgram: &str) -> Vec<String> {
    ["bash", "-c", &format!("{sPrefix}exec python3 -c \"$1\" probe --machine"), "vaibifyProbe", sProgram].map(String::from).to_vec()
}

/// Read the record that a reading printed on the last line with its mark. `resultRun` is the
/// exit code and the output, or a fixed word for the kind of failure: the record is published, so
/// the words of an error, which can hold a path of this computer, must not enter it.
pub(crate) fn fjsonReadPrinted(resultRun: Result<(i64, &str), &'static str>, sMark: &str) -> Result<Value, String> {
    let (iExitCode, sOutput) = resultRun.map_err(|sError| format!("it could not run: {sError}"))?;
    let optionaljsonRecord = flistSplitLines(sOutput).into_iter().rev().find_map(|sLine| sLine.strip_prefix(sMark)).and_then(|sText| serde_json::from_str::<Value>(sText).ok());
    optionaljsonRecord.filter(|jsonRecord| iExitCode == 0 && jsonRecord.is_object()).ok_or_else(|| format!("it exited {iExitCode} with no record"))
}

/// Give what is known about the processor. A reading that failed gives an unreadable one, which
/// says why.
pub(crate) fn fjsonDescribeProcessor(resultRecord: &Result<Value, String>) -> Value {
    let (jsonRecord, sFailure) = match resultRecord { Ok(jsonRecord) => (jsonRecord, "no capabilities recorded"), Err(sError) => (&Value::Null, sError.as_str()) };
    let mut jsonCapabilities = if jsonRecord["dictCapabilities"].is_object() { jsonRecord["dictCapabilities"].clone() } else {
        json!({"bReadable":false, "sVendor":"", "sLevel":"", "iVisibleCores":0, "sArchitecture":"", "sUnreadableReason":format!("the capability reading failed: {sFailure}")})
    };
    jsonCapabilities["listSettingsPresent"] = if jsonRecord["listSettingsPresent"].is_array() { jsonRecord["listSettingsPresent"].clone() } else { json!([]) };
    jsonCapabilities
}

/// Decide whether this processor has the instructions that the profile asks for. If not, or if
/// nobody knows, the settings that need them are dropped, and the reason says which it is.
fn fjsonDecideFloor(jsonCapabilities: &Value, sRequired: &str, listFloorKeys: &[Value]) -> Value {
    let fjsonDecide = |sState: &str, sReason: String| {
        let mut saDropped: Vec<&str> = if sReason.is_empty() { Vec::new() } else { listFloorKeys.iter().filter_map(Value::as_str).collect() };
        saDropped.sort_unstable();
        json!({"sFloorState":sState, "listDroppedKeys":saDropped, "sReason":sReason})
    };
    if sRequired.is_empty() || listFloorKeys.is_empty() { return fjsonDecide("not requested", String::new()); }
    if jsonCapabilities["sProcessorFamily"] == "arm64" {
        let sEmulated = if ["x86_64", "amd64"].iter().any(|sName| jsonCapabilities["sArchitecture"] == *sName) { " (this process runs under emulation)" } else { "" };
        return fjsonDecide("not applicable", format!("floor not applicable: {sRequired} is an x86-64 instruction level and this computer's processor is arm64{sEmulated}"));
    }
    if fbIsBlank(&jsonCapabilities["bReadable"]) {
        let sWhy = jsonCapabilities["sUnreadableReason"].as_str().filter(|sReason| !sReason.is_empty()).map_or_else(String::new, |sReason| format!(" ({sReason})"));
        return fjsonDecide("not applied", format!("floor not applied: capabilities unreadable on this host{sWhy}"));
    }
    let foptionaliRank = |sLevel: &str| LIST_LEVELS.iter().position(|sKnown| *sKnown == sLevel);
    let (optionaliHere, optionaliNeeded) = (foptionaliRank(jsonCapabilities["sLevel"].as_str().unwrap_or_default()), foptionaliRank(sRequired));
    if optionaliNeeded.is_some() && optionaliHere >= optionaliNeeded { return fjsonDecide("applied", String::new()); }
    fjsonDecide("not applied", format!("floor not applied: this processor lacks {sRequired}"))
}

/// Report whether a setting is a known one with a plain value. No other reaches the shell.
fn fbCanBeWritten(sKey: &str, jsonValue: &Value) -> bool { LIST_SETTINGS.contains(&sKey) && jsonValue.as_str().is_some_and(fbIsPlainSetting) }

/// Decide the settings of a run, and keep apart what was asked for, dropped and applied. One
/// that cannot be written does not count as applied.
pub(crate) fn fjsonDecideSettings(jsonProfile: &Value, jsonCapabilities: &Value) -> Value {
    let jsonDecision = fjsonDecideFloor(jsonCapabilities, jsonProfile["sRequiredLevel"].as_str().unwrap_or_default(), jsonProfile["listFloorKeys"].as_array().map_or(&[], Vec::as_slice));
    let jsonDropped = jsonDecision["listDroppedKeys"].clone();
    let mut jsonApplied = jsonProfile["dictRequested"].clone();
    if let Some(dictApplied) = jsonApplied.as_object_mut() { dictApplied.retain(|sKey, jsonValue| !jsonDropped.as_array().is_some_and(|listDropped| listDropped.contains(&json!(sKey))) && fbCanBeWritten(sKey, jsonValue)); }
    json!({"sProfileId":jsonProfile["sProfileId"], "dictRequested":jsonProfile["dictRequested"], "sRequiredLevel":jsonProfile["sRequiredLevel"], "listFloorKeys":jsonProfile["listFloorKeys"],
        "dictCapabilities":jsonCapabilities, "dictDecision":jsonDecision, "listDropped":jsonDropped, "dictApplied":jsonApplied})
}

/// Write the settings as shell text. A dropped one is unset, so that a value of the image
/// cannot take its place. Only known settings with plain values are written.
pub(crate) fn fsWriteSettings(jsonSettings: &Value) -> String {
    let iterDropped = jsonSettings["listDropped"].as_array().into_iter().flatten().filter_map(Value::as_str).filter(|sKey| LIST_SETTINGS.contains(sKey)).map(|sKey| format!("unset {sKey} && "));
    let iterApplied = jsonSettings["dictApplied"].as_object().into_iter().flatten().filter(|(sKey, jsonValue)| fbCanBeWritten(sKey, jsonValue)).map(|(sKey, jsonValue)| format!("export {sKey}={} && ", fsQuoteForShell(jsonValue.as_str().unwrap_or_default())));
    iterDropped.chain(iterApplied).collect()
}

/// Write the date and the salt of matplotlib as shell text. The salt has no variable, so it goes
/// into a file in a folder of this run, named by `sToken`. Folders that no run has touched for
/// half a day are removed. A date that is not known writes nothing.
fn fsWriteDate(iEpoch: i64, sToken: &str) -> String {
    if iEpoch <= 0 { return String::new(); }
    let sFolder = fsQuoteForShell(&format!("/tmp/vaibifyMatplotlib.{sToken}"));
    format!("export SOURCE_DATE_EPOCH={iEpoch} && find '/tmp' -maxdepth 1 -type d -name 'vaibifyMatplotlib.*' -mmin +720 -exec rm -rf {{}} + 2>/dev/null || true && export MPLCONFIGDIR={sFolder} && {{ mkdir -p -m 700 {sFolder} && printf '%s\\n' \"svg.hashsalt: {iEpoch}\" > {sFolder}/matplotlibrc.$$ && mv -f {sFolder}/matplotlibrc.$$ {sFolder}/matplotlibrc || echo 'vaibify: matplotlib svg.hashsalt not pinned' >&2; }} && ")
}

/// Write the text that stands before every command of a run in a container. `sToken` is new for
/// every run, because two runs with one folder would mix their salts.
pub(crate) fn fsWritePrefix(iEpoch: i64, sToken: &str, jsonSettings: &Value, sWorkflow: &str) -> Result<String, String> {
    if sToken.is_empty() || !sToken.bytes().all(|iByte| iByte.is_ascii_alphanumeric()) { return Err("The run has no name of its own, so nothing was started.".into()); }
    let sNamed = if sWorkflow.is_empty() { String::new() } else { format!("export VAIBIFY_ACTIVE_WORKFLOW_SLUG={} && ", fsQuoteForShell(sWorkflow)) };
    Ok(format!("{}{}{sNamed}", fsWriteDate(iEpoch, sToken), fsWriteSettings(jsonSettings)))
}

/// Choose the date of a run and say why. A rerun gives it. A reader uses the author's, because a
/// figure dated otherwise could never be the same file. Everyone else dates from the last commit.
/// `resultRecorded` is the author's date with whose manifest this is, or a fixed phrase that says
/// why there is none. A date that is not positive means none: show `S_NO_DATE`, not the reason.
pub(crate) fn ftChooseDate(iGiven: i64, resultRecorded: Result<(i64, &str), &'static str>, iHead: i64) -> (i64, String) {
    if iGiven > 0 { return (iGiven, "the explicit override".into()); }
    let sWhyNot = match resultRecorded {
        Err(sReason) => sReason.to_string(),
        Ok((iRecorded, _)) if iRecorded <= 0 => "the environment records no epoch".into(),
        Ok((iRecorded, "foreign")) => return (iRecorded, "replaying the author's recorded epoch".into()),
        Ok((_, "own")) => "the manifest is this project's own".into(),
        Ok(_) => "whose manifest this is could not be determined".into(),
    };
    (iHead, format!("dating from HEAD ({sWhyNot})"))
}

/// Write the line of the run log that names the profile and the settings.
pub(crate) fn fsDescribeSettings(jsonSettings: &Value) -> String {
    let sApplied = jsonSettings["dictApplied"].as_object().into_iter().flatten().map(|(sKey, jsonValue)| format!("{sKey}={}", jsonValue.as_str().unwrap_or_default())).collect::<Vec<_>>().join(", ");
    let sDone = if sApplied.is_empty() { "no settings requested".into() } else { format!("applied {sApplied}") };
    let sReason = jsonSettings["dictDecision"]["sReason"].as_str().filter(|sReason| !sReason.is_empty()).map_or_else(String::new, |sReason| format!("; {sReason}"));
    format!("Execution profile {}: {sDone}{sReason}", jsonSettings["sProfileId"].as_str().unwrap_or_default())
}

/// List what the probe saw fail under the settings. NumPy that ignores a setting says nothing
/// about it itself.
fn flistDescribeProbe(jsonProbe: &Value) -> Vec<String> {
    let fsRead = |jsonPart: &Value| jsonPart.as_str().unwrap_or_default().to_string();
    let (sState, sVersion) = (fsRead(&jsonProbe["sNumpyState"]), fsRead(&jsonProbe["sNumpyVersion"]));
    if sState.starts_with("NumPy refused") { return vec![format!("{sState}. Every step that imports NumPy will fail.")]; }
    let mut saConcerns: Vec<String> = jsonProbe["dictNumpyDisabledFeatures"].as_object().into_iter().flatten().filter(|(_, jsonJudged)| jsonJudged["sStatus"] != "applied")
        .map(|(sName, jsonJudged)| format!("NumPy {sVersion} did not apply NPY_DISABLE_CPU_FEATURES={sName}: {}. Outputs from NumPy's vectorized math may differ from a computer whose NumPy honors the setting.", fsRead(&jsonJudged["sReason"]))).collect();
    let jsonProduct = &jsonProbe["dictMatrixProduct"];
    if jsonProduct["sState"] == "crashed" || jsonProduct["sState"] == "timed out" {
        let sCore = fsRead(&jsonProbe["dictOpenblas"]["sCoreName"]);
        let sKernel = if sCore.is_empty() { String::new() } else { format!(" (OpenBLAS kernel {sCore})") };
        saConcerns.push(format!("Multiplying two 1000x1000 matrices with NumPy {sVersion} {} under these settings{sKernel}. Steps that multiply matrices with NumPy can fail the same way on this processor under this execution profile.", fsRead(&jsonProduct["sReason"])));
    }
    saConcerns
}

/// List the warnings at the start of a run. A processor of another family earns none, because
/// nothing about this computer could change it; the run log says it.
pub(crate) fn flistWarnOfSettings(jsonSettings: &Value, jsonProbe: &Value) -> Vec<String> {
    let jsonDecision = &jsonSettings["dictDecision"];
    let optionalsFloor = (jsonDecision["sFloorState"] == "not applied").then(|| format!("{}. The {} profile's other settings still apply, but outputs that depend on the processor's instructions may differ from a computer that honors the floor.", jsonDecision["sReason"].as_str().unwrap_or("floor not applied"), jsonSettings["sProfileId"].as_str().unwrap_or_default()));
    optionalsFloor.into_iter().chain(flistDescribeProbe(jsonProbe)).collect()
}

/// Describe the probe for the record. `optionalresultRecord` is nothing for a project without a
/// container, where the probe would look at another NumPy.
pub(crate) fn fjsonDescribeProbe(optionalresultRecord: Option<Result<Value, String>>) -> Value {
    match optionalresultRecord {
        None => json!({"sProbeState":"probe not run in host mode"}),
        Some(Err(sFailure)) => json!({"sProbeState":format!("the probe did not run: {sFailure}")}),
        Some(Ok(mut jsonProbe)) => { jsonProbe["sProbeState"] = json!("ran"); jsonProbe }
    }
}

/// Build the context of a run, which every output it makes will name.
pub(crate) fn fjsonBuildContext(jsonSettings: &Value, jsonProbe: &Value, sNow: &str) -> Value {
    let fjsonTake = |jsonPart: &Value| if jsonPart.is_object() { jsonPart.clone() } else { json!({}) };
    json!({"dictSettings":{"dictCapabilities":fjsonTake(&jsonSettings["dictCapabilities"]), "dictDecision":fjsonTake(&jsonSettings["dictDecision"])}, "dictProbe":fjsonTake(jsonProbe),
        "sProfileId":jsonSettings["sProfileId"].as_str().unwrap_or_default(), "dictRequested":fjsonTake(&jsonSettings["dictRequested"]), "dictApplied":fjsonTake(&jsonSettings["dictApplied"]), "sRecordedUtc":sNow})
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::executionProfile::fjsonBuildWantedProfile;

    fn fjsonDecideAcross(jsonCapabilities: Value) -> Value { fjsonDecideSettings(&fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":"across-v1"}})).unwrap(), &jsonCapabilities) }

    #[test]
    fn fnDropWhatTheProcessorCannotHonor() {
        for (sLevel, sState, iApplied) in [("x86-64-v2", "not applied", 2), ("x86-64-v3", "applied", 4), ("x86-64-v4", "applied", 4), ("", "not applied", 2)] {
            let jsonSettings = fjsonDecideAcross(json!({"bReadable":true, "sLevel":sLevel}));
            assert_eq!((&jsonSettings["dictDecision"]["sFloorState"], jsonSettings["dictApplied"].as_object().unwrap().len()), (&json!(sState), iApplied), "{sLevel}");
        }
        let jsonUnread = fjsonDecideAcross(json!({"bReadable":false, "sLevel":"x86-64-v4", "sUnreadableReason":"gone"}));
        assert_eq!(jsonUnread["dictDecision"], json!({"sFloorState":"not applied", "listDroppedKeys":["NPY_DISABLE_CPU_FEATURES", "OPENBLAS_CORETYPE"], "sReason":"floor not applied: capabilities unreadable on this host (gone)"}));
        let jsonArm = fjsonDecideAcross(json!({"sProcessorFamily":"arm64", "sArchitecture":"x86_64"}));
        assert!(jsonArm["dictDecision"]["sFloorState"] == "not applicable" && jsonArm["dictDecision"]["sReason"].as_str().unwrap().ends_with("(this process runs under emulation)"));
        assert_eq!(flistWarnOfSettings(&jsonArm, &json!({})), Vec::<String>::new());
        assert!(flistWarnOfSettings(&jsonUnread, &json!({}))[0].starts_with("floor not applied: capabilities unreadable on this host (gone). The across-v1 profile's"));
        assert_eq!(fjsonDecideSettings(&fjsonBuildWantedProfile(&json!({})).unwrap(), &json!({}))["dictDecision"]["sFloorState"], "not requested");
    }

    #[test]
    fn fnWriteOnlyKnownSettings() {
        assert_eq!(fsWriteSettings(&fjsonDecideAcross(json!({}))), "unset NPY_DISABLE_CPU_FEATURES && unset OPENBLAS_CORETYPE && export OMP_NUM_THREADS='1' && export OPENBLAS_NUM_THREADS='1' && ");
        assert_eq!(fsWriteSettings(&json!({"listDropped":["PATH"], "dictApplied":{"LD_PRELOAD":"a", "OMP_NUM_THREADS":"1;ls", "GLIBC_TUNABLES":3}})), "");
        assert_eq!(fsWritePrefix(0, "t", &json!({}), "it's").unwrap(), "export VAIBIFY_ACTIVE_WORKFLOW_SLUG='it'\\''s' && ");
        for sToken in ["", "a b", "../a"] { assert!(fsWritePrefix(7, sToken, &json!({}), "").is_err(), "{sToken}"); }
        let jsonUnchecked = fjsonDecideSettings(&json!({"dictRequested":{"OMP_NUM_THREADS":1, "PATH":"a", "GLIBC_TUNABLES":"1;ls", "OPENBLAS_CORETYPE":"Zen"}}), &json!({}));
        assert_eq!((&jsonUnchecked["dictApplied"], fsWriteSettings(&jsonUnchecked)), (&json!({"OPENBLAS_CORETYPE":"Zen"}), "export OPENBLAS_CORETYPE='Zen' && ".to_string()));
        let sDated = fsWritePrefix(7, "ab", &json!({}), "").unwrap();
        assert!(sDated.starts_with("export SOURCE_DATE_EPOCH=7 && ") && sDated.contains("\"svg.hashsalt: 7\" > '/tmp/vaibifyMatplotlib.ab'/matplotlibrc.$$"), "{sDated}");
        let saReading = flistBuildReading(&json!({"sRequiredLevel":"x86-64-v3", "listFloorKeys":["A", "B"]}), "program");
        assert_eq!((saReading.len(), &saReading[1..3], &saReading[16..]), (21, &["-u".to_string(), "OPENBLAS_CORETYPE".into()][..], &["--required-level".to_string(), "x86-64-v3".into(), "--floor-keys".into(), "A,B".into(), "--machine".into()][..]));
        assert_eq!(flistBuildProbe("export A=1 && ", "program")[2], "export A=1 && exec python3 -c \"$1\" probe --machine");
    }

    #[test]
    fn fnBelieveOnlyACompleteReading() {
        let sOutput = format!("noise\n{S_PROBE_MARK}{{\"a\":1}}\n{S_PROBE_MARK}{{\"a\":2}}\r\nmore\n");
        assert_eq!(fjsonReadPrinted(Ok((0, &sOutput)), S_PROBE_MARK), Ok(json!({"a":2})));
        for (iExitCode, sText) in [(1, sOutput.as_str()), (0, ""), (0, "VAIBIFY_RERUN_PROBE {\"a\":1}\nVAIBIFY_RERUN_PROBE {"), (0, "VAIBIFY_RERUN_PROBE []")] { assert_eq!(fjsonReadPrinted(Ok((iExitCode, sText)), S_PROBE_MARK), Err(format!("it exited {iExitCode} with no record")), "{sText}"); }
        let jsonFailed = fjsonDescribeProcessor(&fjsonReadPrinted(Err("gone".into()), S_CAPABILITIES_MARK));
        assert_eq!((&jsonFailed["bReadable"], &jsonFailed["sUnreadableReason"], &jsonFailed["listSettingsPresent"]), (&json!(false), &json!("the capability reading failed: it could not run: gone"), &json!([])));
        assert_eq!(fjsonDescribeProcessor(&Ok(json!({"listSettingsPresent":["A"], "dictCapabilities":{"sLevel":"v"}}))), json!({"sLevel":"v", "listSettingsPresent":["A"]}));
        assert_eq!(fjsonDescribeProbe(None)["sProbeState"], "probe not run in host mode");
        assert_eq!(fjsonDescribeProbe(Some(Err("no".into()))), json!({"sProbeState":"the probe did not run: no"}));
        assert_eq!(fjsonDescribeProbe(Some(Ok(json!({"a":1})))), json!({"a":1, "sProbeState":"ran"}));
    }

    #[test]
    fn fnDateTheRunAsTheAuthorDid() {
        for (iGiven, resultRecorded, iExpected, sWhy) in [(5, Ok((7, "foreign")), 5, "the explicit override"), (0, Ok((7, "foreign")), 7, "replaying the author's recorded epoch"), (0, Ok((7, "own")), 9, "dating from HEAD (the manifest is this project's own)"),
            (0, Ok((7, "unknown")), 9, "dating from HEAD (whose manifest this is could not be determined)"), (0, Ok((0, "foreign")), 9, "dating from HEAD (the environment records no epoch)"), (0, Err("no project repository"), 9, "dating from HEAD (no project repository)")] {
            assert_eq!(ftChooseDate(iGiven, resultRecorded, 9), (iExpected, sWhy.to_string()));
        }
    }

    #[test]
    fn fnTellWhatFailedUnderTheSettings() {
        let jsonProbe = json!({"sNumpyVersion":"2.1", "dictNumpyDisabledFeatures":{"A":{"sStatus":"applied", "sReason":""}, "B":{"sStatus":"not applied", "sReason":"why"}}, "dictMatrixProduct":{"sState":"crashed", "sReason":"died"}, "dictOpenblas":{"sCoreName":"Zen"}});
        let saWarnings = flistWarnOfSettings(&json!({}), &jsonProbe);
        assert!(saWarnings.len() == 2 && saWarnings[0].starts_with("NumPy 2.1 did not apply NPY_DISABLE_CPU_FEATURES=B: why. ") && saWarnings[1].contains("NumPy 2.1 died under these settings (OpenBLAS kernel Zen)."), "{saWarnings:?}");
        assert!(flistWarnOfSettings(&json!({}), &json!({"dictMatrixProduct":{"sState":"failed"}})).is_empty());
        assert_eq!(flistWarnOfSettings(&json!({}), &json!({"sNumpyState":"NumPy refused: x", "dictMatrixProduct":{"sState":"crashed"}})), ["NumPy refused: x. Every step that imports NumPy will fail."]);
        assert_eq!(fsDescribeSettings(&fjsonDecideAcross(json!({"bReadable":true, "sLevel":"x86-64-v2"}))), "Execution profile across-v1: applied OMP_NUM_THREADS=1, OPENBLAS_NUM_THREADS=1; floor not applied: this processor lacks x86-64-v3");
        assert_eq!(fsDescribeSettings(&json!({"sProfileId":"speed-v1"})), "Execution profile speed-v1: no settings requested");
        assert_eq!(fjsonBuildContext(&json!({"sProfileId":"p", "dictApplied":{"A":"1"}}), &Value::Null, "now"), json!({"dictSettings":{"dictCapabilities":{}, "dictDecision":{}}, "dictProbe":{}, "sProfileId":"p", "dictRequested":{}, "dictApplied":{"A":"1"}, "sRecordedUtc":"now"}));
    }
}
