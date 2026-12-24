//! Lines a run writes about its date, settings and processor before its first step.
#![forbid(unsafe_code)]

use std::io;
use serde_json::Value;

const S_DEGRADED: &str = "WARNING: SOURCE_DATE_EPOCH could not be derived from the project repository HEAD; \
    this run's figures and archives are not byte-reproducible.";

fn ferrorRefuse(sField: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, format!("Malformed run setting: {sField}"))
}

fn fsReadText<'a>(jsonParent: &'a Value, sField: &str) -> io::Result<&'a str> {
    match &jsonParent[sField] {
        Value::Null => Ok(""),
        Value::String(sText) => Ok(sText),
        _ => Err(ferrorRefuse(sField)),
    }
}

/// Return the named object. Null stands for an absent or null field.
fn fjsonReadObject<'a>(jsonParent: &'a Value, sField: &str) -> io::Result<&'a Value> {
    let jsonField = &jsonParent[sField];
    if jsonField.is_null() || jsonField.is_object() { Ok(jsonField) } else { Err(ferrorRefuse(sField)) }
}

fn fnRequireVariables(jsonVariables: &Value) -> io::Result<()> {
    if jsonVariables.is_object() { Ok(()) } else { Err(ferrorRefuse("run variables")) }
}

fn fsReadReason(jsonParent: &Value) -> io::Result<&str> {
    jsonParent["sReason"].as_str().ok_or_else(|| ferrorRefuse("sReason"))
}

/// Return the log lines naming the run's date source, its applied settings
/// and, when no date applied, the loss of byte reproducibility.
pub(crate) fn fsaDescribeRunSettings(jsonVariables: &Value) -> io::Result<Vec<String>> {
    fnRequireVariables(jsonVariables)?;
    let mut saLines = Vec::new();
    let sEpochSource = fsReadText(jsonVariables, "__sDeterminismEpochSource")?;
    if !sEpochSource.is_empty() { saLines.push(sEpochSource.to_owned()); }
    let jsonSettings = fjsonReadObject(jsonVariables, "__dictExecutionSettings")?;
    if jsonSettings.as_object().is_some_and(|dictSettings| !dictSettings.is_empty()) {
        let mut saApplied = Vec::new();
        for (sKey, jsonValue) in fjsonReadObject(jsonSettings, "dictApplied")?.as_object().into_iter().flatten() {
            saApplied.push(format!("{sKey}={}", jsonValue.as_str().ok_or_else(|| ferrorRefuse(sKey))?));
        }
        let sApplied = if saApplied.is_empty() { "no settings requested".to_owned() }
            else { format!("applied {}", saApplied.join(", ")) };
        let mut sLine = format!("Execution profile {}: {sApplied}", fsReadText(jsonSettings, "sProfileId")?);
        let sReason = fsReadText(fjsonReadObject(jsonSettings, "dictDecision")?, "sReason")?;
        if !sReason.is_empty() { sLine.push_str(&format!("; {sReason}")); }
        saLines.push(sLine);
    }
    match &jsonVariables["__bDeterminismApplied"] {
        Value::Bool(true) => {}
        Value::Null | Value::Bool(false) => saLines.push(S_DEGRADED.to_owned()),
        _ => return Err(ferrorRefuse("__bDeterminismApplied")),
    }
    Ok(saLines)
}

fn fsaDescribeProbeConcerns(jsonProbe: &Value) -> io::Result<Vec<String>> {
    let sState = fsReadText(jsonProbe, "sNumpyState")?;
    if sState.starts_with("NumPy refused") { return Ok(vec![format!("{sState}. Every step that imports NumPy will fail.")]); }
    let sVersion = fsReadText(jsonProbe, "sNumpyVersion")?;
    let mut saConcerns = Vec::new();
    for (sName, jsonJudged) in fjsonReadObject(jsonProbe, "dictNumpyDisabledFeatures")?.as_object().into_iter().flatten() {
        if jsonJudged["sStatus"].as_str().ok_or_else(|| ferrorRefuse("sStatus"))? == "applied" { continue; }
        saConcerns.push(format!("NumPy {sVersion} did not apply NPY_DISABLE_CPU_FEATURES={sName}: {}. Outputs from NumPy's \
            vectorized math may differ from a computer whose NumPy honors the setting.", fsReadReason(jsonJudged)?));
    }
    let jsonProduct = fjsonReadObject(jsonProbe, "dictMatrixProduct")?;
    if matches!(fsReadText(jsonProduct, "sState")?, "crashed" | "timed out") {
        let sCore = fsReadText(fjsonReadObject(jsonProbe, "dictOpenblas")?, "sCoreName")?;
        let sKernel = if sCore.is_empty() { String::new() } else { format!(" (OpenBLAS kernel {sCore})") };
        saConcerns.push(format!("Multiplying two 1000x1000 matrices with NumPy {sVersion} {} under these settings{sKernel}. \
            Steps that multiply matrices with NumPy can fail the same way on this processor under this execution profile.",
            fsReadReason(jsonProduct)?));
    }
    Ok(saConcerns)
}

/// Return the warnings the settings earn. A floor that is not applicable to
/// this processor earns none, and neither does a probe that did not run.
pub(crate) fn fsaDescribeExecutionWarnings(jsonVariables: &Value) -> io::Result<Vec<String>> {
    fnRequireVariables(jsonVariables)?;
    let jsonSettings = fjsonReadObject(jsonVariables, "__dictExecutionSettings")?;
    let jsonDecision = fjsonReadObject(jsonSettings, "dictDecision")?;
    let mut saWarnings = Vec::new();
    if fsReadText(jsonDecision, "sFloorState")? == "not applied" {
        let sReason = if jsonDecision["sReason"].is_null() { "floor not applied" } else { fsReadReason(jsonDecision)? };
        saWarnings.push(format!("{sReason}. The {} profile's other settings still apply, but outputs that depend on the \
            processor's instructions may differ from a computer that honors the floor.", fsReadText(jsonSettings, "sProfileId")?));
    }
    let jsonProbe = &jsonVariables["__dictExecutionProbe"];
    if jsonProbe.is_object() { saWarnings.extend(fsaDescribeProbeConcerns(jsonProbe)?); }
    Ok(saWarnings)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnNameTheDateSourceTheSettingsAndTheirReason() {
        assert_eq!(fsaDescribeRunSettings(&json!({})).unwrap(), [S_DEGRADED]);
        assert_eq!(fsaDescribeRunSettings(&json!({"__sDeterminismEpochSource":"dated by HEAD", "__bDeterminismApplied":true,
            "__dictExecutionSettings":{"sProfileId":"portable", "dictApplied":{"Z_B":"", "OMP_NUM_THREADS":"1"},
                "dictDecision":{"sReason":"floor met"}}})).unwrap(),
            ["dated by HEAD", "Execution profile portable: applied OMP_NUM_THREADS=1, Z_B=; floor met"]);
        assert_eq!(fsaDescribeRunSettings(&json!({"__bDeterminismApplied":false, "__dictExecutionSettings":{"sProfileId":"native"}}))
            .unwrap(), ["Execution profile native: no settings requested", S_DEGRADED]);
        assert_eq!(fsaDescribeRunSettings(&json!({"__bDeterminismApplied":true, "__dictExecutionSettings":{}})).unwrap(), [""; 0]);
    }

    #[test]
    fn fnWarnOnlyAboutSettingsThatDidNotTakeEffect() {
        let jsonVariables = json!({"__dictExecutionSettings":{"sProfileId":"portable",
            "dictDecision":{"sFloorState":"not applied", "sReason":"no avx2"}},
            "__dictExecutionProbe":{"sNumpyState":"installed", "sNumpyVersion":"2.1",
                "dictNumpyDisabledFeatures":{"B":{"sStatus":"fixed at build", "sReason":"built in"}, "A":{"sStatus":"applied"}},
                "dictMatrixProduct":{"sState":"crashed", "sReason":"died"}, "dictOpenblas":{"sCoreName":"Haswell"}}});
        assert_eq!(fsaDescribeExecutionWarnings(&jsonVariables).unwrap(), [
            "no avx2. The portable profile's other settings still apply, but outputs that depend on the processor's instructions \
                may differ from a computer that honors the floor.",
            "NumPy 2.1 did not apply NPY_DISABLE_CPU_FEATURES=B: built in. Outputs from NumPy's vectorized math may differ from \
                a computer whose NumPy honors the setting.",
            "Multiplying two 1000x1000 matrices with NumPy 2.1 died under these settings (OpenBLAS kernel Haswell). Steps that \
                multiply matrices with NumPy can fail the same way on this processor under this execution profile."]);
        for jsonQuiet in [json!({}), json!({"__dictExecutionProbe":"probe not run in host mode"}),
            json!({"__dictExecutionSettings":{"dictDecision":{"sFloorState":"not applicable", "sReason":"arm64"}}}),
            json!({"__dictExecutionProbe":{"dictMatrixProduct":{"sState":"failed", "sReason":"raised"}}})] {
            assert_eq!(fsaDescribeExecutionWarnings(&jsonQuiet).unwrap(), [""; 0], "{jsonQuiet}");
        }
        assert_eq!(fsaDescribeExecutionWarnings(&json!({"__dictExecutionProbe":{"sNumpyState":"NumPy refused: X",
            "dictMatrixProduct":{"sState":"crashed"}}})).unwrap(), ["NumPy refused: X. Every step that imports NumPy will fail."]);
    }

    #[test]
    fn fnRefuseMalformedSettingsInsteadOfOmittingAWarning() {
        for jsonVariables in [json!([]), json!("x"), Value::Null] {
            assert_eq!(fsaDescribeRunSettings(&jsonVariables).unwrap_err().to_string(), "Malformed run setting: run variables");
            assert_eq!(fsaDescribeExecutionWarnings(&jsonVariables).unwrap_err().to_string(), "Malformed run setting: run variables");
        }
        for (jsonVariables, sField) in [
            (json!({"__dictExecutionSettings":[]}), "__dictExecutionSettings"),
            (json!({"__dictExecutionSettings":{"dictDecision":{"sFloorState":3}}}), "sFloorState"),
            (json!({"__dictExecutionProbe":{"dictNumpyDisabledFeatures":{"A":{}}}}), "sStatus"),
            (json!({"__dictExecutionProbe":{"dictNumpyDisabledFeatures":{"A":{"sStatus":"not applied"}}}}), "sReason"),
            (json!({"__dictExecutionProbe":{"dictMatrixProduct":{"sState":"timed out"}}}), "sReason"),
        ] {
            assert_eq!(fsaDescribeExecutionWarnings(&jsonVariables).unwrap_err().to_string(),
                format!("Malformed run setting: {sField}"));
        }
        for (jsonVariables, sField) in [(json!({"__bDeterminismApplied":1}), "__bDeterminismApplied"),
            (json!({"__dictExecutionSettings":{"dictApplied":{"OMP_NUM_THREADS":1}}}), "OMP_NUM_THREADS")] {
            assert_eq!(fsaDescribeRunSettings(&jsonVariables).unwrap_err().to_string(),
                format!("Malformed run setting: {sField}"));
        }
    }
}
