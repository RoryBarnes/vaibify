//! How each output of a project was made: under which settings and on what kind of processor.
//! A record is only about the bytes it names. A difference between two records is shown beside
//! a difference in the bytes; it is never called the cause. The caller reads, hashes and writes.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;
use crate::environmentRecord::{fjsonReadSaved, fsDescribeDamage};

const S_FILE: &str = ".vaibify/outputProvenance.json";
const S_DELETING: &str = "to start a new record";
const S_UNKNOWN: &str = "production context unknown";
const S_RERUN_HERE: &str = "For each of these files, the recorded hardware or settings differ from those recorded for the copy the manifest pins. If you want this computer's results to be the published ones, you can rerun every step here and regenerate the manifest. Nothing requires it, and doing it replaces the published hashes, so the comparison with the published copies is lost.";
const S_REGENERATE: &str = "Regenerate the envelope only for a change you intended to publish: it replaces the published hashes with this computer's, and the comparison with the published copies is lost. Rerunning on this computer may reproduce the same bytes and settles nothing.";
const S_SCOPE: &str = "This check compares each file's bytes with the hash the manifest pins and runs none of the published tests. Verify Level 3 reruns the project and judges each difference against the published comparisons.";
const S_CAUTION: &str = "A difference in hardware or settings can change a file's last digits; it doesn't prove that's why these differ.";
const S_SPEED_ANSWER: &str = "This project answered \"Prioritize speed\": Vaibify leaves your math libraries at full speed. Files made on another computer can differ in their last digits; Level 3 judges them by your published comparisons.";

/// What two records are compared by: the words for the user, and where it stands in a record.
const LIST_FACTS: [(&str, &str); 8] = [
    ("processor vendor", "/dictSettings/dictCapabilities/sVendor"), ("x86-64 level", "/dictSettings/dictCapabilities/sLevel"), ("visible cores", "/dictSettings/dictCapabilities/iVisibleCores"),
    ("execution profile", "/sProfileId"), ("applied settings", "/dictApplied"), ("NumPy version", "/dictProbe/sNumpyVersion"),
    ("OpenBLAS kernel", "/dictProbe/dictOpenblas/sCoreName"), ("OpenBLAS threads", "/dictProbe/dictOpenblas/iThreads"),
];

fn fjsonReadFact<'a>(jsonContext: &'a Value, sPlace: &str) -> &'a Value { jsonContext.pointer(sPlace).unwrap_or(&Value::Null) }

/// Whether anything was measured. A processor that could not be read is saved with 0 cores, and
/// a library that does not name its kernel as "not readable".
fn fbIsMeasured(jsonFact: &Value) -> bool { !jsonFact.is_null() && jsonFact != "" && jsonFact != "not readable" && *jsonFact != 0 }

/// Write one value as Python prints it.
fn fsShowValue(jsonValue: &Value) -> String {
    match jsonValue {
        Value::Null => "None".into(),
        Value::Bool(bValue) => if *bValue { "True".into() } else { "False".into() },
        Value::String(sText) => sText.clone(),
        _ => jsonValue.to_string(),
    }
}

fn fsDescribeFact(jsonFact: &Value) -> String {
    let Some(dictFact) = jsonFact.as_object() else { return fsShowValue(jsonFact) };
    if dictFact.is_empty() { return "none".into(); }
    dictFact.iter().map(|(sName, jsonValue)| format!("{sName}={}", fsShowValue(jsonValue))).collect::<Vec<_>>().join(", ")
}

/// Describe one side of a comparison. A fact that was not measured says why.
fn fsDescribeSide(jsonContext: &Value, sPlace: &str) -> String {
    let jsonFact = fjsonReadFact(jsonContext, sPlace);
    if fbIsMeasured(jsonFact) { return fsDescribeFact(jsonFact); }
    if sPlace.starts_with("/dictProbe") && jsonContext["dictProbe"]["sProbeState"] == "probe not run in host mode" { return "not measured in host mode".into(); }
    if sPlace.starts_with("/dictSettings/dictCapabilities") && jsonContext["dictSettings"]["dictCapabilities"]["bReadable"] == false { return "this machine does not report it".into(); }
    "not measured".into()
}

/// List what differs between two records, and what only one of them measured. The second is no
/// difference, because nothing was measured to differ.
fn ftSplitDifferences(jsonThere: &Value, jsonHere: &Value) -> (Vec<Value>, Vec<Value>) {
    let flistDescribe = |bBothMeasured: bool| LIST_FACTS.iter().filter(|(_, sPlace)| {
        let (jsonFactThere, jsonFactHere) = (fjsonReadFact(jsonThere, sPlace), fjsonReadFact(jsonHere, sPlace));
        let (bThere, bHere) = (fbIsMeasured(jsonFactThere), fbIsMeasured(jsonFactHere));
        if bBothMeasured { bThere && bHere && jsonFactThere != jsonFactHere } else { bThere != bHere }
    }).map(|(sFact, sPlace)| json!({"sFact":sFact, "sThere":fsDescribeSide(jsonThere, sPlace), "sHere":fsDescribeSide(jsonHere, sPlace)})).collect();
    (flistDescribe(true), flistDescribe(false))
}

/// Name a context by the hash of everything in it but its time, from the same text as Python:
/// sorted, without spaces, and with every character outside ASCII written as an escape.
fn fsNameContext(jsonContext: &Value) -> String {
    let mut jsonKeyed = jsonContext.clone();
    if let Some(dictKeyed) = jsonKeyed.as_object_mut() { dictKeyed.remove("sRecordedUtc"); }
    let sEscaped: String = jsonKeyed.to_string().chars().map(|sCharacter| {
        if matches!(sCharacter, ' '..='~') { return sCharacter.to_string(); }
        sCharacter.encode_utf16(&mut [0; 2]).iter().map(|iUnit| format!("\\u{iUnit:04x}")).collect()
    }).collect();
    fsComputeJournalBytesSha256(sEscaped.as_bytes())[..16].to_string()
}

fn fbIsRecord(jsonRecord: &Value) -> bool { jsonRecord["dictRunContexts"].is_object() && jsonRecord["dictOutputs"].is_object() }

/// Find the record of the bytes with this hash: which section made them, and in which context.
fn foptionaltFindMaking<'a>(jsonRecord: &'a Value, sPath: &str, sHash: &str) -> Option<(&'a Value, &'a str, &'a Value)> {
    let jsonOutput = &jsonRecord["dictOutputs"][sPath];
    if sHash.is_empty() || jsonOutput["sSha256"] != sHash { return None; }
    let sContext = jsonOutput["sRunContextId"].as_str()?;
    Some((&jsonOutput["sSection"], sContext, jsonRecord["dictRunContexts"].get(sContext)?)).filter(|tFound| tFound.2.is_object())
}

/// Add the outputs of a section that ran without an error to the record, and drop contexts that
/// no output names any more. `resultRecord` is the text of the file on disk, as in
/// `fjsonReadSaved`. `dictHashes` holds the section's outputs; one without a hash is not there.
/// Nothing means that there is nothing to write.
pub(crate) fn foptionaljsonRecordOutputs(resultRecord: Result<Option<&str>, String>, dictHashes: &BTreeMap<String, String>, sSection: &str, jsonContext: &Value) -> Result<Option<Value>, String> {
    if dictHashes.values().all(String::is_empty) { return Ok(None); }
    let jsonOld = fjsonReadSaved(resultRecord, S_FILE, S_DELETING)?;
    if !jsonOld.is_null() && !fbIsRecord(&jsonOld) { return Err(fsDescribeDamage(S_FILE, S_DELETING)); }
    let mut jsonRecord = if jsonOld.is_null() { json!({"dictRunContexts":{}, "dictOutputs":{}}) } else { jsonOld.clone() };
    let sContext = &fsNameContext(jsonContext);
    for (sPath, sHash) in dictHashes.iter().filter(|(_, sHash)| !sHash.is_empty()) { jsonRecord["dictOutputs"][sPath] = json!({"sSha256":sHash, "sSection":sSection, "sRunContextId":sContext}); }
    // The time in a context is when it was first seen. A new time would change the file each run.
    if jsonRecord["dictRunContexts"].get(sContext).is_none() { jsonRecord["dictRunContexts"][sContext] = jsonContext.clone(); }
    let saNamed: Vec<String> = jsonRecord["dictOutputs"].as_object().into_iter().flatten().filter_map(|(_, jsonOutput)| jsonOutput["sRunContextId"].as_str().map(String::from)).collect();
    if let Some(dictContexts) = jsonRecord["dictRunContexts"].as_object_mut() { dictContexts.retain(|sName, _| saNamed.contains(sName)); }
    jsonRecord["iSchemaVersion"] = json!(1);
    Ok((jsonRecord != jsonOld).then_some(jsonRecord))
}

/// Copy what is recorded about the present bytes of each output, for the environment record.
/// The caller must not use it when the record could not be read: every output would be unknown.
pub(crate) fn fjsonCopyForEnvelope(jsonRecord: &Value, dictHashes: &BTreeMap<String, String>) -> Value {
    let mut jsonCopy = json!({"dictRunContexts":{}, "dictOutputs":{}});
    for (sPath, sHash) in dictHashes.iter().filter(|(_, sHash)| !sHash.is_empty()) {
        jsonCopy["dictOutputs"][sPath] = match foptionaltFindMaking(jsonRecord, sPath, sHash) {
            Some((jsonSection, sContext, jsonContext)) => { jsonCopy["dictRunContexts"][sContext] = jsonContext.clone(); json!({"sState":"recorded", "sSection":jsonSection.as_str().unwrap_or_default(), "sRunContextId":sContext}) }
            None => json!({"sState":S_UNKNOWN}),
        };
    }
    jsonCopy
}

/// Say of a step that its outputs were made in another context than this computer's last run,
/// or nothing. `listOutputs` holds the path and the present hash of each output, `jsonCurrent`
/// the context of that run, or null if there was none. Only what both measured counts.
pub(crate) fn foptionaljsonNoteStep(jsonRecord: &Value, listOutputs: &[(String, String)], jsonCurrent: &Value) -> Option<Value> {
    let (mut saDiffering, mut listDifferences) = (Vec::new(), Vec::<Value>::new());
    for (sPath, sHash) in listOutputs {
        let Some((_, _, jsonContext)) = foptionaltFindMaking(jsonRecord, sPath, sHash) else { continue };
        let (listFacts, _) = ftSplitDifferences(jsonContext, jsonCurrent);
        if !listFacts.is_empty() { saDiffering.push(sPath); }
        for jsonFact in listFacts {
            if !listDifferences.iter().any(|jsonDifference| jsonDifference["sFact"] == jsonFact["sFact"]) { listDifferences.push(jsonFact); }
        }
    }
    (!saDiffering.is_empty()).then(|| json!({"sMessage":"Produced under different execution settings or hardware", "listPaths":saDiffering, "listDifferences":listDifferences}))
}

/// Compare the contexts of the copy that the manifest pins and of the copy on disk, or give
/// nothing if one of them is not recorded.
fn foptionaltCompareCopies(jsonPinned: &Value, jsonRecord: &Value, jsonMismatch: &Value) -> Option<(Vec<Value>, Vec<Value>)> {
    let sPath = jsonMismatch["sPath"].as_str().unwrap_or_default();
    let jsonThere = jsonPinned["dictRunContexts"].get(jsonPinned["dictOutputs"][sPath]["sRunContextId"].as_str()?).filter(|jsonContext| jsonContext.is_object())?;
    let (_, _, jsonHere) = foptionaltFindMaking(jsonRecord, sPath, jsonMismatch["sActual"].as_str().unwrap_or_default())?;
    Some(ftSplitDifferences(jsonThere, jsonHere))
}

fn fsJoinFacts(listFacts: &[Value]) -> String {
    let fsShow = |jsonFact: &Value, sField: &str| jsonFact[sField].as_str().unwrap_or_default().to_string();
    listFacts.iter().map(|jsonFact| format!("{}: pinned copy {}, this copy {}", fsShow(jsonFact, "sFact"), fsShow(jsonFact, "sThere"), fsShow(jsonFact, "sHere"))).collect::<Vec<_>>().join("; ")
}

/// Compose the one sentence of the manifest check: how many files differ, and what the records
/// show. It claims no cause.
fn fsComposeHeadline(listExplained: &[Value], iDiffering: usize, iTotal: usize) -> String {
    let fiCount = |sField: &str| listExplained.iter().filter(|jsonFile| jsonFile[sField] != json!([])).count();
    let (iObserved, iUnmeasured) = (fiCount("listObserved"), fiCount("listUnmeasured"));
    if iDiffering == 0 { return String::new(); }
    if iDiffering == 1 {
        let sMade = if iObserved > 0 { " It was made with different recorded hardware or settings." } else { "" };
        let sMissing = if iUnmeasured > 0 { " Some of its hardware or settings weren't measured, so they can't be compared." } else { "" };
        return format!("1 of {iTotal} files differs from the manifest.{sMade}{sMissing}");
    }
    let sMade = match iObserved {
        0 => String::new(),
        _ if iObserved == iDiffering => format!(" All {iDiffering} were made with different recorded hardware or settings."),
        _ => format!(" {iObserved} of them {} made with different recorded hardware or settings.", if iObserved == 1 { "was" } else { "were" }),
    };
    let sMissing = if iUnmeasured > 0 { format!(" For {iUnmeasured} of them, some hardware or settings weren't measured, so they can't be compared.") } else { String::new() };
    format!("{iDiffering} of {iTotal} files differ from the manifest.{sMade}{sMissing}")
}

/// Say what the records show about the files that differ from the manifest. `jsonPinned` is what
/// the environment record holds about the pinned copies, `jsonRecord` the record on disk. The
/// first holds no hashes, so it can be about older copies if the manifest was written after it.
pub(crate) fn fjsonExplainMismatches(jsonPinned: &Value, jsonRecord: &Value, listMismatches: &[Value], iTotal: usize) -> Value {
    let listExplained: Vec<Value> = listMismatches.iter().filter_map(|jsonMismatch| {
        let (listObserved, listUnmeasured) = foptionaltCompareCopies(jsonPinned, jsonRecord, jsonMismatch)?;
        (!listObserved.is_empty() || !listUnmeasured.is_empty()).then(|| json!({"sPath":jsonMismatch["sPath"].as_str().unwrap_or_default(), "listObserved":listObserved, "listUnmeasured":listUnmeasured}))
    }).collect();
    let bOnly = !listMismatches.is_empty() && listExplained.len() == listMismatches.len() && listExplained.iter().all(|jsonFile| jsonFile["listObserved"] != json!([]));
    json!({"sHeadline":fsComposeHeadline(&listExplained, listMismatches.len(), iTotal), "listExplained":listExplained, "bOnlyContextDifferences":bOnly, "sOption":if bOnly { S_RERUN_HERE } else { "" }})
}

/// Report every file that differs from the manifest with what is recorded about it, what the
/// check cannot judge, and what a new manifest would cost.
pub(crate) fn fjsonReportMismatches(jsonPinned: &Value, jsonRecord: &Value, listMismatches: &[Value], jsonWorkflow: &Value) -> Value {
    if listMismatches.is_empty() { return json!({}); }
    let mut listObserved = Vec::new();
    let listFiles: Vec<Value> = listMismatches.iter().map(|jsonMismatch| {
        let optionaltFacts = foptionaltCompareCopies(jsonPinned, jsonRecord, jsonMismatch);
        listObserved.push(!jsonMismatch["sActual"].is_null() && optionaltFacts.as_ref().is_some_and(|tFacts| !tFacts.0.is_empty()));
        let sDescription = match optionaltFacts {
            _ if jsonMismatch["sActual"].is_null() => "missing on disk".into(),
            None => S_UNKNOWN.into(),
            Some((listDiffering, listUnmeasured)) if listDiffering.is_empty() && listUnmeasured.is_empty() => "recorded under the same settings and hardware as the pinned copy".into(),
            Some((listDiffering, listUnmeasured)) => {
                let listParts = [("recorded hardware or settings differ", listDiffering), ("not compared, because only one computer measured them", listUnmeasured)];
                listParts.iter().filter(|(_, listFacts)| !listFacts.is_empty()).map(|(sPart, listFacts)| format!("{sPart}: {}", fsJoinFacts(listFacts))).collect::<Vec<_>>().join(". ")
            }
        };
        json!({"sPath":jsonMismatch["sPath"].as_str().unwrap_or_default(), "sDescription":sDescription})
    }).collect();
    json!({"listFiles":listFiles, "sCaution":if listObserved.contains(&true) { S_CAUTION } else { "" }, "sScope":S_SCOPE,
        "sDeterminismNote":if jsonWorkflow["dictDeterminism"]["sRepeatabilityAnswer"] == "speed" { S_SPEED_ANSWER } else { "" },
        "sRegenerateChoice":if listObserved.contains(&false) { S_REGENERATE } else { S_RERUN_HERE }})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeContext(sVendor: &str, jsonThreads: Value) -> Value {
        json!({"dictSettings":{"dictCapabilities":{"sVendor":sVendor, "sLevel":"v3", "iVisibleCores":4}}, "dictProbe":{"dictOpenblas":{"iThreads":jsonThreads}}, "sProfileId":"p", "dictApplied":{"A":true, "B":"1"}, "sRecordedUtc":"then"})
    }

    fn fdictHash(listPairs: &[(&str, &str)]) -> BTreeMap<String, String> { listPairs.iter().map(|tPair| (tPair.0.to_string(), tPair.1.to_string())).collect() }

    #[test]
    fn fnRecordOnlyWhatTheSectionLeft() {
        let (jsonOne, jsonTwo) = (fjsonMakeContext("a", json!(1)), fjsonMakeContext("b", json!(1)));
        let (sOne, sTwo) = (fsNameContext(&jsonOne), fsNameContext(&jsonTwo));
        assert!(sOne.len() == 16 && sOne != sTwo);
        // The hash of this text, as Python writes it: {"a":"\u00e9\u007f\ud83d\ude00"}
        assert_eq!(fsNameContext(&json!({"a":"é\u{7f}😀", "sRecordedUtc":"now"})), "e22475764e03c620");
        let foptionaljsonAdd = |jsonOld: &Value, listPairs: &[(&str, &str)], jsonContext: &Value| { let sOld = jsonOld.to_string(); foptionaljsonRecordOutputs(Ok((!jsonOld.is_null()).then_some(sOld.as_str())), &fdictHash(listPairs), "data", jsonContext).unwrap() };
        assert_eq!(foptionaljsonAdd(&Value::Null, &[("gone", "")], &jsonOne), None);
        let jsonFirst = foptionaljsonAdd(&Value::Null, &[("x", "hx"), ("y", "hy"), ("gone", "")], &jsonOne).unwrap();
        assert_eq!(jsonFirst, json!({"iSchemaVersion":1, "dictRunContexts":{sOne.as_str():jsonOne}, "dictOutputs":{"x":{"sSha256":"hx", "sSection":"data", "sRunContextId":sOne}, "y":{"sSha256":"hy", "sSection":"data", "sRunContextId":sOne}}}));
        let mut jsonLater = jsonOne.clone();
        jsonLater["sRecordedUtc"] = json!("now");
        assert_eq!(foptionaljsonAdd(&jsonFirst, &[("x", "hx")], &jsonLater), None);
        let jsonBoth = foptionaljsonAdd(&jsonFirst, &[("x", "h2")], &jsonTwo).unwrap();
        assert_eq!((&jsonBoth["dictRunContexts"], &jsonBoth["dictOutputs"]["y"]["sRunContextId"]), (&json!({sOne.as_str():jsonOne, sTwo.as_str():jsonTwo}), &json!(sOne)));
        assert_eq!(foptionaljsonAdd(&jsonBoth, &[("y", "h3")], &jsonTwo).unwrap()["dictRunContexts"], json!({sTwo.as_str():jsonTwo}));
        for sDamaged in ["<<<<<<< HEAD", "[]", r#"{"dictRunContexts":{}}"#, r#"{"dictRunContexts":[], "dictOutputs":{}}"#] { assert!(foptionaljsonRecordOutputs(Ok(Some(sDamaged)), &fdictHash(&[("x", "h")]), "data", &jsonOne).unwrap_err().contains("or delete it to start a new record")); }
        assert!(foptionaljsonRecordOutputs(Err("busy".into()), &fdictHash(&[("x", "h")]), "data", &jsonOne).unwrap_err().contains("(busy), so it was not changed"));
    }

    #[test]
    fn fnBelieveARecordOnlyForItsOwnBytes() {
        let jsonRecord = json!({"dictRunContexts":{"1":fjsonMakeContext("a", json!(1)), "3":7}, "dictOutputs":{"x":{"sSha256":"hx", "sSection":"plot", "sRunContextId":"1"}, "y":{"sSha256":"hy", "sRunContextId":"9"}, "z":{"sSha256":"hz", "sRunContextId":"3"}}});
        let jsonCopy = fjsonCopyForEnvelope(&jsonRecord, &fdictHash(&[("x", "hx"), ("y", "hy"), ("z", "hz"), ("new", "h"), ("gone", "")]));
        let jsonUnknown = json!({"sState":S_UNKNOWN});
        assert_eq!(jsonCopy, json!({"dictRunContexts":{"1":fjsonMakeContext("a", json!(1))}, "dictOutputs":{"x":{"sState":"recorded", "sSection":"plot", "sRunContextId":"1"}, "y":jsonUnknown, "z":jsonUnknown, "new":jsonUnknown}}));
        assert_eq!(fjsonCopyForEnvelope(&jsonRecord, &fdictHash(&[("x", "other")])), json!({"dictRunContexts":{}, "dictOutputs":{"x":jsonUnknown}}));
    }

    #[test]
    fn fnNoteAnotherContextWithoutAGrade() {
        let jsonRecord = json!({"dictRunContexts":{"1":fjsonMakeContext("a", json!(1)), "2":fjsonMakeContext("c", Value::Null)}, "dictOutputs":{"x":{"sSha256":"hx", "sRunContextId":"1"}, "y":{"sSha256":"hy", "sRunContextId":"2"}}});
        let listOutputs = [("x".to_string(), "hx".to_string()), ("y".into(), "hy".into()), ("gone".into(), String::new())];
        assert_eq!(foptionaljsonNoteStep(&jsonRecord, &listOutputs[..1], &fjsonMakeContext("a", json!(1))), None);
        let jsonNote = foptionaljsonNoteStep(&jsonRecord, &listOutputs, &fjsonMakeContext("b", json!(1))).unwrap();
        assert_eq!((&jsonNote["listPaths"], &jsonNote["listDifferences"]), (&json!(["x", "y"]), &json!([{"sFact":"processor vendor", "sThere":"a", "sHere":"b"}])));
        assert_eq!(foptionaljsonNoteStep(&jsonRecord, &listOutputs[1..], &fjsonMakeContext("c", json!(1))), None);
        assert_eq!(foptionaljsonNoteStep(&jsonRecord, &listOutputs, &Value::Null), None);
    }

    #[test]
    fn fnSayWhatTheRecordsShowAndClaimNoCause() {
        let fjsonHold = |jsonContext: Value| json!({"dictRunContexts":{"1":jsonContext}, "dictOutputs":{"x":{"sSha256":"now", "sRunContextId":"1"}, "y":{"sSha256":"now", "sRunContextId":"1"}}});
        let fjsonDiffer = |sPath: &str| json!({"sPath":sPath, "sExpected":"old", "sActual":"now"});
        let jsonPinned = fjsonHold(fjsonMakeContext("a", json!(1)));
        let fsHeadline = |jsonHere: Value, listMismatches: &[Value]| fjsonExplainMismatches(&jsonPinned, &fjsonHold(jsonHere), listMismatches, 9)["sHeadline"].as_str().unwrap().to_string();
        assert_eq!(fsHeadline(fjsonMakeContext("b", json!(1)), &[]), "");
        assert_eq!(fsHeadline(fjsonMakeContext("b", Value::Null), &[fjsonDiffer("x")]), "1 of 9 files differs from the manifest. It was made with different recorded hardware or settings. Some of its hardware or settings weren't measured, so they can't be compared.");
        assert_eq!(fsHeadline(fjsonMakeContext("b", json!(1)), &[fjsonDiffer("x"), fjsonDiffer("y")]), "2 of 9 files differ from the manifest. All 2 were made with different recorded hardware or settings.");
        assert_eq!(fsHeadline(fjsonMakeContext("b", Value::Null), &[fjsonDiffer("x"), fjsonDiffer("z")]), "2 of 9 files differ from the manifest. 1 of them was made with different recorded hardware or settings. For 1 of them, some hardware or settings weren't measured, so they can't be compared.");
        let fjsonExplain = |jsonHere: Value, listMismatches: &[Value]| fjsonExplainMismatches(&jsonPinned, &fjsonHold(jsonHere), listMismatches, 9);
        for (jsonHere, listMismatches, bOnly) in [(fjsonMakeContext("b", json!(1)), vec![fjsonDiffer("x")], true), (fjsonMakeContext("b", json!(1)), vec![fjsonDiffer("x"), fjsonDiffer("z")], false), (fjsonMakeContext("a", Value::Null), vec![fjsonDiffer("x")], false), (fjsonMakeContext("a", json!(1)), vec![], false)] {
            let jsonFound = fjsonExplain(jsonHere, &listMismatches);
            assert_eq!((&jsonFound["bOnlyContextDifferences"], jsonFound["sOption"] == S_RERUN_HERE), (&json!(bOnly), bOnly));
        }
    }

    #[test]
    fn fnReportEveryFileThatDiffers() {
        let jsonPinned = json!({"dictRunContexts":{"1":fjsonMakeContext("a", json!(1))}, "dictOutputs":{"x":{"sRunContextId":"1"}}});
        let mut jsonHere = fjsonMakeContext("a", Value::Null);
        let fsReport = |jsonHere: &Value, sPath: &str, jsonActual: Value| {
            let jsonRecord = json!({"dictRunContexts":{"2":jsonHere}, "dictOutputs":{"x":{"sSha256":"now", "sRunContextId":"2"}}});
            let jsonFound = fjsonReportMismatches(&jsonPinned, &jsonRecord, &[json!({"sPath":sPath, "sActual":jsonActual})], &json!({}));
            assert_eq!((jsonFound["sCaution"] == S_CAUTION, jsonFound["sRegenerateChoice"] == S_RERUN_HERE, &jsonFound["sDeterminismNote"]), (jsonHere["sProfileId"] == "q", jsonHere["sProfileId"] == "q", &json!("")));
            jsonFound["listFiles"][0]["sDescription"].as_str().unwrap().to_string()
        };
        assert_eq!(fsReport(&jsonHere, "x", Value::Null), "missing on disk");
        assert_eq!(fsReport(&jsonHere, "z", json!("now")), S_UNKNOWN);
        assert!(!fbIsMeasured(&json!("not readable")) && fbIsMeasured(&json!("Haswell")));
        assert_eq!(fsReport(&fjsonMakeContext("a", json!(1)), "x", json!("now")), "recorded under the same settings and hardware as the pinned copy");
        for (jsonProbe, sWhy) in [(json!({}), "not measured"), (json!({"sProbeState":"probe not run in host mode"}), "not measured in host mode")] {
            jsonHere["dictProbe"] = jsonProbe;
            assert_eq!(fsReport(&jsonHere, "x", json!("now")), format!("not compared, because only one computer measured them: OpenBLAS threads: pinned copy 1, this copy {sWhy}"));
        }
        jsonHere = fjsonMakeContext("a", json!(1));
        jsonHere["dictSettings"]["dictCapabilities"] = json!({"sVendor":"", "sLevel":"v3", "iVisibleCores":0, "bReadable":false});
        jsonHere["sProfileId"] = json!("q");
        jsonHere["dictApplied"] = json!({});
        assert_eq!(fsReport(&jsonHere, "x", json!("now")), "recorded hardware or settings differ: execution profile: pinned copy p, this copy q; applied settings: pinned copy A=True, B=1, this copy none. not compared, because only one computer measured them: processor vendor: pinned copy a, this copy this machine does not report it; visible cores: pinned copy 4, this copy this machine does not report it");
        assert_eq!(fjsonReportMismatches(&jsonPinned, &Value::Null, &[], &json!({})), json!({}));
        assert_eq!(fjsonReportMismatches(&jsonPinned, &Value::Null, &[json!({})], &json!({"dictDeterminism":{"sRepeatabilityAnswer":"speed"}}))["sDeterminismNote"], S_SPEED_ANSWER);
    }
}
