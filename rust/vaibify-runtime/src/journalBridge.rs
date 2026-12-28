//! Bounded shallow wire for pure journal semantics; no journal path or effects.
use std::io::{Read, Write};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use vaibify_domain::operationJournal::{
    DecodedJournalObject, DecodedJournalValue, HolderField, HolderUpdate,
    JournalDecision, JournalDecisionRefusal, JournalInteger, PythonString,
    PureJournalTransition, RecordState, frecordDecideJournalMutation,
    fjournalValidateDecodedJournal,
};

/// Exact raw-byte association shared by journal capture and the existing wire.
pub fn fsComputeJournalBytesSha256(baContent: &[u8]) -> String {
    format!("{:x}", Sha256::digest(baContent))
}

const I_MAXIMUM_BYTES: usize = 16777216;
const I_MAXIMUM_TOKENS: usize = 524288;
const I_MAXIMUM_CODEPOINTS: usize = 1048576;
const I_MAXIMUM_LIMBS: usize = 1048576;
const I_MAXIMUM_INTEGER_LIMBS: usize = 65536;
const I_MAXIMUM_CONTAINERS: usize = 262144;
const BA_PROFILE: &[u8] = b"{\"iProtocolVersion\":1,\"sExecutableKind\":\"vaibify-journal\",\"sProfile\":\"lossless-journal-v1\"}\n";

#[derive(Debug)]
pub struct JournalBridgeError;

#[derive(Default)]
struct WireBudget {
    iTokens: usize,
    iCodepoints: usize,
    iLimbs: usize,
    iContainers: usize,
}

fn fnCharge(iCounter: &mut usize, iCount: usize, iMaximum: usize) -> Result<(), JournalBridgeError> {
    *iCounter = iCounter.checked_add(iCount).ok_or(JournalBridgeError)?;
    if *iCounter > iMaximum { return Err(JournalBridgeError); }
    Ok(())
}

fn fiUnsigned(jsonValue: &Value, iMaximum: usize) -> Result<usize, JournalBridgeError> {
    let iValue = jsonValue.as_u64().ok_or(JournalBridgeError)?;
    let iValue = usize::try_from(iValue).map_err(|_| JournalBridgeError)?;
    if iValue > iMaximum { return Err(JournalBridgeError); }
    Ok(iValue)
}

fn fsDecodeString(jsonValue: &Value, recordBudget: &mut WireBudget) -> Result<PythonString, JournalBridgeError> {
    let listValues = jsonValue.as_array().ok_or(JournalBridgeError)?;
    fnCharge(&mut recordBudget.iCodepoints, listValues.len(), I_MAXIMUM_CODEPOINTS)?;
    let mut listCodepoints = Vec::with_capacity(listValues.len());
    for jsonCodepoint in listValues {
        listCodepoints.push(fiUnsigned(jsonCodepoint, 1114111)? as u32);
    }
    PythonString::fsCreateFromCodepoints(listCodepoints).map_err(|_| JournalBridgeError)
}

fn fiDecodeInteger(listToken: &[Value], recordBudget: &mut WireBudget) -> Result<JournalInteger, JournalBridgeError> {
    if listToken.len() != 3 { return Err(JournalBridgeError); }
    let bNegative = listToken[1].as_bool().ok_or(JournalBridgeError)?;
    let listLimbs = listToken[2].as_array().ok_or(JournalBridgeError)?;
    if listLimbs.is_empty() || listLimbs.len() > I_MAXIMUM_INTEGER_LIMBS { return Err(JournalBridgeError); }
    fnCharge(&mut recordBudget.iLimbs, listLimbs.len(), I_MAXIMUM_LIMBS)?;
    let mut listChecked = Vec::with_capacity(listLimbs.len());
    for jsonLimb in listLimbs { listChecked.push(fiUnsigned(jsonLimb, 999999999)?); }
    if (listChecked.len() > 1 && listChecked.last() == Some(&0))
        || (bNegative && listChecked == [0]) { return Err(JournalBridgeError); }
    let mut sDecimal = if bNegative { String::from("-") } else { String::new() };
    for (iIndex, iLimb) in listChecked.iter().rev().enumerate() {
        if iIndex == 0 { sDecimal.push_str(&iLimb.to_string()); }
        else { sDecimal.push_str(&format!("{iLimb:09}")); }
    }
    JournalInteger::fiCreateFromDecimal(&sDecimal).map_err(|_| JournalBridgeError)
}

fn fjsonDecodeScalar(listToken: &[Value], recordBudget: &mut WireBudget) -> Result<DecodedJournalValue, JournalBridgeError> {
    let sTag = listToken.first().and_then(Value::as_str).ok_or(JournalBridgeError)?;
    match (sTag, listToken.len()) {
        ("n", 1) => Ok(DecodedJournalValue::Null),
        ("b", 2) => Ok(DecodedJournalValue::Boolean(listToken[1].as_bool().ok_or(JournalBridgeError)?)),
        ("s", 2) => Ok(DecodedJournalValue::String(fsDecodeString(&listToken[1], recordBudget)?)),
        ("i", 3) => Ok(DecodedJournalValue::Integer(fiDecodeInteger(listToken, recordBudget)?)),
        ("f", 2) => {
            let sBits = listToken[1].as_str().ok_or(JournalBridgeError)?;
            if sBits.len() != 16 || !sBits.bytes().all(|iByte| iByte.is_ascii_digit() || (b'a'..=b'f').contains(&iByte)) { return Err(JournalBridgeError); }
            let iBits = u64::from_str_radix(sBits, 16).map_err(|_| JournalBridgeError)?;
            Ok(DecodedJournalValue::Float(f64::from_bits(iBits)))
        }
        _ => Err(JournalBridgeError),
    }
}

fn fjsonDecodeValue(jsonTokens: &Value, recordBudget: &mut WireBudget) -> Result<DecodedJournalValue, JournalBridgeError> {
    let listTokens = jsonTokens.as_array().ok_or(JournalBridgeError)?;
    if listTokens.is_empty() { return Err(JournalBridgeError); }
    fnCharge(&mut recordBudget.iTokens, listTokens.len(), I_MAXIMUM_TOKENS)?;
    let mut listValues = Vec::new();
    for jsonToken in listTokens.iter().rev() {
        let listToken = jsonToken.as_array().ok_or(JournalBridgeError)?;
        let sTag = listToken.first().and_then(Value::as_str).ok_or(JournalBridgeError)?;
        if sTag != "a" && sTag != "o" {
            listValues.push(fjsonDecodeScalar(listToken, recordBudget)?);
            continue;
        }
        if listToken.len() != 2 { return Err(JournalBridgeError); }
        fnCharge(&mut recordBudget.iContainers, 1, I_MAXIMUM_CONTAINERS)?;
        let iCount = fiUnsigned(&listToken[1], I_MAXIMUM_TOKENS)?;
        let iChildren = iCount.checked_mul(if sTag == "o" { 2 } else { 1 }).ok_or(JournalBridgeError)?;
        if iChildren > listValues.len() { return Err(JournalBridgeError); }
        if sTag == "a" {
            let mut listChildren = Vec::with_capacity(iCount);
            for _ in 0..iCount { listChildren.push(listValues.pop().ok_or(JournalBridgeError)?); }
            listValues.push(DecodedJournalValue::Array(listChildren));
        } else {
            let mut dictObject = DecodedJournalObject::fdictCreateEmpty();
            for _ in 0..iCount {
                let jsonKey = listValues.pop().ok_or(JournalBridgeError)?;
                let jsonChild = listValues.pop().ok_or(JournalBridgeError)?;
                let sKey = match &jsonKey { DecodedJournalValue::String(sKey) => sKey, _ => return Err(JournalBridgeError) };
                if dictObject.foptionaljsonFindPythonString(sKey).is_some() { return Err(JournalBridgeError); }
                dictObject.fnInsertDecoded(sKey.clone(), jsonChild);
            }
            listValues.push(DecodedJournalValue::Object(dictObject));
        }
    }
    if listValues.len() != 1 { return Err(JournalBridgeError); }
    listValues.pop().ok_or(JournalBridgeError)
}

fn fjsonEncodeInteger(iValue: &JournalInteger, recordBudget: &mut WireBudget) -> Result<Value, JournalBridgeError> {
    let sDecimal = iValue.fsBorrowCanonicalDecimal();
    let bNegative = sDecimal.starts_with('-');
    let sMagnitude = sDecimal.strip_prefix('-').unwrap_or(sDecimal);
    let iCount = sMagnitude.len().div_ceil(9);
    if iCount > I_MAXIMUM_INTEGER_LIMBS { return Err(JournalBridgeError); }
    fnCharge(&mut recordBudget.iLimbs, iCount, I_MAXIMUM_LIMBS)?;
    let mut listLimbs = Vec::with_capacity(iCount);
    let mut iEnd = sMagnitude.len();
    while iEnd > 0 {
        let iStart = iEnd.saturating_sub(9);
        listLimbs.push(Value::from(sMagnitude[iStart..iEnd].parse::<u32>().map_err(|_| JournalBridgeError)?));
        iEnd = iStart;
    }
    Ok(Value::Array(vec![Value::from("i"), Value::from(bNegative), Value::Array(listLimbs)]))
}

fn fjsonEncodeString(sValue: &PythonString, recordBudget: &mut WireBudget) -> Result<Value, JournalBridgeError> {
    fnCharge(&mut recordBudget.iCodepoints, sValue.fiReadLength(), I_MAXIMUM_CODEPOINTS)?;
    Ok(Value::Array(vec![Value::from("s"), Value::Array(sValue.flistBorrowCodepoints().iter().map(|iCodepoint| Value::from(*iCodepoint)).collect())]))
}

enum PendingValue<'a> { Value(&'a DecodedJournalValue), Key(&'a PythonString) }

fn fjsonEncodeValue(jsonValue: &DecodedJournalValue, recordBudget: &mut WireBudget) -> Result<Value, JournalBridgeError> {
    let mut listPending = vec![PendingValue::Value(jsonValue)];
    let mut listTokens = Vec::new();
    while let Some(recordPending) = listPending.pop() {
        fnCharge(&mut recordBudget.iTokens, 1, I_MAXIMUM_TOKENS)?;
        let jsonCurrent = match recordPending {
            PendingValue::Key(sKey) => { listTokens.push(fjsonEncodeString(sKey, recordBudget)?); continue; }
            PendingValue::Value(jsonCurrent) => jsonCurrent,
        };
        let listToken = match jsonCurrent {
            DecodedJournalValue::Null => Value::Array(vec![Value::from("n")]),
            DecodedJournalValue::Boolean(bValue) => Value::Array(vec![Value::from("b"), Value::from(*bValue)]),
            DecodedJournalValue::Integer(iValue) => fjsonEncodeInteger(iValue, recordBudget)?,
            DecodedJournalValue::Float(dValue) => Value::Array(vec![Value::from("f"), Value::from(format!("{:016x}", dValue.to_bits()))]),
            DecodedJournalValue::String(sValue) => fjsonEncodeString(sValue, recordBudget)?,
            DecodedJournalValue::Array(listChildren) => {
                fnCharge(&mut recordBudget.iContainers, 1, I_MAXIMUM_CONTAINERS)?;
                if listChildren.len() > I_MAXIMUM_TOKENS { return Err(JournalBridgeError); }
                for jsonChild in listChildren.iter().rev() { listPending.push(PendingValue::Value(jsonChild)); }
                Value::Array(vec![Value::from("a"), Value::from(listChildren.len())])
            }
            DecodedJournalValue::Object(dictObject) => {
                fnCharge(&mut recordBudget.iContainers, 1, I_MAXIMUM_CONTAINERS)?;
                if dictObject.flistBorrowEntries().len() > I_MAXIMUM_TOKENS { return Err(JournalBridgeError); }
                for (sKey, jsonChild) in dictObject.flistBorrowEntries().iter().rev() {
                    listPending.push(PendingValue::Value(jsonChild));
                    listPending.push(PendingValue::Key(sKey));
                }
                Value::Array(vec![Value::from("o"), Value::from(dictObject.flistBorrowEntries().len())])
            }
        };
        listTokens.push(listToken);
    }
    Ok(Value::Array(listTokens))
}

fn fnCheckWireDepth(baFrame: &[u8]) -> Result<(), JournalBridgeError> {
    let mut iDepth = 0usize;
    let mut bString = false;
    let mut bEscaped = false;
    let mut iDigits = 0usize;
    for &iByte in baFrame {
        if !iByte.is_ascii() { return Err(JournalBridgeError); }
        if bString {
            if bEscaped { bEscaped = false; }
            else if iByte == b'\\' { bEscaped = true; }
            else if iByte == b'"' { bString = false; }
            continue;
        }
        if iByte == b'"' { bString = true; iDigits = 0; continue; }
        if iByte.is_ascii_digit() {
            iDigits += 1;
            if iDigits > 9 { return Err(JournalBridgeError); }
        } else {
            if matches!(iByte, b'+' | b'-' | b'.') || (iDigits > 0 && matches!(iByte, b'e' | b'E')) { return Err(JournalBridgeError); }
            iDigits = 0;
        }
        if iByte == b'[' || iByte == b'{' {
            iDepth += 1;
            if iDepth > 8 { return Err(JournalBridgeError); }
        } else if iByte == b']' || iByte == b'}' {
            iDepth = iDepth.checked_sub(1).ok_or(JournalBridgeError)?;
        }
    }
    if bString || iDepth != 0 { return Err(JournalBridgeError); }
    Ok(())
}

#[derive(Default)]
struct CanonicalFrame { baContent: Vec<u8>, iMaximumBytes: usize }

impl Write for CanonicalFrame {
    fn write(&mut self, baBytes: &[u8]) -> std::io::Result<usize> {
        if baBytes.len() > self.iMaximumBytes.saturating_sub(self.baContent.len()) {
            return Err(std::io::Error::new(std::io::ErrorKind::InvalidData, "wire frame exceeds limit"));
        }
        self.baContent.extend_from_slice(baBytes);
        Ok(baBytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> { Ok(()) }
}

fn fbaCanonicalFrame(jsonFrame: &Value, iMaximumBytes: usize) -> Result<Vec<u8>, JournalBridgeError> {
    let mut recordFrame = CanonicalFrame { baContent: Vec::new(), iMaximumBytes };
    serde_json::to_writer(&mut recordFrame, jsonFrame).map_err(|_| JournalBridgeError)?;
    recordFrame.write_all(b"\n").map_err(|_| JournalBridgeError)?;
    Ok(recordFrame.baContent)
}

fn ftParseRequest(baFrame: &[u8]) -> Result<(String, String, Vec<DecodedJournalValue>), JournalBridgeError> {
    fnCheckWireDepth(baFrame)?;
    let jsonFrame: Value = serde_json::from_slice(baFrame).map_err(|_| JournalBridgeError)?;
    if fbaCanonicalFrame(&jsonFrame, I_MAXIMUM_BYTES)? != baFrame { return Err(JournalBridgeError); }
    let dictFrame = jsonFrame.as_object().ok_or(JournalBridgeError)?;
    if dictFrame.len() != 4 || dictFrame.get("iProtocolVersion").and_then(Value::as_u64) != Some(1) { return Err(JournalBridgeError); }
    let sOperation = dictFrame.get("sOperation").and_then(Value::as_str).ok_or(JournalBridgeError)?;
    let sDigest = dictFrame.get("sRequestSha256").and_then(Value::as_str).ok_or(JournalBridgeError)?;
    if sDigest.len() != 64 || !sDigest.bytes().all(|iByte| iByte.is_ascii_digit() || (b'a'..=b'f').contains(&iByte)) { return Err(JournalBridgeError); }
    let iArity = match sOperation { "classify" => 1, "amend" | "poison" => 3, "cancel" | "settle" => 2, _ => return Err(JournalBridgeError) };
    let listTokens = dictFrame.get("listValues").and_then(Value::as_array).ok_or(JournalBridgeError)?;
    if listTokens.len() != iArity { return Err(JournalBridgeError); }
    let mut dictBody = dictFrame.clone();
    let _ = dictBody.remove("sRequestSha256");
    let baBody = fbaCanonicalFrame(&Value::Object(dictBody), I_MAXIMUM_BYTES)?;
    let sActualDigest = fsComputeJournalBytesSha256(&baBody);
    if sActualDigest != sDigest { return Err(JournalBridgeError); }
    let mut recordBudget = WireBudget::default();
    let mut listValues = Vec::with_capacity(iArity);
    for jsonTokens in listTokens { listValues.push(fjsonDecodeValue(jsonTokens, &mut recordBudget)?); }
    Ok((sOperation.to_owned(), sActualDigest, listValues))
}

fn fjsonString(sValue: &str) -> DecodedJournalValue {
    DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sValue))
}

fn fjsonObject(listFields: Vec<(&str, DecodedJournalValue)>) -> DecodedJournalValue {
    let mut dictObject = DecodedJournalObject::fdictCreateEmpty();
    for (sKey, jsonValue) in listFields { dictObject.fnInsertDecoded(PythonString::fsCreateFromUnicode(sKey), jsonValue); }
    DecodedJournalValue::Object(dictObject)
}

fn frecordDecodeHolder(jsonValue: &DecodedJournalValue) -> Result<HolderUpdate, JournalBridgeError> {
    let dictObject = match jsonValue { DecodedJournalValue::Object(dictObject) => dictObject, _ => return Err(JournalBridgeError) };
    let mut recordUpdate = HolderUpdate::frecordCreateEmpty();
    for (sKey, jsonField) in dictObject.flistBorrowEntries() {
        let recordField = match jsonField {
            DecodedJournalValue::Integer(iValue) if sKey.fbEqualsUnicode("iHolderPid") => HolderField::HolderPid(iValue.clone()),
            DecodedJournalValue::Integer(iValue) if sKey.fbEqualsUnicode("iHolderProcessGroup") => HolderField::HolderProcessGroup(iValue.clone()),
            DecodedJournalValue::Integer(iValue) if sKey.fbEqualsUnicode("iOwnerGeneration") => HolderField::OwnerGeneration(iValue.clone()),
            DecodedJournalValue::String(sValue) if sKey.fbEqualsUnicode("sDockerExecId") => HolderField::DockerExecId(sValue.clone()),
            DecodedJournalValue::String(sValue) if sKey.fbEqualsUnicode("sDockerContainerId") => HolderField::DockerContainerId(sValue.clone()),
            DecodedJournalValue::String(sValue) if sKey.fbEqualsUnicode("sReservationLabel") => HolderField::ReservationLabel(sValue.clone()),
            DecodedJournalValue::String(sValue) if sKey.fbEqualsUnicode("sExpectedSha256") => HolderField::ExpectedSha256(sValue.clone()),
            DecodedJournalValue::String(sValue) if sKey.fbEqualsUnicode("sPriorSha256") => HolderField::PriorSha256(sValue.clone()),
            _ => return Err(JournalBridgeError),
        };
        recordUpdate.fnInsert(recordField).map_err(|_| JournalBridgeError)?;
    }
    Ok(recordUpdate)
}

fn ftDescribeRefusal(errorRefused: JournalDecisionRefusal) -> Result<(&'static str, Vec<DecodedJournalValue>), JournalBridgeError> {
    use JournalDecisionRefusal::*;
    let (sReason, jsonContext) = match errorRefused {
        EmptyHolderIdentity => ("empty-holder-identity", fjsonObject(vec![])),
        OperationMissing { sOperationId } => ("operation-missing", fjsonObject(vec![("sOperationId", DecodedJournalValue::String(sOperationId))])),
        NotInFlight { sOperationId, recordState } => {
            let sState = match recordState { RecordState::Prepared => "PREPARED", RecordState::InFlight => "IN_FLIGHT", RecordState::CancelRequested => "CANCEL_REQUESTED", RecordState::NeedsReconciliation => "NEEDS_RECONCILIATION" };
            ("not-in-flight", fjsonObject(vec![("sOperationId", DecodedJournalValue::String(sOperationId)), ("sState", fjsonString(sState))]))
        }
        HolderIdentityChanged { sOperationId, sIdentityKey } => ("holder-identity-changed", fjsonObject(vec![("sOperationId", DecodedJournalValue::String(sOperationId)), ("sIdentityKey", DecodedJournalValue::String(sIdentityKey))])),
        NeedsReconciliation { sOperationId } => ("needs-reconciliation", fjsonObject(vec![("sOperationId", DecodedJournalValue::String(sOperationId))])),
        Unreadable(_) | InvalidTransition(_) => return Err(JournalBridgeError),
    };
    Ok(("refuse", vec![fjsonString(sReason), jsonContext]))
}

fn ftDecide(sOperation: &str, listValues: &[DecodedJournalValue]) -> Result<(&'static str, Vec<DecodedJournalValue>), JournalBridgeError> {
    if sOperation == "classify" {
        return match fjournalValidateDecodedJournal(&listValues[0]) {
            Ok(_) => {
                let dictPayload = match &listValues[0] { DecodedJournalValue::Object(dictPayload) => dictPayload, _ => return Err(JournalBridgeError) };
                let jsonOperations = dictPayload.foptionaljsonFind("dictOperations").ok_or(JournalBridgeError)?;
                Ok(("classify", vec![fjsonString("valid"), jsonOperations.clone(), fjsonString("")]))
            }
            Err(errorRead) => Ok(("classify", vec![fjsonString(errorRead.fsReadState()), fjsonObject(vec![]), DecodedJournalValue::String(errorRead.fsDescribe())])),
        };
    }
    let sOperationId = match &listValues[1] { DecodedJournalValue::String(sOperationId) => sOperationId, _ => return Err(JournalBridgeError) };
    let recordHolder;
    let recordTransition = match sOperation {
        "amend" => { recordHolder = frecordDecodeHolder(&listValues[2])?; PureJournalTransition::AmendHolder(&recordHolder) }
        "cancel" => PureJournalTransition::RequestCancel,
        "poison" => PureJournalTransition::MarkNeedsReconciliation(match &listValues[2] {
            DecodedJournalValue::Null => None,
            DecodedJournalValue::String(sNote) if sNote.fiReadLength() <= 512 => Some(sNote),
            _ => return Err(JournalBridgeError),
        }),
        "settle" => PureJournalTransition::Settle,
        _ => return Err(JournalBridgeError),
    };
    match frecordDecideJournalMutation(&listValues[0], sOperationId, recordTransition) {
        Ok(JournalDecision::Write(jsonPayload)) => Ok(("write", vec![jsonPayload])),
        Ok(JournalDecision::Remove) => Ok(("remove", vec![])),
        Err(errorRefused) => ftDescribeRefusal(errorRefused),
    }
}

/// Emit a fixed profile, then consume exactly one bounded request and EOF.
pub fn fnRunJournal() -> Result<(), JournalBridgeError> {
    let mut fileOutput = std::io::stdout().lock();
    fileOutput.write_all(BA_PROFILE).and_then(|_| fileOutput.flush()).map_err(|_| JournalBridgeError)?;
    let mut baRequest = Vec::new();
    std::io::stdin().lock().take((I_MAXIMUM_BYTES + 1) as u64).read_to_end(&mut baRequest).map_err(|_| JournalBridgeError)?;
    if baRequest.len() > I_MAXIMUM_BYTES { return Err(JournalBridgeError); }
    let (sOperation, sDigest, listValues) = ftParseRequest(&baRequest)?;
    let (sDisposition, listResult) = ftDecide(&sOperation, &listValues)?;
    let mut recordBudget = WireBudget::default();
    let mut listTokens = Vec::with_capacity(listResult.len());
    for jsonValue in &listResult { listTokens.push(fjsonEncodeValue(jsonValue, &mut recordBudget)?); }
    let mut dictResponse = Map::new();
    let _ = dictResponse.insert("iProtocolVersion".to_owned(), Value::from(1));
    let _ = dictResponse.insert("sRequestSha256".to_owned(), Value::from(sDigest));
    let _ = dictResponse.insert("sDisposition".to_owned(), Value::from(sDisposition));
    let _ = dictResponse.insert("listValues".to_owned(), Value::Array(listTokens));
    let baResponse = fbaCanonicalFrame(&Value::Object(dictResponse), I_MAXIMUM_BYTES - BA_PROFILE.len())?;
    if baResponse.len() + BA_PROFILE.len() > I_MAXIMUM_BYTES { return Err(JournalBridgeError); }
    fileOutput.write_all(&baResponse).and_then(|_| fileOutput.flush()).map_err(|_| JournalBridgeError)
}

#[cfg(test)]
mod capturedDigestTests {
    use super::fsComputeJournalBytesSha256;

    #[test]
    fn fnHashTheExactRawBytesRatherThanTheirDecodedValue() {
        for (baInput, sExpected) in [
            (b"".as_slice(), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
            (b"{}".as_slice(), "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"),
            (b"{ }".as_slice(), "257c1be96ae69f4b01c2c69bdb6d78605f59175819fb007d0bf245bf48444c4a"),
        ] {
            assert_eq!(fsComputeJournalBytesSha256(baInput), sExpected);
        }
    }
}
