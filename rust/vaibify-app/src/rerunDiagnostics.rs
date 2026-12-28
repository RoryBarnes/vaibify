//! Keep the reason why a rebuild failed: the first failure and the last lines of output
//! before it. The record is published with the project, so it has a limited size, and the
//! passwords and tokens that vaibify recognizes are hidden. Others can remain.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::stepLabels::flistCreateStepLabels;
use crate::credentialRedactor::fsRedactCredentials;
use crate::levelThreeBlockers::flistSplitLines;

/// How many of the last lines of output, and how many reasons, are kept.
const I_LINES_KEPT: usize = 40;

/// How many characters of one line are kept.
const I_CHARACTERS_KEPT: usize = 1000;

/// A line with more characters than this is left out.
const I_CHARACTERS_SEARCHED: usize = 10_000;

/// What was seen so far. `jsonFailure` stays null until something fails. `bHideNext` says
/// that the last line announced a secret which the next one may hold.
#[derive(Default)]
pub(crate) struct RerunWatch { iStepNumber: u64, saRecent: Vec<String>, bHideNext: bool, jsonFailure: Value }

impl RerunWatch {
    /// Take one event of the run into account. Later steps fail because the first one did,
    /// so only the first failure counts. An unknown event changes nothing.
    pub(crate) fn fnObserve(&mut self, jsonWorkflow: &Value, jsonEvent: &Value) {
        match jsonEvent["sType"].as_str().unwrap_or("") {
            "stepStarted" => { self.iStepNumber = jsonEvent["iStepNumber"].as_u64().unwrap_or(0); self.saRecent.clear(); self.bHideNext = false; }
            "output" | "outputBatch" => self.fnKeepOutput(jsonEvent),
            "preflightFailed" if self.jsonFailure.is_null() => {
                let saErrors: Vec<String> = jsonEvent["listErrors"].as_array().into_iter().flatten().take(I_LINES_KEPT).map(|jsonLine| ftShowLine(jsonLine).0).collect();
                self.jsonFailure = json!({"sKind":"preflight", "listErrors":saErrors, "listOutputTail":[]});
            }
            "stepFail" if self.jsonFailure.is_null() => self.jsonFailure = self.fjsonDescribeStep(jsonWorkflow, jsonEvent),
            _ => {}
        }
    }

    fn fnKeepOutput(&mut self, jsonEvent: &Value) {
        let listLines = jsonEvent["listLines"].as_array().map_or_else(|| std::slice::from_ref(&jsonEvent["sLine"]), Vec::as_slice);
        for jsonLine in listLines.iter().filter(|jsonLine| jsonEvent["listLines"].is_array() || !jsonLine.is_null()) {
            let (sShown, bAnnounces) = ftShowLine(jsonLine);
            let bBlank = sShown.trim().is_empty();
            self.saRecent.push(if self.bHideNext && !bBlank { "<redacted>".into() } else { sShown });
            if !bBlank { self.bHideNext = bAnnounces; }
        }
        let iExtra = self.saRecent.len().saturating_sub(I_LINES_KEPT);
        let _ = self.saRecent.drain(..iExtra);
    }

    /// Name the step by its label, as the dashboard does, and not by its place in the list.
    fn fjsonDescribeStep(&self, jsonWorkflow: &Value, jsonEvent: &Value) -> Value {
        let iNumber = jsonEvent["iStepNumber"].as_u64().filter(|iFound| *iFound > 0).unwrap_or(self.iStepNumber);
        let iStep = usize::try_from(iNumber.saturating_sub(1)).unwrap_or(usize::MAX);
        let listSteps = jsonWorkflow["listSteps"].as_array().map_or(&[][..], Vec::as_slice);
        let listInteractive: Vec<bool> = listSteps.iter().map(|jsonStep| jsonStep["bInteractive"] == true).collect();
        let sLabel = flistCreateStepLabels(&listInteractive).get(iStep).cloned().unwrap_or_default();
        let sName = listSteps.get(iStep).and_then(|jsonStep| jsonStep["sName"].as_str()).unwrap_or("");
        // An exit code that is not a whole number is unknown, and never a zero.
        let jsonExit = if jsonEvent["iExitCode"].is_null() { json!(0) } else { json!(jsonEvent["iExitCode"].as_i64()) };
        json!({"sKind":"step", "sStepLabel":sLabel, "sStepName":sName, "iExitCode":jsonExit, "listOutputTail":self.saRecent})
    }

    /// The record of the first failure, or an empty one when no failure was reported.
    pub(crate) fn fjsonReport(&self) -> Value { if self.jsonFailure.is_null() { json!({}) } else { self.jsonFailure.clone() } }
}

/// Report whether a value that follows this text would be hidden.
fn fbAnnouncesASecret(sText: &str) -> bool {
    let sWithValue = format!("{sText}x");
    fsRedactCredentials(&sWithValue) != sWithValue
}

/// Make one line fit to publish, and say whether it ends by announcing a secret, as in
/// `password:`. Nothing of a very long line is shown, because cutting it first could hide
/// the sign that it holds a secret. An entry of several lines goes when one announces it.
fn ftShowLine(jsonLine: &Value) -> (String, bool) {
    let sLine = jsonLine.as_str().map_or_else(|| jsonLine.to_string(), str::to_string);
    let iCharacters = sLine.chars().count();
    if iCharacters > I_CHARACTERS_SEARCHED { return (format!("<a line of {iCharacters} characters is left out>"), sLine.trim_end_matches(char::is_control).trim_end().ends_with([':', '='])); }
    let listAnnounces: Vec<bool> = flistSplitLines(&sLine).into_iter().map(|sPart| sPart.trim_end_matches(char::is_control).trim_end()).filter(|sPart| !sPart.is_empty()).map(|sPart| sPart.ends_with([':', '=']) && fbAnnouncesASecret(sPart)).collect();
    let (bLast, listEarlier) = listAnnounces.split_last().map_or((false, &[][..]), |tParts| (*tParts.0, tParts.1));
    let sShown = if listEarlier.contains(&true) { "<redacted>".into() } else { fsRedactCredentials(&sLine) };
    (sShown.chars().take(I_CHARACTERS_KEPT).collect(), bLast)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonWatch(listEvents: &[Value]) -> Value {
        let jsonWorkflow = json!({"listSteps":[{"sName":"Look", "bInteractive":true}, {"sName":"Make"}, {"sName":"Plot"}]});
        let mut recordWatch = RerunWatch::default();
        for jsonEvent in listEvents { recordWatch.fnObserve(&jsonWorkflow, jsonEvent); }
        recordWatch.fjsonReport()
    }

    #[test]
    fn fnKeepTheFirstFailureAndTheLinesBeforeIt() {
        let listEvents = [json!({"sType":"stepStarted", "iStepNumber":1}), json!({"sType":"output", "sLine":"old"}), json!({"sType":"stepStarted", "iStepNumber":2}), json!({"sType":"outputBatch", "listLines":["one", 2]}), json!({"sType":"output", "sLine":"my password is x"}), json!({"sType":"odd"}),
            json!({"sType":"stepFail", "iExitCode":3}), json!({"sType":"output", "sLine":"later"}), json!({"sType":"stepFail", "iStepNumber":3, "iExitCode":4}), json!({"sType":"preflightFailed", "listErrors":["x"]})];
        assert_eq!(fjsonWatch(&listEvents), json!({"sKind":"step", "sStepLabel":"A01", "sStepName":"Make", "iExitCode":3, "listOutputTail":["one", "2", "<redacted>"]}));
        assert_eq!(fjsonWatch(&listEvents[..6]), json!({}));
        assert_eq!(fjsonWatch(&[json!({"sType":"stepFail", "iStepNumber":9})]), json!({"sKind":"step", "sStepLabel":"", "sStepName":"", "iExitCode":0, "listOutputTail":[]}));
    }

    #[test]
    fn fnKeepTheRecordShortAndWithoutSecrets() {
        let saLines: Vec<String> = (0..100).map(|iLine| format!("line {iLine}")).collect();
        let jsonTail = fjsonWatch(&[json!({"sType":"outputBatch", "listLines":saLines}), json!({"sType":"stepFail", "iStepNumber":2})])["listOutputTail"].clone();
        assert_eq!((jsonTail.as_array().unwrap().len(), &jsonTail[0], &jsonTail[39]), (40, &json!("line 60"), &json!("line 99")));
        assert_eq!(fjsonWatch(&[json!({"sType":"preflightFailed", "listErrors":["A01: no script", "https://u:abc@h.org/a is not there"]})]), json!({"sKind":"preflight", "listErrors":["A01: no script", "https://<redacted>@h.org/a is not there"], "listOutputTail":[]}));
    }

    #[test]
    fn fnHideASecretThatFollowsItsName() {
        let fjsonTail = |saLines: &[&str]| fjsonWatch(&[json!({"sType":"outputBatch", "listLines":saLines}), json!({"sType":"stepFail", "iStepNumber":2})])["listOutputTail"].clone();
        assert_eq!(fjsonTail(&["password:", "", "abc", "next", "api_key =", "def", "note:", "ghi", "client_secret:", "jkl"]), json!(["<redacted>", "", "<redacted>", "next", "api_key =", "<redacted>", "note:", "ghi", "client_secret:", "<redacted>"]));
        let sLong = "x".repeat(5000);
        assert_eq!(fjsonTail(&[&format!("hunter {} was the password", "x".repeat(10_000)), "password:\nabc", "note:\r", "seen", "a:\n\nb", "password:\rabc", &format!("{}password:", "x".repeat(10_000)), "abc"]), json!(["<a line of 10024 characters is left out>", "<redacted>", "note:", "seen", "a:\n\nb", "<redacted>", "<a line of 10009 characters is left out>", "<redacted>"]));
        assert_eq!(fjsonTail(&[&sLong])[0].as_str().unwrap().len(), 1000);
        let saReasons = vec!["reason"; 100];
        assert_eq!(fjsonWatch(&[json!({"sType":"preflightFailed", "listErrors":saReasons})])["listErrors"].as_array().unwrap().len(), 40);
        assert!(fjsonWatch(&[json!({"sType":"stepFail", "iExitCode":"137"})])["iExitCode"].is_null());
    }
}
