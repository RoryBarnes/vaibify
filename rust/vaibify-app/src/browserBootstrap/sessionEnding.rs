//! Ending notices for returning browsers, using acquisition-validated resource names.

use super::BrowserSessionExpiry;

pub(super) fn fsDescribeDisconnect(sName: &str) -> String {
    format!(
        "This browser session ended because its dashboard stopped answering. \
         Container '{sName}' kept running, and its work and its lock were retained; \
         run 'vaibify open' to attach a fresh tab."
    )
}

pub(super) fn ftDescribeExpiry(recordExpiry: &BrowserSessionExpiry) -> (String, String) {
    let sName = recordExpiry.optionalrecordOwner.as_ref().map_or("", |recordOwner|
        recordOwner.ftBorrowBrowserBinding().0);
    ftFormatExpiryNotices(sName, recordExpiry.dCapSeconds)
}

fn ftFormatExpiryNotices(sName: &str, dCapSeconds: f64) -> (String, String) {
    let sContainerClause = if sName.is_empty() {
        "No container was held by it.".to_owned()
    } else {
        format!(
            "Container '{sName}' kept running and its pipeline work was retained, \
             but any terminal this tab had open was closed, which stopped everything started in it."
        )
    };
    let dHours = (dCapSeconds / 3600.0).round_ties_even();
    (
        format!(
            "This browser session reached its maximum lifetime ({dHours:.0}h) and ended. \
             {sContainerClause} Run 'vaibify open' for a fresh tab, or raise the session cap in Settings."
        ),
        format!(
            "This browser session ended after a long stretch with no activity. \
             {sContainerClause} Run 'vaibify open' for a fresh tab."
        ),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnDescribeDisconnectionWithAnAllowedContainerName() {
        assert_eq!(fsDescribeDisconnect("Fixture 1._-"), concat!(
            "This browser session ended because its dashboard stopped answering. ",
            "Container 'Fixture 1._-' kept running, and its work and its lock were retained; ",
            "run 'vaibify open' to attach a fresh tab.",
        ));
    }

    #[test]
    fn fnDescribeOwnedExpiryWithItsTerminalConsequences() {
        let (sCap, sIdle) = ftFormatExpiryNotices("Fixture 1._-", 9000.0);
        assert_eq!(sCap, concat!(
            "This browser session reached its maximum lifetime (2h) and ended. ",
            "Container 'Fixture 1._-' kept running and its pipeline work was retained, ",
            "but any terminal this tab had open was closed, which stopped everything started in it. ",
            "Run 'vaibify open' for a fresh tab, or raise the session cap in Settings.",
        ));
        assert_eq!(sIdle, concat!(
            "This browser session ended after a long stretch with no activity. ",
            "Container 'Fixture 1._-' kept running and its pipeline work was retained, ",
            "but any terminal this tab had open was closed, which stopped everything started in it. ",
            "Run 'vaibify open' for a fresh tab.",
        ));
    }

    #[test]
    fn fnDescribeOwnerlessExpiryUsingTheCapAndRoundHalfToEven() {
        for (dCapSeconds, sExpectedHours) in [
            (0.0, "0"), (-0.0, "-0"), (1799.0, "0"), (1800.0, "0"), (1801.0, "1"),
            (12600.0, "4"),
        ] {
            let recordExpiry = BrowserSessionExpiry {
                sSessionId: "private-fixture-session".into(), optionalrecordOwner: None,
                bReachedCap: false, dAgeSeconds: 42.0, dIdleSeconds: 42.0,
                dReportedWarningFraction: 0.0, dCapSeconds, dIdleLimitSeconds: 42.0,
            };
            let (sCap, sIdle) = ftDescribeExpiry(&recordExpiry);
            assert_eq!(sCap, format!(
                "This browser session reached its maximum lifetime ({sExpectedHours}h) and ended. \
                 No container was held by it. Run 'vaibify open' for a fresh tab, or raise the session cap in Settings."
            ));
            assert_eq!(sIdle, concat!(
                "This browser session ended after a long stretch with no activity. ",
                "No container was held by it. Run 'vaibify open' for a fresh tab.",
            ));
        }
    }
}
