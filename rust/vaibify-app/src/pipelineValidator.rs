//! Checks before a run. Hard errors only. The supplied readers perform every container lookup.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::io;
use serde_json::{Value, json};
use crate::journalJsonValue::fbHasPythonJsonTruth;
use crate::pipelineRunEvents::fsDisplayStepName;
use crate::pythonCharacters::{foptionalsReadUnicode, fsQuotePythonString};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use vaibify_runtime::workflowPlanning::{fsResolveStepWorkdir, fsResolveWorkflowVariables};

const SA_EXECUTED_FIELDS: [&str; 4] = ["saSetupCommands", "saDataCommands", "saPlotCommands", "saCommands"];

fn ferrorRefuse(sReason: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, sReason)
}

fn fsReadUnicode(sText: &PythonString) -> io::Result<String> {
    foptionalsReadUnicode(sText).ok_or_else(|| ferrorRefuse("Expected Unicode text without unpaired surrogates"))
}

/// A step without commands needs no working directory.
fn fbStepExecutesAnything(dictStep: &DecodedJournalObject) -> io::Result<bool> {
    let fbHasValue = |sField| dictStep.foptionaljsonFind(sField).is_some_and(fbHasPythonJsonTruth);
    if SA_EXECUTED_FIELDS.into_iter().any(fbHasValue) || fbHasValue("saTestCommands") { return Ok(true); }
    let Some(jsonTests) = dictStep.foptionaljsonFind("dictTests").filter(|jsonTests| fbHasPythonJsonTruth(jsonTests)) else {
        return Ok(false);
    };
    let DecodedJournalValue::Object(dictTests) = jsonTests else { return Err(ferrorRefuse("dictTests must be an object")); };
    Ok(dictTests.flistBorrowEntries().iter().any(|(_, jsonCategory)| match jsonCategory {
        DecodedJournalValue::Object(dictCategory) =>
            dictCategory.foptionaljsonFind("saCommands").is_some_and(fbHasPythonJsonTruth),
        DecodedJournalValue::Array(listCommands) => !listCommands.is_empty(),
        _ => false,
    }))
}

/// Run results attach to steps by id, so an unusable id stops the run first.
fn foptionalsDescribeStepIdConflict(listSteps: &[DecodedJournalValue]) -> io::Result<Option<String>> {
    let mut dictSeenAt: BTreeMap<&PythonString, usize> = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let DecodedJournalValue::Object(dictStep) = jsonStep else { continue; };
        let iNumber = iIndex + 1;
        let sId = match dictStep.foptionaljsonFind("sStepId") {
            Some(DecodedJournalValue::String(sId)) if sId.fiReadLength() != 0 => sId,
            None | Some(DecodedJournalValue::Null | DecodedJournalValue::String(_)) => return Ok(Some(format!(
                "Step{iNumber:02} has no sStepId; run results cannot be attributed by identity"))),
            Some(jsonId) => return Ok(Some(format!("Step{iNumber:02} has a non-string sStepId ({}); step ids must be strings",
                fsReadUnicode(&fsDisplayStepName(jsonId)?)?))),
        };
        if let Some(iFirst) = dictSeenAt.insert(sId, iNumber) {
            return Ok(Some(format!("Step{iFirst:02} and Step{iNumber:02} share sStepId {}; step ids must be unique so \
                results and cross-step references cannot attach to the wrong step", fsQuotePythonString(sId))));
        }
    }
    Ok(None)
}

/// Return the script or program to look for. None means there is nothing to check.
fn foptionalsFindCommandProgram(sCommand: &str) -> Option<&str> {
    let saTokens: Vec<&str> = sCommand.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)))
        .filter(|sToken| !sToken.is_empty()).collect();
    let sFirst = *saTokens.first()?;
    if matches!(sFirst, "python" | "python3") {
        let mut iterArguments = saTokens[1..].iter();
        while let Some(&sToken) = iterArguments.next() {
            match sToken {
                "-c" | "-m" | "-e" => break,
                "-W" | "-X" | "--check-hash-based-pycs" => { let _ = iterArguments.next(); }
                _ if sToken.starts_with('-') => {}
                _ => return Some(sToken),
            }
        }
    }
    if matches!(sFirst, "cd" | "cp" | "echo" | "rm" | "mkdir" | "bash") { return None; }
    Some(sFirst)
}

/// Return the errors that block a run, in step order. A directory error
/// replaces the command errors it would cause. The directory reader returns
/// its exit and output, the program reader its exit. A reader error propagates.
pub(crate) async fn fsaFindPreflightErrors<F, G>(
    dictWorkflow: &DecodedJournalObject, jsonVariables: &Value, iStartStep: usize,
    optionalsetRunStepIndices: Option<&BTreeSet<usize>>, mut genericReadDirectory: F, mut genericFindProgram: G,
) -> io::Result<Vec<String>>
where
    F: AsyncFnMut(&str) -> io::Result<(i64, String)>,
    G: AsyncFnMut(&str, &str) -> io::Result<i64>,
{
    let Some(DecodedJournalValue::Array(listSteps)) = dictWorkflow.foptionaljsonFind("listSteps") else {
        return Err(ferrorRefuse("Missing workflow steps"));
    };
    if let Some(sConflict) = foptionalsDescribeStepIdConflict(listSteps)? { return Ok(vec![sConflict]); }
    let dictVariables = jsonVariables.as_object().ok_or_else(|| ferrorRefuse("Expected run variables"))?;
    match dictVariables.get("__sExecutionProfileError") {
        None | Some(Value::Null) => {}
        Some(Value::String(sProfile)) if sProfile.is_empty() => {}
        Some(Value::String(sProfile)) => return Ok(vec![sProfile.clone()]),
        Some(_) => return Err(ferrorRefuse("Expected a text profile error")),
    }
    let mut saErrors = Vec::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let DecodedJournalValue::Object(dictStep) = jsonStep else { return Err(ferrorRefuse("Expected a workflow step")); };
        let bIncluded = optionalsetRunStepIndices.map_or_else(
            || dictStep.foptionaljsonFind("bRunEnabled").is_none_or(fbHasPythonJsonTruth),
            |setIndices| setIndices.contains(&iIndex));
        if !bIncluded || iIndex + 1 < iStartStep || !fbStepExecutesAnything(dictStep)? { continue; }
        let jsonName = dictStep.foptionaljsonFind("sName").ok_or_else(|| ferrorRefuse("Missing step name"))?;
        let sPrefix = format!("Step {} ({}): ", iIndex + 1, fsReadUnicode(&fsDisplayStepName(jsonName)?)?);
        let sDeclared = match dictStep.foptionaljsonFind("sDirectory") {
            None => String::new(),
            Some(DecodedJournalValue::String(sDirectory)) => fsReadUnicode(sDirectory)?,
            Some(_) => return Err(ferrorRefuse("sDirectory must be a string")),
        };
        let sDirectory = fsResolveStepWorkdir(&sDeclared, jsonVariables).map_err(|sReason| ferrorRefuse(&sReason))?;
        let (iExitCode, sOutput) = genericReadDirectory(&sDirectory).await?;
        let sAnswer = sOutput.trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
        if sAnswer == "missing" {
            saErrors.push(format!("{sPrefix}directory does not exist: {sDirectory}"));
            continue;
        }
        if iExitCode != 0 || sAnswer == "readonly" {
            saErrors.push(format!("{sPrefix}directory not writable: {sDirectory}"));
            continue;
        }
        for sField in SA_EXECUTED_FIELDS {
            let Some(jsonCommands) = dictStep.foptionaljsonFind(sField) else { continue; };
            let DecodedJournalValue::Array(listCommands) = jsonCommands else { return Err(ferrorRefuse("Expected a command list")); };
            for jsonCommand in listCommands {
                let DecodedJournalValue::String(sCommand) = jsonCommand else { return Err(ferrorRefuse("Expected a command string")); };
                let sResolved = fsResolveWorkflowVariables(&fsReadUnicode(sCommand)?, jsonVariables).map_err(|sReason| ferrorRefuse(&sReason))?;
                let Some(sProgram) = foptionalsFindCommandProgram(&sResolved) else { continue; };
                if genericFindProgram(&sDirectory, sProgram).await? != 0 {
                    saErrors.push(format!("{sPrefix}command not found: {sProgram} (in {sDirectory})"));
                }
            }
        }
    }
    Ok(saErrors)
}

/// Report a run refused before its first step. The log callback also delivers
/// each event it logs, and the log is written before the final event names it.
pub(crate) async fn fiReportPreflightFailure<F, G, H>(
    sAction: &str, sLogPath: &str, saErrors: &[String],
    mut genericLog: F, mut genericDeliver: G, genericWriteLog: H,
) -> io::Result<i64>
where
    F: AsyncFnMut(Value) -> io::Result<()>,
    G: AsyncFnMut(Value) -> io::Result<()>,
    H: AsyncFnOnce() -> io::Result<()>,
{
    genericLog(json!({"sType":"started", "sCommand":sAction})).await?;
    for sError in saErrors {
        genericLog(json!({"sType":"output", "sLine":format!("ERROR: {sError}")})).await?;
    }
    genericDeliver(json!({"sType":"preflightFailed", "listErrors":saErrors})).await?;
    genericWriteLog().await?;
    genericDeliver(json!({"sType":"failed", "iExitCode":1, "sLogPath":sLogPath})).await?;
    Ok(1)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;

    fn fdictReadWorkflow(sWorkflow: &str) -> DecodedJournalObject {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let jsonWorkflow = crate::journalJsonValue::fjsonDecodeJournalJsonValue(sWorkflow.as_bytes(), recordPolicy).unwrap();
        let DecodedJournalValue::Object(dictWorkflow) = &jsonWorkflow else { panic!("expected a workflow") };
        dictWorkflow.clone()
    }

    async fn fsaCheckIdentity(sWorkflow: &str) -> Vec<String> {
        fsaFindPreflightErrors(&fdictReadWorkflow(sWorkflow), &json!({"__sExecutionProfileError":"bad profile"}), 1, None,
            async |_: &str| panic!("unexpected directory check"), async |_: &str, _: &str| panic!("unexpected program check"),
        ).await.unwrap()
    }

    #[tokio::test]
    async fn fnRefuseAnUnusableStepIdentityBeforeReadingAnything() {
        for sSteps in [r#"[{"sStepId":"a"}, {"sStepId":null}]"#, r#"[{"sStepId":"a"}, {}]"#, r#"[{"sStepId":"a"}, {"sStepId":""}]"#] {
            assert_eq!(fsaCheckIdentity(&format!(r#"{{"listSteps":{sSteps}}}"#)).await,
                ["Step02 has no sStepId; run results cannot be attributed by identity"]);
        }
        assert_eq!(fsaCheckIdentity(r#"{"listSteps":[{"sStepId":["x", 0]}]}"#).await,
            ["Step01 has a non-string sStepId (['x', 0]); step ids must be strings"]);
        assert_eq!(fsaCheckIdentity(r#"{"listSteps":[{"sStepId":"b"}, {"sStepId":"it's"}, {"sStepId":"it's"}]}"#).await,
            ["Step02 and Step03 share sStepId \"it's\"; step ids must be unique so results and cross-step references \
              cannot attach to the wrong step"]);
        assert_eq!(fsaCheckIdentity(r#"{"listSteps":[{"sStepId":"a"}]}"#).await, ["bad profile"]);
    }

    #[tokio::test]
    async fn fnReportEachDirectoryFaultOnceAndEveryMissingProgram() {
        let dictWorkflow = fdictReadWorkflow(r#"{"listSteps":[
            {"sStepId":"a", "sName":"Before", "sDirectory":"skip", "saCommands":["x"]},
            {"sStepId":"b", "sName":"Off", "bRunEnabled":false, "saCommands":["x"]},
            {"sStepId":"c", "sName":"Gone", "sDirectory":"gone", "saDataCommands":["python a.py"]},
            {"sStepId":"d", "sName":"Locked", "sDirectory":"/locked", "saPlotCommands":["python a.py"]},
            {"sStepId":"e", "sName":"Odd", "sDirectory":"odd", "dictTests":{"dictIntegrity":{"saCommands":["t"]}}},
            {"sStepId":"f", "sName":"Declaration", "sDirectory":"gone", "saTestCommands":[], "dictTests":{"x":{}, "y":[]}},
            {"sStepId":"g", "sName":7, "sDirectory":"work", "saCommands":["tool {sArgument}"],
             "saSetupCommands":["python -W ignore -u {sScript} x", "cd elsewhere", " "], "saDataCommands":["python -c code"]}
        ]}"#);
        let jsonVariables = json!({"sRepoRoot":"/repo", "sScript":"plot.py", "sArgument":"y"});
        let mut saDirectories = Vec::new();
        let mut listPrograms = Vec::new();
        let saErrors = fsaFindPreflightErrors(&dictWorkflow, &jsonVariables, 2, None, async |sDirectory: &str| {
            saDirectories.push(sDirectory.to_owned());
            Ok(match sDirectory {
                "/repo/gone" => (0, " missing\n".into()), "/locked" => (0, "readonly\n".into()),
                "/repo/odd" => (125, String::new()), _ => (0, "ok\n".into()),
            })
        }, async |sDirectory: &str, sProgram: &str| {
            listPrograms.push(format!("{sDirectory} {sProgram}"));
            Ok(i64::from(sProgram != "python"))
        }).await.unwrap();
        assert_eq!(saDirectories, ["/repo/gone", "/locked", "/repo/odd", "/repo/work"]);
        assert_eq!(listPrograms, ["/repo/work plot.py", "/repo/work python", "/repo/work tool"]);
        assert_eq!(saErrors, [
            "Step 3 (Gone): directory does not exist: /repo/gone", "Step 4 (Locked): directory not writable: /locked",
            "Step 5 (Odd): directory not writable: /repo/odd",
            "Step 7 (7): command not found: plot.py (in /repo/work)", "Step 7 (7): command not found: tool (in /repo/work)",
        ]);
    }

    #[tokio::test]
    async fn fnCheckOnlySelectedStepsAndPropagateAReaderError() {
        let dictWorkflow = fdictReadWorkflow(r#"{"listSteps":[
            {"sStepId":"a", "sName":"A", "sDirectory":"/a", "saCommands":["x"]},
            {"sStepId":"b", "sName":"B", "sDirectory":"/b", "bRunEnabled":false, "saCommands":["y"]}
        ]}"#);
        for bDirectoryFails in [true, false] {
            let mut listReads = Vec::new();
            let errorRead = fsaFindPreflightErrors(&dictWorkflow, &json!({}), 1, Some(&BTreeSet::from([1])),
                async |sDirectory: &str| {
                    listReads.push(sDirectory.to_owned());
                    if bDirectoryFails { Err(io::Error::other("directory")) } else { Ok((0, "ok".into())) }
                }, async |_: &str, _: &str| Err(io::Error::other("program"))).await.unwrap_err();
            assert_eq!(errorRead.to_string(), if bDirectoryFails { "directory" } else { "program" });
            assert_eq!(listReads, ["/b"]);
        }
    }

    #[tokio::test]
    async fn fnRefuseMalformedStepsInsteadOfSkippingThem() {
        for (sStep, sReason) in [
            (r#"{"dictTests":3}"#, "dictTests must be an object"), (r#"{"saCommands":["x"]}"#, "Missing step name"),
            (r#"{"sName":"A", "sDirectory":null, "saCommands":["x"]}"#, "sDirectory must be a string"),
            (r#"{"sName":"A", "saDataCommands":null, "saCommands":["x"]}"#, "Expected a command list"),
            (r#"{"sName":"A", "saDataCommands":"ab"}"#, "Expected a command list"),
            (r#"{"sName":"A", "saDataCommands":[3]}"#, "Expected a command string"),
            (r#"{"sName":"\ud800", "saCommands":["x"]}"#, "Expected Unicode text without unpaired surrogates"),
        ] {
            let sWorkflow = format!(r#"{{"listSteps":[{{"sStepId":"a", {}]}}"#, &sStep[1..]);
            let errorRead = fsaFindPreflightErrors(&fdictReadWorkflow(&sWorkflow), &json!({}), 1, None,
                async |_: &str| Ok((0, "ok".into())), async |_: &str, _: &str| Ok(0)).await.unwrap_err();
            assert_eq!(errorRead.to_string(), sReason, "{sStep}");
        }
        for (sWorkflow, sReason) in [(r#"{"listSteps":[3]}"#, "Expected a workflow step"), ("{}", "Missing workflow steps")] {
            let errorRead = fsaFindPreflightErrors(&fdictReadWorkflow(sWorkflow), &json!({}), 1, None,
                async |_: &str| panic!("unexpected read"), async |_: &str, _: &str| panic!("unexpected read")).await.unwrap_err();
            assert_eq!(errorRead.to_string(), sReason);
        }
        // Nothing here executes, so only the variables can refuse the run.
        for (jsonVariables, sReason) in [
            (json!([]), "Expected run variables"), (json!("x"), "Expected run variables"), (Value::Null, "Expected run variables"),
            (json!({"__sExecutionProfileError":3}), "Expected a text profile error"),
        ] {
            let errorRead = fsaFindPreflightErrors(&fdictReadWorkflow(r#"{"listSteps":[]}"#), &jsonVariables, 1, None,
                async |_: &str| panic!("unexpected read"), async |_: &str, _: &str| panic!("unexpected read")).await.unwrap_err();
            assert_eq!(errorRead.to_string(), sReason);
        }
        for jsonVariables in [json!({"__sExecutionProfileError":null}), json!({"__sExecutionProfileError":""})] {
            assert!(fsaFindPreflightErrors(&fdictReadWorkflow(r#"{"listSteps":[]}"#), &jsonVariables, 1, None,
                async |_: &str| panic!("unexpected read"), async |_: &str, _: &str| panic!("unexpected read")).await.unwrap().is_empty());
        }
    }

    #[tokio::test]
    async fn fnWriteTheLogBeforeTheFinalEventAndStopAtAFailedDelivery() {
        let listExpected = [
            json!(["log", {"sType":"started", "sCommand":"runFrom:2"}]),
            json!(["log", {"sType":"output", "sLine":"ERROR: first"}]),
            json!(["log", {"sType":"output", "sLine":"ERROR: second"}]),
            json!(["event", {"sType":"preflightFailed", "listErrors":["first", "second"]}]),
            json!(["write"]),
            json!(["event", {"sType":"failed", "iExitCode":1, "sLogPath":"/logs/run.log"}]),
        ];
        for iFailure in 0..=listExpected.len() {
            let listCalls = std::cell::RefCell::new(Vec::new());
            let fnRecordCall = |jsonCall: Value| {
                listCalls.borrow_mut().push(jsonCall);
                if listCalls.borrow().len() == iFailure + 1 { Err(io::Error::other("stopped")) } else { Ok(()) }
            };
            let resultReport = fiReportPreflightFailure("runFrom:2", "/logs/run.log", &["first".into(), "second".into()],
                async |jsonEvent| fnRecordCall(json!(["log", jsonEvent])),
                async |jsonEvent| fnRecordCall(json!(["event", jsonEvent])), async || fnRecordCall(json!(["write"]))).await;
            assert_eq!(*listCalls.borrow(), listExpected[..listExpected.len().min(iFailure + 1)]);
            if iFailure == listExpected.len() { assert_eq!(resultReport.unwrap(), 1); }
            else { assert_eq!(resultReport.unwrap_err().to_string(), "stopped"); }
        }
    }

    #[test]
    fn fnFindTheScriptBehindInterpreterFlags() {
        for (sCommand, optionalsExpected) in [
            ("python3 -X dev --check-hash-based-pycs always -B run.py -c", Some("run.py")), ("python -m module x.py", Some("python")),
            ("python", Some("python")), ("python -W", Some("python")), ("./local.py x", Some("./local.py")),
            ("Rscript a.R", Some("Rscript")), ("bash run.sh", None), ("mkdir a", None), ("", None),
            ("\u{1c}python\u{a0}a.py", Some("a.py")), ("python3.11 a.py", Some("python3.11")), ("cd.py", Some("cd.py")),
        ] {
            assert_eq!(foptionalsFindCommandProgram(sCommand), optionalsExpected, "{sCommand:?}");
        }
    }
}
