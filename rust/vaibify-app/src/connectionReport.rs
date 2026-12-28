//! What a check of the connection to the archive saw, and what might explain it, in the words
//! of the Python version. Its known errors are kept and listed in the migration's record: it
//! speaks of "the file" when only the front page was asked for, says that a service "had not
//! answered" when the time ran out during its answer, and calls an empty answer a wait of 15 s.
//! The caller must have checked both services. Nothing here asks a server.
#![forbid(unsafe_code)]

use serde_json::Value;
use crate::downloadPolicy::fsDescribeSize;

fn fsReadField<'a>(jsonMeasured: &'a Value, sField: &str) -> &'a str { jsonMeasured[sField].as_str().unwrap_or_default() }

fn fdReadField(jsonMeasured: &Value, sField: &str) -> f64 { jsonMeasured[sField].as_f64().unwrap_or(0.0) }

fn fsNameService(jsonMeasured: &Value) -> &str {
    let sHost = fsReadField(jsonMeasured, "sServiceHost");
    if sHost.ends_with("zenodo.org") { "Zenodo" } else { sHost }
}

fn fsDescribeDuration(dSeconds: f64) -> String {
    if dSeconds < 90.0 { return format!("{:.0} s", dSeconds.max(1.0)); }
    if dSeconds < 5400.0 { format!("{:.0} minutes", dSeconds / 60.0) } else { format!("{:.1} hours", dSeconds / 3600.0) }
}

/// Describe the answer of a service that was reached.
fn flistDescribeAnswer(jsonMeasured: &Value) -> Vec<String> {
    let (sName, sReason) = (fsNameService(jsonMeasured), fsReadField(jsonMeasured, "sReason"));
    let mut saSeen = vec![format!("Reached {}.", fsReadField(jsonMeasured, "sServiceHost"))];
    let (dWait, dRate) = (fdReadField(jsonMeasured, "fRetryAfterSeconds"), fdReadField(jsonMeasured, "fBytesPerSecond"));
    if fsReadField(jsonMeasured, "sContentType").contains("text/html") {
        saSeen.push(format!("{sName} returned a web page instead of the file (perhaps a network login page or a bot check)."));
    } else if dWait > 0.0 {
        saSeen.push(format!("{sName} answered '{}' and asked vaibify to wait {dWait:.0} s.", sReason.to_lowercase()));
    } else if ![200, 206].contains(&jsonMeasured["iStatus"].as_u64().unwrap_or(0)) {
        saSeen.push(format!("{sName} answered {} {sReason} for the file.", jsonMeasured["iStatus"]));
    } else if jsonMeasured["iBytesRead"].as_u64().unwrap_or(0) == 0 {
        saSeen.push("It answered but sent no data within 15 s.".into());
    } else {
        let sRate = if dRate > 0.0 { format!(" and then sent at {:.1} MB/s", dRate / 1e6) } else { String::new() };
        saSeen.push(format!("It took {:.0} s to start sending{sRate}.", fdReadField(jsonMeasured, "fSecondsToFirstByte")));
        let iLeft = jsonMeasured["iExpectedBytes"].as_u64().unwrap_or(0).saturating_sub(jsonMeasured["iOffset"].as_u64().unwrap_or(0));
        if iLeft > 0 && dRate > 0.0 { saSeen.push(format!("The remaining {} would take about {} at this rate.", fsDescribeSize(iLeft), fsDescribeDuration(iLeft as f64 / dRate))); }
    }
    saSeen
}

/// Say what the check saw, in the order in which it saw it.
pub(crate) fn flistDescribeCheck(jsonMeasured: &Value) -> Vec<String> {
    let (sHost, sDetail) = (fsReadField(jsonMeasured, "sServiceHost"), fsReadField(jsonMeasured, "sServiceDetail"));
    let mut saSeen = match fsReadField(jsonMeasured, "sServiceOutcome") {
        "reached" => flistDescribeAnswer(jsonMeasured),
        "stalled" => vec![format!("Reached {sHost}, but it sent no data for 15 s after answering.")],
        "dropped" => vec![format!("Reached {sHost}, but the connection was closed by the other side ({sDetail}).")],
        "tls" => vec![format!("A secure connection to {sHost} could not be made ({sDetail}).")],
        "out-of-time" => vec![format!("{sHost} had not answered when the check reached its 45 s limit.")],
        _ => vec![format!("Could not reach {sHost} ({sDetail}).")],
    };
    match fsReadField(jsonMeasured, "sResolverOutcome") {
        "reached" => saSeen.push("Reached doi.org.".into()),
        "not-checked" => {}
        "out-of-time" => saSeen.push("doi.org did not answer within 10 s.".into()),
        _ => saSeen.push("Could not reach doi.org.".into()),
    }
    if jsonMeasured["bOutOfTime"] == true { saSeen.push("The check stopped at its 45 s limit.".into()); }
    saSeen
}

/// Say what might explain what was seen. Nothing means that nothing stands out.
pub(crate) fn flistExplainCheck(jsonMeasured: &Value) -> Vec<String> {
    let (sService, sName) = (fsReadField(jsonMeasured, "sServiceOutcome"), fsNameService(jsonMeasured));
    if !["reached", "stalled", "dropped"].contains(&sService) {
        if fsReadField(jsonMeasured, "sResolverOutcome") != "reached" { return vec!["This usually means this computer is offline, or a network filter is blocking them.".into()]; }
        return vec![format!("This computer is online, so the trouble is between here and {}: {sName} may be down, or a network filter may block it.", fsReadField(jsonMeasured, "sServiceHost"))];
    }
    let dRate = fdReadField(jsonMeasured, "fBytesPerSecond");
    let listReasons = [
        (fsReadField(jsonMeasured, "sContentType").contains("text/html"), "Open the file's address in a browser on this machine to see the page it shows.".to_string()),
        (fdReadField(jsonMeasured, "fRetryAfterSeconds") > 0.0, format!("{sName} is rate-limiting or in maintenance; the download retries on its own after the wait.")),
        (fdReadField(jsonMeasured, "fSecondsToFirstByte") > 5.0, format!("Slow starts like this often mean {sName} is busy.")),
        (dRate > 0.0 && dRate < 100_000.0, "At this rate the download continues, slowly; leaving it running costs nothing but time.".into()),
        (sService != "reached", format!("{sName} accepts connections but is not serving the file steadily; this is usually load on their side, and the download's own retries are the remedy.")),
    ];
    listReasons.into_iter().filter(|tReason| tReason.0).map(|tReason| tReason.1).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fjsonMeasure(jsonChanges: Value) -> Value {
        let mut jsonMeasured = json!({"sServiceHost":"zenodo.org", "sServiceOutcome":"reached", "sServiceDetail":"why", "sResolverOutcome":"reached", "iStatus":206, "sReason":"Partial", "sContentType":"", "fRetryAfterSeconds":0.0, "fSecondsToFirstByte":1.0, "iBytesRead":9, "fBytesPerSecond":2e6, "iOffset":0, "iExpectedBytes":400_000_000_u64, "bOutOfTime":false});
        for (sField, jsonValue) in jsonChanges.as_object().unwrap() { jsonMeasured[sField.as_str()] = jsonValue.clone(); }
        jsonMeasured
    }

    #[test]
    fn fnSayWhatWasSeen() {
        assert_eq!(flistDescribeCheck(&fjsonMeasure(json!({}))), ["Reached zenodo.org.", "It took 1 s to start sending and then sent at 2.0 MB/s.", "The remaining 400 MB would take about 3 minutes at this rate.", "Reached doi.org."]);
        for (jsonChanges, sExpected) in [(json!({"sContentType":"text/html"}), "a web page"), (json!({"fRetryAfterSeconds":7.0, "sReason":"Too Many"}), "'too many' and asked vaibify to wait 7 s"), (json!({"iStatus":404, "sReason":"Gone"}), "answered 404 Gone"), (json!({"iBytesRead":0}), "sent no data within"),
            (json!({"sServiceOutcome":"stalled"}), "sent no data for"), (json!({"sServiceOutcome":"dropped"}), "closed by the other side (why)"), (json!({"sServiceOutcome":"tls"}), "secure connection"), (json!({"sServiceOutcome":"out-of-time"}), "had not answered"), (json!({"sServiceOutcome":"unreachable"}), "Could not reach zenodo.org (why)"),
            (json!({"sResolverOutcome":"out-of-time"}), "within 10 s"), (json!({"sResolverOutcome":"dropped"}), "Could not reach doi.org"), (json!({"bOutOfTime":true}), "45 s limit")] {
            assert!(flistDescribeCheck(&fjsonMeasure(jsonChanges)).join(" ").contains(sExpected), "{sExpected}");
        }
        assert!(!flistDescribeCheck(&fjsonMeasure(json!({"sResolverOutcome":"not-checked"}))).join(" ").contains("doi.org"));
        assert_eq!([0.2, 89.0, 90.0, 5400.0].map(fsDescribeDuration), ["1 s", "89 s", "2 minutes", "1.5 hours"]);
    }

    #[test]
    fn fnExplainOnlyWhatStandsOut() {
        assert!(flistExplainCheck(&fjsonMeasure(json!({}))).is_empty());
        for (jsonChanges, sExpected) in [(json!({"sServiceOutcome":"tls", "sResolverOutcome":"dropped"}), "offline"), (json!({"sServiceOutcome":"tls"}), "is online"), (json!({"sContentType":"text/html"}), "in a browser"), (json!({"fRetryAfterSeconds":1.0}), "rate-limiting"), (json!({"fSecondsToFirstByte":5.1}), "is busy"), (json!({"fBytesPerSecond":99_999.0}), "slowly"), (json!({"sServiceOutcome":"stalled"}), "load on their side")] {
            let saReasons = flistExplainCheck(&fjsonMeasure(jsonChanges));
            assert!(saReasons.len() == 1 && saReasons[0].contains(sExpected), "{sExpected}: {saReasons:?}");
        }
    }
}
