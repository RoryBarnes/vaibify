//! The host describes the codes recorded by an image at startup.
use super::{DecodedJournalValue, ReadinessReport, foptionalsReadField};
use serde_json::{Value, json};

const S_RESOLVER_FAILED: &str = "dns-resolution-failed";
const S_RESOLVER_PROXIED: &str = "dns-proxied";

impl ReadinessReport {
    /// Only the daemon's observed state can explain an old resolver failure.
    pub(crate) fn fnApplyObservedNetworkState(&mut self, sContainerState: &str) {
        if sContainerState != "sealed" { return; }
        self.saWarnings.retain(|sLine| sLine.splitn(3, ": ").nth(1) != Some(S_RESOLVER_FAILED));
        self.iWarningCount = self.saWarnings.len();
        if let Some(listObservations) = &mut self.optionallistStartupObservations {
            for jsonObservation in listObservations {
                if jsonObservation["sCode"] == S_RESOLVER_FAILED {
                    let (sSummary, sRemedy) = foptionaltDescribeCode(S_RESOLVER_PROXIED).expect("known resolver code");
                    jsonObservation["sSummary"] = json!(sSummary);
                    jsonObservation["sRemedy"] = json!(sRemedy);
                    jsonObservation["sVerdict"] = json!("info");
                }
            }
        }
    }
}

pub(super) fn foptionallistDescribe(listObservations: &[DecodedJournalValue]) -> Option<Vec<Value>> {
    let mut listDescribed = Vec::new();
    for jsonEntry in listObservations {
        let DecodedJournalValue::Object(dictEntry) = jsonEntry else { continue; };
        let sCode = foptionalsReadField(dictEntry, "sCode", "")?;
        let optionaltMeaning = foptionaltDescribeCode(&sCode);
        let sUnknown;
        let (sSummary, sRemedy) = if let Some(tMeaning) = optionaltMeaning {
            tMeaning
        } else {
            sUnknown = format!("an observation this vaibify does not recognise ({}); \
                the image that wrote it is older or newer than this hub", fsQuoteCode(&sCode));
            (sUnknown.as_str(), "")
        };
        listDescribed.push(json!({
            "sCode": sCode, "sSubject": foptionalsReadField(dictEntry, "sSubject", "")?,
            "sIso": foptionalsReadField(dictEntry, "sIso", "")?,
            "sVerdict": foptionalsReadField(dictEntry, "sVerdict", "")?,
            "sProbeVersion": foptionalsReadField(dictEntry, "sProbeVersion", "")?,
            "sSummary": sSummary, "sRemedy": sRemedy, "bRecognised": optionaltMeaning.is_some(),
        }));
    }
    Some(listDescribed)
}

fn fsQuoteCode(sCode: &str) -> String {
    let sQuote = if sCode.contains('\'') && !sCode.contains('"') { '"' } else { '\'' };
    let mut sQuoted = sQuote.to_string();
    for sCharacter in sCode.chars() {
        match sCharacter {
            '\n' => sQuoted.push_str("\\n"),
            '\r' => sQuoted.push_str("\\r"),
            '\t' => sQuoted.push_str("\\t"),
            _ if sCharacter == sQuote || sCharacter == '\\' => {
                sQuoted.push('\\');
                sQuoted.push(sCharacter);
            }
            // A leading space keeps Rust from escaping a printable combining mark.
            _ if sCharacter.is_ascii_control() || (!sCharacter.is_ascii()
                && format!(" {sCharacter}").escape_debug().nth(1) == Some('\\')) => {
                let iCode = sCharacter as u32;
                if iCode <= 255 { sQuoted.push_str(&format!("\\x{iCode:02x}")); }
                else if iCode <= 0xffff { sQuoted.push_str(&format!("\\u{iCode:04x}")); }
                else { sQuoted.push_str(&format!("\\U{iCode:08x}")); }
            }
            _ => sQuoted.push(sCharacter),
        }
    }
    sQuoted.push(sQuote);
    sQuoted
}

#[test]
fn fnDistinguishPrintableMarksFromInvisibleCharactersInAnUnknownCode() {
    assert_eq!(fsQuoteCode("x\u{200b}\u{a0}\u{f0000}"), r"'x\u200b\xa0\U000f0000'");
    assert_eq!(fsQuoteCode("e\u{301}"), "'e\u{301}'");
}

pub(super) fn foptionaltDescribeCode(sCode: &str) -> Option<(&'static str, &'static str)> {
    Some(match sCode {
        "dns-resolved" => (
            "the container resolved a host this project depends on",
            "",
        ),
        S_RESOLVER_FAILED => (
            "the container could not resolve a host this project depends on",
            "Run `vaibify doctor --container` for the live state; if it still cannot resolve, `vaibify repair dns` clears a stale resolver.",
        ),
        "dns-not-attempted" => (
            "the resolver probe was skipped because this image has no `timeout`, so an unbounded lookup could have stalled startup",
            "",
        ),
        "dns-not-applicable" => (
            "networking is disabled for this project, so no name was resolved",
            "",
        ),
        S_RESOLVER_PROXIED => (
            "this container reaches the network only through vaibify's proxy, which resolves every name; the container's own resolver is disabled by design, so no name was looked up inside it",
            "",
        ),
        "clone-auth" => (
            "a repository clone needed credentials the container did not have",
            "Authenticate on the host (`gh auth login`) and rebuild, or configure the credential as a project secret.",
        ),
        "clone-network" => (
            "a repository clone could not reach the network",
            "Check this machine's connection, then `vaibify doctor --container --online`.",
        ),
        "clone-branch" => (
            "a repository's configured branch does not exist on the remote",
            "Correct the `branch:` for that repository in vaibify.yml.",
        ),
        "clone-unknown" => (
            "a repository clone failed for a reason the entrypoint could not classify",
            "The container log carries the first lines of git's own error.",
        ),
        "c-build" => (
            "a compiled dependency failed to build",
            "The container log carries the compiler's output.",
        ),
        "pip-not-a-package" => (
            "a repository has no setup.py or pyproject.toml, so pip skipped it",
            "Set `installMethod: reference` for that repository in vaibify.yml.",
        ),
        "pip-install" => (
            "a Python package failed to install",
            "The container log carries pip's output.",
        ),
        "pip-requirements" => (
            "a requirements file could not be installed in full",
            "The container log names which file and which line.",
        ),
        "requirements-dropped" => (
            "packages declared only in the repository's .vaibify/requirements.txt were absent from the image and are no longer installed",
            "Add the needed packages to `pythonPackages` in vaibify.yml and rebuild the image.",
        ),
        "agent-update-deferred" => (
            "an agent could not be updated because networking is disabled",
            "Expected for an isolated project; nothing to do.",
        ),
        "agent-update-failed" => (
            "an agent's own updater failed",
            "Not fatal: the installed version still runs. Re-check after the next start.",
        ),
        _ => return None,
    })
}
