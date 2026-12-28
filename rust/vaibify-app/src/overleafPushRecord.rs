//! The project's record of which figure went to which place on Overleaf at each push. The
//! comparison with Overleaf reads it, so a damaged record is an error: taken for an empty one,
//! it would be replaced, and the earlier pushes would be forgotten.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use std::collections::BTreeMap;
use crate::overleafMirror::fsReadRemotePath;

/// Read the record as an object. `optionalsFile` is nothing only if there is no such file.
fn fjsonReadRecord(optionalsFile: Option<&str>) -> Result<Value, String> {
    let Some(sFile) = optionalsFile else { return Ok(json!({})) };
    serde_json::from_str::<Value>(sFile).ok().filter(Value::is_object).ok_or_else(|| "The record of pushes to Overleaf is damaged".into())
}

/// Give the place on Overleaf of each figure that was pushed at a commit. An early form of the
/// record only lists the figures; its places are unknown, so each stands for itself and a
/// comparison finds a difference, never a false agreement.
pub(crate) fn fdictReadPush(optionalsFile: Option<&str>, sCommit: &str) -> Result<BTreeMap<String, String>, String> {
    let jsonRecord = fjsonReadRecord(optionalsFile)?;
    let fsReadPath = |jsonPath: &Value| jsonPath.as_str().map(str::to_string).ok_or_else(|| format!("The record of the push at {sCommit} is damaged"));
    match jsonRecord.get(sCommit) {
        None => Ok(BTreeMap::new()),
        Some(Value::Object(dictPaths)) => dictPaths.iter().map(|tPath| Ok((tPath.0.clone(), fsReadPath(tPath.1)?))).collect(),
        Some(Value::Array(listPaths)) => listPaths.iter().map(|jsonPath| Ok((fsReadPath(jsonPath)?, fsReadPath(jsonPath)?))).collect(),
        _ => Err(format!("The record of the push at {sCommit} is damaged")),
    }
}

/// Add a push to the record and give the whole record back. As in Python, a second push at the
/// same commit takes the place of the first: the figures of the first are no longer listed.
pub(crate) fn fjsonAddPush(optionalsFile: Option<&str>, sCommit: &str, saFigures: &[String], sFolder: &str) -> Result<Value, String> {
    if sCommit.is_empty() { return Err("A push without a commit cannot be recorded".into()); }
    let mut jsonRecord = fjsonReadRecord(optionalsFile)?;
    let mut dictPaths = BTreeMap::new();
    for sFigure in saFigures { dictPaths.insert(sFigure, fsReadRemotePath(sFigure, sFolder)?); }
    jsonRecord[sCommit] = json!(dictPaths);
    Ok(jsonRecord)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadWhatWasPushedAtACommit() {
        let sFile = r#"{"c1":{"a/x.pdf":"figures/x.pdf"}, "c2":["a/y.pdf"], "c3":7, "c4":{"a":3}, "c5":[3], "c6":null}"#;
        let fsRead = |sCommit: &str| fdictReadPush(Some(sFile), sCommit).map(|dictPaths| json!(dictPaths).to_string());
        assert_eq!((fsRead("c1").unwrap(), fsRead("c2").unwrap(), fsRead("c9").unwrap()), (r#"{"a/x.pdf":"figures/x.pdf"}"#.into(), r#"{"a/y.pdf":"a/y.pdf"}"#.into(), "{}".into()));
        for sCommit in ["c3", "c4", "c5", "c6"] { assert!(fsRead(sCommit).unwrap_err().contains(sCommit), "{sCommit}"); }
        assert!(fdictReadPush(None, "c1").unwrap().is_empty());
        for sDamaged in ["", "[]", "{", "null"] { assert!(fdictReadPush(Some(sDamaged), "c1").is_err(), "{sDamaged}"); }
    }

    #[test]
    fn fnKeepEarlierPushesInTheRecord() {
        let saFigures = ["a/x.pdf".to_string(), "y.pdf".to_string()];
        assert_eq!(fjsonAddPush(Some(r#"{"c1":["old"]}"#), "c2", &saFigures, "./figures/").unwrap(), json!({"c1":["old"], "c2":{"a/x.pdf":"figures/x.pdf", "y.pdf":"figures/y.pdf"}}));
        assert_eq!(fjsonAddPush(None, "c", &[], "").unwrap(), json!({"c":{}}));
        assert!(fjsonAddPush(Some("{"), "c", &saFigures, "").is_err() && fjsonAddPush(None, "", &saFigures, "").is_err() && fjsonAddPush(None, "c", &saFigures, "/x").is_err());
    }
}
