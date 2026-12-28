//! JSON values as Python writes them: in a sentence for the user, in a file, and in a hash.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::operationJournal::PythonString;

use crate::journalJsonEncoding::fsFormatJournalPythonFloat;
use crate::pythonCharacters::fsQuotePythonString;

pub(crate) fn fsRepresentPythonText(sText: &str) -> String { fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)) }

/// Write a value as Python's `repr` does. The names of an object are in the order of the map.
pub(crate) fn fsRepresentPythonValue(jsonValue: &Value) -> String {
    match jsonValue {
        Value::Null => "None".into(),
        Value::Bool(bValue) => if *bValue { "True".into() } else { "False".into() },
        Value::String(sText) => fsRepresentPythonText(sText),
        Value::Number(recordNumber) if !recordNumber.is_f64() => recordNumber.to_string(),
        Value::Number(recordNumber) => recordNumber.as_f64().and_then(|dValue| fsFormatJournalPythonFloat(dValue).ok()).unwrap_or_else(|| recordNumber.to_string()),
        Value::Array(listValues) => format!("[{}]", listValues.iter().map(fsRepresentPythonValue).collect::<Vec<_>>().join(", ")),
        Value::Object(dictValues) => format!("{{{}}}", dictValues.iter()
            .map(|(sName, jsonInner)| format!("{}: {}", fsRepresentPythonText(sName), fsRepresentPythonValue(jsonInner))).collect::<Vec<_>>().join(", ")),
    }
}

/// Write a list of names as Python prints a list of texts.
pub(crate) fn fsRepresentPythonNames(saNames: &[&str]) -> String {
    format!("[{}]", saNames.iter().map(|sName| fsRepresentPythonText(sName)).collect::<Vec<_>>().join(", "))
}

/// Read a value as Python's `str(value or "")`: nothing, false, zero and an empty list are empty.
pub(crate) fn fsReadLooseText(jsonValue: &Value) -> String {
    let bEmpty = match jsonValue {
        Value::Null => true,
        Value::Bool(bValue) => !bValue,
        Value::Number(recordNumber) => recordNumber.as_f64() == Some(0.0),
        Value::String(sText) => return sText.clone(),
        Value::Array(listValues) => listValues.is_empty(),
        Value::Object(dictValues) => dictValues.is_empty(),
    };
    if bEmpty { String::new() } else { fsRepresentPythonValue(jsonValue) }
}

/// Write a text as Python's `json.dumps` does, with every character outside ASCII escaped.
pub(crate) fn fsWriteJsonText(sText: &str) -> String {
    let mut sWritten = String::from("\"");
    for sOne in sText.chars() {
        match sOne {
            '"' => sWritten.push_str("\\\""),
            '\\' => sWritten.push_str("\\\\"),
            '\n' => sWritten.push_str("\\n"),
            '\r' => sWritten.push_str("\\r"),
            '\t' => sWritten.push_str("\\t"),
            '\u{8}' => sWritten.push_str("\\b"),
            '\u{c}' => sWritten.push_str("\\f"),
            ' '..='~' => sWritten.push(sOne),
            _ => for iUnit in sOne.encode_utf16(&mut [0; 2]) { sWritten.push_str(&format!("\\u{iUnit:04x}")); },
        }
    }
    sWritten + "\""
}

/// Write a value on one line as Python's `json.dumps(…, sort_keys=True)` does, with these
/// separators between the parts and after a name. The order of a list is kept.
fn fsWriteJsonLine(jsonValue: &Value, sComma: &str, sColon: &str) -> Result<String, String> {
    Ok(match jsonValue {
        Value::Null => "null".to_owned(),
        Value::Bool(bValue) => bValue.to_string(),
        Value::Number(recordNumber) => match recordNumber.as_f64().filter(|_| recordNumber.is_f64()) {
            Some(dValue) => fsFormatJournalPythonFloat(dValue).map_err(|_| format!("the number {recordNumber} cannot be written"))?,
            None => recordNumber.to_string(),
        },
        Value::String(sValue) => fsWriteJsonText(sValue),
        Value::Array(listValues) => {
            let saParts: Vec<String> = listValues.iter().map(|jsonOne| fsWriteJsonLine(jsonOne, sComma, sColon)).collect::<Result<_, _>>()?;
            format!("[{}]", saParts.join(sComma))
        }
        Value::Object(dictValues) => {
            let mut saNames: Vec<&String> = dictValues.keys().collect();
            saNames.sort();
            let saParts: Vec<String> = saNames.into_iter()
                .map(|sName| Ok(format!("{}{sColon}{}", fsWriteJsonText(sName), fsWriteJsonLine(&dictValues[sName], sComma, sColon)?)))
                .collect::<Result<_, String>>()?;
            format!("{{{}}}", saParts.join(sComma))
        }
    })
}

/// Write a value in the one form that equal values share: names in order, no spaces.
pub(crate) fn fsWriteCanonicalJson(jsonValue: &Value) -> Result<String, String> { fsWriteJsonLine(jsonValue, ",", ":") }

/// Write a value as `json.dumps(…, sort_keys=True)` does without further options.
pub(crate) fn fsWritePlainJson(jsonValue: &Value) -> Result<String, String> { fsWriteJsonLine(jsonValue, ", ", ": ") }

/// Write a value as `json.dumps(…, indent=2, sort_keys=True)` does, for a file that a person may
/// open. Only the spelling of a number with an exponent can differ from Python's.
pub(crate) fn fsWriteIndentedJson(jsonRecord: &Value) -> Result<String, String> {
    let sText = serde_json::to_string_pretty(jsonRecord).map_err(|errorJson| errorJson.to_string())?;
    let mut sAscii = String::with_capacity(sText.len());
    for sOne in sText.chars() {
        if sOne == '\n' || (' '..='~').contains(&sOne) { sAscii.push(sOne); continue; }
        for iUnit in sOne.encode_utf16(&mut [0; 2]) { sAscii.push_str(&format!("\\u{iUnit:04x}")); }
    }
    Ok(sAscii)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnWriteValuesAsPythonPrintsThem() {
        let jsonValue = json!({"a": [null, true, false, 1, -2.0, 1e-8, "it's", "\n"], "b": {}, "é": []});
        assert_eq!(fsRepresentPythonValue(&jsonValue), r#"{'a': [None, True, False, 1, -2.0, 1e-08, "it's", '\n'], 'b': {}, 'é': []}"#);
        assert_eq!((fsRepresentPythonNames(&["x", "y'"]), fsRepresentPythonNames(&[])), (r#"['x', "y'"]"#.into(), "[]".into()));
    }

    #[test]
    fn fnReadNothingFromAnEmptyValue() {
        for jsonEmpty in [json!(null), json!(false), json!(0), json!(0.0), json!(""), json!([]), json!({})] { assert_eq!(fsReadLooseText(&jsonEmpty), "", "{jsonEmpty}"); }
        for (jsonValue, sText) in [(json!("x"), "x"), (json!(123), "123"), (json!(true), "True"), (json!([0]), "[0]")] { assert_eq!(fsReadLooseText(&jsonValue), sText); }
    }

    #[test]
    fn fnWriteJsonAsPythonDoes() {
        let jsonValue = json!({"b": [1, true, null, 1.0], "a": "\u{e9}\"\u{1f600}\u{7f}\n", "B": {}});
        assert_eq!(fsWriteCanonicalJson(&jsonValue).unwrap(), r#"{"B":{},"a":"\u00e9\"\ud83d\ude00\u007f\n","b":[1,true,null,1.0]}"#);
        assert_eq!(fsWritePlainJson(&json!({"b": [1, 1e-7], "a": {}})).unwrap(), r#"{"a": {}, "b": [1, 1e-07]}"#);
        assert_eq!(fsWriteIndentedJson(&json!({"b": ["é"], "a": {}})).unwrap(), "{\n  \"a\": {},\n  \"b\": [\n    \"\\u00e9\"\n  ]\n}");
    }
}
