//! The port that the hub used last, in `~/.vaibify/hub-port.json`. The next start asks for the
//! same port, so that a page left open in the browser finds the hub again. The file is only a
//! convenience: whatever is wrong with it, the hub starts.
#![forbid(unsafe_code)]

use std::io;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;
use serde_json::{json, Value};

use crate::durableFile::{foptionalsWriteFileDurably, fsReadOrdinaryFile};

const S_FILE: &str = "hub-port.json";
const I_FIRST_PORT: u16 = 1024;

/// Read the port, or nothing when the file is missing, damaged or names no port of a user.
pub(crate) fn foptionaliReadHubPort(pathVaibify: &Path) -> Option<u16> {
    let jsonStored: Value = serde_json::from_str(&fsReadOrdinaryFile(&pathVaibify.join(S_FILE)).ok()?).ok()?;
    jsonStored["iPort"].as_u64().and_then(|iPort| u16::try_from(iPort).ok()).filter(|iPort| *iPort >= I_FIRST_PORT)
}

/// Keep the port for the next start. Returns a warning when that failed, never an error.
pub(crate) fn foptionalsKeepHubPort(pathVaibify: &Path, iPort: u16, sStartedAt: &str) -> Option<String> {
    if iPort < I_FIRST_PORT { return None; }
    let sContent = format!("{:#}", json!({"iPort": iPort, "iPid": std::process::id(), "sStartedIso": sStartedAt}));
    let resultWritten: io::Result<Option<String>> = std::fs::DirBuilder::new().recursive(true).mode(0o700).create(pathVaibify)
        .and_then(|()| foptionalsWriteFileDurably(&pathVaibify.join(S_FILE), sContent.as_bytes(), 0o600));
    resultWritten.map_err(|errorIo| format!("Warning: could not persist hub port {iPort} to {}: {errorIo}", pathVaibify.join(S_FILE).display()))
        .unwrap_or_else(Some)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn fnOfferTheLastPortOfAUserOnly() {
        let pathHome = std::env::temp_dir().join(format!("hubPort-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        assert_eq!(foptionaliReadHubPort(&pathHome), None);
        assert_eq!(foptionalsKeepHubPort(&pathHome, 80, "now"), None);
        assert!(!pathHome.exists());
        assert_eq!(foptionalsKeepHubPort(&pathHome, 8123, "now"), None);
        assert_eq!((foptionaliReadHubPort(&pathHome), std::fs::metadata(&pathHome).unwrap().mode() & 0o777), (Some(8123), 0o700));
        for (sPort, optionaliPort) in [("1024", Some(1024)), ("65535", Some(65535)), ("1023", None), ("65536", None), ("true", None), ("8123.0", None), ("\"8123\"", None)] {
            std::fs::write(pathHome.join(S_FILE), format!("{{\"iPort\": {sPort}}}")).unwrap();
            assert_eq!(foptionaliReadHubPort(&pathHome), optionaliPort, "{sPort}");
        }
        for sDamaged in ["", "{", "[]", "7"] {
            std::fs::write(pathHome.join(S_FILE), sDamaged).unwrap();
            assert_eq!(foptionaliReadHubPort(&pathHome), None, "{sDamaged}");
        }
        assert!(foptionalsKeepHubPort(&pathHome.join(S_FILE), 8123, "now").unwrap().starts_with("Warning: could not persist hub port 8123 to "));
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
