//! Compare a running container's limits with the project settings for its next start.
//! These observations only describe differences. They never authorize a live update.
#![forbid(unsafe_code)]

pub(crate) mod concurrentRun;

use bollard::models::ContainerInspectResponse;
use crate::containerMemory::current::{fsFormatBytes, fsFormatByteAmount};

const I_BYTES_PER_GIGABYTE: i128 = 1 << 30;
const I_AGENT_MEMORY_ADVISORY_GIGABYTES: i128 = 5;
const I_NANO_CPUS_PER_CPU: i128 = 1_000_000_000;

#[derive(Debug, PartialEq)]
pub(crate) struct DesiredContainerLimits {
    // Truncating a finite binary64 product gives the exact integer Python
    // stores, even when the configured count exceeds the daemon's range.
    pub(crate) optionaldMemoryBytes: Option<f64>,
    pub(crate) iCpuCount: usize,
}

// Match Python's :g, including the switch to scientific notation after rounding.
fn fsFormatSignificantDigits(dValue: f64, iDigits: usize) -> String {
    let iPlaces = iDigits - 1;
    let sScientific = format!("{dValue:.iPlaces$e}");
    let (sMantissa, sExponent) = sScientific.split_once('e').expect("finite positive quantity");
    let iExponent: i32 = sExponent.parse().expect("decimal exponent");
    if !(-4..iDigits as i32).contains(&iExponent) {
        let sNumber = sMantissa.trim_end_matches('0').trim_end_matches('.');
        return format!("{sNumber}e{iExponent:+03}");
    }
    let iDecimals = (iPlaces as i32 - iExponent) as usize;
    let sFixed = format!("{dValue:.iDecimals$}");
    if iDecimals == 0 { return sFixed; }
    sFixed.trim_end_matches('0').trim_end_matches('.').to_owned()
}

// Python divides positive integers before rounding the result to binary64.
// Above 2^53 converting either input first can change the reported quota.
fn fdCalculateCpuLimit(iQuota: i64, iPeriod: i64) -> f64 {
    if iQuota <= 1 << 53 && iPeriod <= 1 << 53 { return iQuota as f64 / iPeriod as f64; }
    let mut iScale = 52 + iPeriod.ilog2() as i32 - iQuota.ilog2() as i32;
    let mut iDividend = (iQuota as u128) << iScale.max(0);
    let iDivisor = (iPeriod as u128) << (-iScale).max(0);
    // Normalize to 53 significant bits, then round to nearest, ties to even.
    if iDividend < iDivisor << 52 {
        iDividend <<= 1;
        iScale += 1;
    }
    let iQuotient = iDividend / iDivisor;
    let iTwiceRemainder = 2 * (iDividend % iDivisor);
    let bRoundUp = iTwiceRemainder > iDivisor || (iTwiceRemainder == iDivisor && iQuotient % 2 == 1);
    (iQuotient + u128::from(bRoundUp)) as f64 * 2.0_f64.powi(-iScale)
}

impl DesiredContainerLimits {
    /// Resolve a validated project against the caller's available host cores.
    /// Take the decoded CPU count as decimal digits so even a cap wider than usize can be clamped.
    pub(crate) fn foptionalrecordResolve(
        sCpuLimit: &str, iHostCores: usize, dMemoryLimitGigabytes: f64,
    ) -> Option<Self> {
        if sCpuLimit.is_empty() || !sCpuLimit.bytes().all(|iDigit| iDigit.is_ascii_digit()) { return None; }
        let iCpuLimit = sCpuLimit.parse::<usize>().unwrap_or(usize::MAX);
        let iCores = if iHostCores == 0 { 2 } else { iHostCores };
        let iCpuCount = if iCpuLimit == 0 { (iCores - 1).max(1) } else { iCpuLimit.min(iCores) };
        if !dMemoryLimitGigabytes.is_finite() || dMemoryLimitGigabytes < 0.0 { return None; }
        let optionaldMemoryBytes = if dMemoryLimitGigabytes == 0.0 {
            None
        } else {
            let dArgument = fsFormatSignificantDigits(dMemoryLimitGigabytes, 6).parse::<f64>().ok()?;
            let dBytes = dArgument * I_BYTES_PER_GIGABYTE as f64;
            if !dBytes.is_finite() { return None; }
            Some(dBytes.trunc())
        };
        Some(Self { optionaldMemoryBytes, iCpuCount })
    }

    pub(crate) fn fsaDescribeAdvisories(&self, bAgentEnabled: bool) -> Vec<String> {
        let Some(dBytes) = self.optionaldMemoryBytes else { return Vec::new(); };
        if !bAgentEnabled || dBytes >= (I_AGENT_MEMORY_ADVISORY_GIGABYTES * I_BYTES_PER_GIGABYTE) as f64 {
            return Vec::new();
        }
        vec![format!("This project runs an AI agent with a {} memory limit. Agents and the jobs they start \
            often need several GB; {I_AGENT_MEMORY_ADVISORY_GIGABYTES} GB is a starting point, not a requirement. \
            Raise or remove the limit in Settings.", fsFormatByteAmount(dBytes))]
    }

    pub(crate) fn fsaDescribeDrift(&self, recordInspection: &ContainerInspectResponse) -> Vec<String> {
        let Some(recordHost) = &recordInspection.host_config else { return Vec::new(); };
        let optionaliRunning = recordHost.memory.filter(|&iBytes| iBytes > 0).map(i128::from);
        let mut saLines = Vec::new();
        let bMatching = match (optionaliRunning, self.optionaldMemoryBytes) {
            (None, None) => true,
            (Some(iRunning), Some(dDesired)) => dDesired < i64::MAX as f64 && iRunning == dDesired as i128,
            _ => false,
        };
        if !bMatching {
            saLines.push(self.fsDescribeMemoryChange(optionaliRunning));
        }
        if let (Some(iRunning), Some(iSwap), Some(_)) =
            (optionaliRunning, recordHost.memory_swap, self.optionaldMemoryBytes)
        {
            if i128::from(iSwap) > iRunning {
                saLines.push(format!("This container can also use swap beyond its {} memory limit, where a \
                    process slows down before it is killed; the next Restart removes that allowance.",
                    fsFormatBytes(iRunning)));
            }
        }
        // The quota/period form is deliberately outside the NanoCpus comparison.
        if let Some(iNanoCpus) = recordHost.nano_cpus.filter(|&iValue| iValue > 0) {
            if i128::from(iNanoCpus) != self.iCpuCount as i128 * I_NANO_CPUS_PER_CPU {
                let dCpus = fdCalculateCpuLimit(iNanoCpus, I_NANO_CPUS_PER_CPU as i64);
                let sNumber = fsFormatSignificantDigits(dCpus, 6);
                let sUnit = if sNumber == "1" { "CPU" } else { "CPUs" };
                saLines.push(format!("This container runs with {sNumber} {sUnit}, but vaibify.yml asks for {0}; \
                    the next Restart will apply {0}.", self.iCpuCount));
            }
        }
        saLines
    }

    fn fsDescribeMemoryChange(&self, optionaliRunning: Option<i128>) -> String {
        let sRunning = match optionaliRunning {
            Some(iBytes) => format!("a {} memory limit", fsFormatBytes(iBytes)),
            None => "no memory limit".to_owned(),
        };
        match self.optionaldMemoryBytes {
            Some(dBytes) => format!("This container runs with {sRunning}, but vaibify.yml says {0}; \
                the next Restart will apply {0}.", fsFormatByteAmount(dBytes)),
            None => format!("This container runs with {sRunning}, but vaibify.yml sets none; \
                the next Restart will remove it."),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn frecordInspect(jsonFields: Value) -> ContainerInspectResponse {
        serde_json::from_value(json!({"HostConfig": jsonFields})).unwrap()
    }

    #[test]
    fn fnResolveCpuLimitsAgainstThisHost() {
        for (iLimit, iCores, iExpected) in [(0, 8, 7), (0, 1, 1), (9, 8, 8), (2, 8, 2), (0, 0, 1)] {
            let recordLimits = DesiredContainerLimits::foptionalrecordResolve(&iLimit.to_string(), iCores, 0.0).unwrap();
            assert_eq!(recordLimits.iCpuCount, iExpected);
            assert_eq!(recordLimits.optionaldMemoryBytes, None);
            assert!(recordLimits.fsaDescribeAdvisories(true).is_empty());
        }
    }

    #[test]
    fn fnUseTheRoundedMemoryArgumentBeforeComparingBytesAndGivingAdvice() {
        let recordSmall = DesiredContainerLimits::foptionalrecordResolve("1", 4, 0.2500004).unwrap();
        assert_eq!(recordSmall.optionaldMemoryBytes, Some(268435456.0));
        assert!(recordSmall.fsaDescribeAdvisories(false).is_empty());
        assert_eq!(recordSmall.fsaDescribeAdvisories(true), [
            "This project runs an AI agent with a 256 MB memory limit. Agents and the jobs they start \
             often need several GB; 5 GB is a starting point, not a requirement. Raise or remove the limit in Settings."
        ]);
        let recordNear = DesiredContainerLimits::foptionalrecordResolve("1", 4, 4.999999).unwrap();
        assert_eq!(recordNear.optionaldMemoryBytes, Some(5368709120.0));
        assert!(recordNear.fsaDescribeAdvisories(true).is_empty());
        let recordFraction = DesiredContainerLimits::foptionalrecordResolve("1", 4, 1.2).unwrap();
        assert_eq!(recordFraction.optionaldMemoryBytes, Some(1288490188.0));
        for dInvalid in [-1.0, f64::NAN, f64::INFINITY, f64::MAX] {
            assert!(DesiredContainerLimits::foptionalrecordResolve("1", 4, dInvalid).is_none());
        }
    }

    #[test]
    fn fnKeepIndependentCpuAndMemoryReportsForLargeProjectValues() {
        let recordLimits = DesiredContainerLimits::foptionalrecordResolve("18446744073709551616", 8, 1e30).unwrap();
        assert_eq!(recordLimits.iCpuCount, 8);
        assert_eq!(recordLimits.optionaldMemoryBytes, Some(1e30 * 1073741824.0));
        let recordHost = frecordInspect(json!({"Memory":i64::MAX, "NanoCpus":1000000000}));
        let saDrift = recordLimits.fsaDescribeDrift(&recordHost);
        assert_eq!(saDrift.len(), 2);
        assert!(saDrift[0].contains("1000000000000000019884624838656 GB"));
        assert!(saDrift[1].contains("vaibify.yml asks for 8"));
        assert!(recordLimits.fsaDescribeAdvisories(true).is_empty());
        assert_eq!(fsFormatSignificantDigits(1.015625, 6), "1.01562");
        for sInvalid in ["", "-1", "1.5"] {
            assert!(DesiredContainerLimits::foptionalrecordResolve(sInvalid, 8, 1.0).is_none());
        }
    }

    #[test]
    fn fnCompareLargeRunningLimitsToTheLastByte() {
        let recordLimits = DesiredContainerLimits::foptionalrecordResolve("1", 4, 10000000.0).unwrap();
        let iRequested = 10000000_i64 << 30;
        let recordEqual = frecordInspect(json!({"Memory":iRequested}));
        let recordHigher = frecordInspect(json!({"Memory":iRequested + 1}));
        assert!(recordLimits.fsaDescribeDrift(&recordEqual).is_empty());
        assert_eq!(recordLimits.fsaDescribeDrift(&recordHigher).len(), 1);
    }

    #[test]
    fn fnKeepUnreadableLimitsSeparateFromUnlimitedOrMatchingLimits() {
        let recordDesired = DesiredContainerLimits::foptionalrecordResolve("2", 4, 2.0).unwrap();
        assert!(recordDesired.fsaDescribeDrift(&ContainerInspectResponse::default()).is_empty());
        for jsonHost in [json!({}), json!({"Memory":0,"MemorySwap":0,"CpuQuota":10000,"CpuPeriod":10000})] {
            assert_eq!(recordDesired.fsaDescribeDrift(&frecordInspect(jsonHost)), [
                "This container runs with no memory limit, but vaibify.yml says 2 GB; the next Restart will apply 2 GB."
            ]);
        }
        for iSwap in [-1_i64, 0, 1073741824, 2147483648] {
            let recordExact = frecordInspect(json!({"Memory":2147483648_i64,"MemorySwap":iSwap,"NanoCpus":2000000000}));
            assert!(recordDesired.fsaDescribeDrift(&recordExact).is_empty());
        }
        let recordUnlimited = DesiredContainerLimits::foptionalrecordResolve("2", 4, 0.0).unwrap();
        let recordOld = frecordInspect(json!({"Memory":1073741824,"MemorySwap":2147483648_i64}));
        assert_eq!(recordUnlimited.fsaDescribeDrift(&recordOld), [
            "This container runs with a 1 GB memory limit, but vaibify.yml sets none; the next Restart will remove it."
        ]);
    }

    #[test]
    fn fnDescribeMemorySwapThenCpuInBannerOrder() {
        let recordDesired = DesiredContainerLimits::foptionalrecordResolve("0", 4, 1.5).unwrap();
        let recordOld = frecordInspect(json!({"Memory":1073741824, "MemorySwap":1610612736, "NanoCpus":1000000000,
            "CpuQuota":30000, "CpuPeriod":10000}));
        assert_eq!(recordDesired.fsaDescribeDrift(&recordOld), [
            "This container runs with a 1 GB memory limit, but vaibify.yml says 1.5 GB; the next Restart will apply 1.5 GB.",
            "This container can also use swap beyond its 1 GB memory limit, where a process slows down before it is \
             killed; the next Restart removes that allowance.",
            "This container runs with 1 CPU, but vaibify.yml asks for 3; the next Restart will apply 3.",
        ]);
    }

    #[test]
    fn fnCompareExactNanoCpusBeforeRoundingTheirLabel() {
        let recordDesired = DesiredContainerLimits::foptionalrecordResolve("1", 2, 0.0).unwrap();
        for (iNano, sExpected) in [
            (1_i64, "1e-09 CPUs"), (100000, "0.0001 CPUs"), (1000000001, "1 CPU"), (2345678901, "2.34568 CPUs"),
            (100000000000000, "100000 CPUs"), (1000000000000000, "1e+06 CPUs"),
        ] {
            let recordRunning = frecordInspect(json!({"NanoCpus":iNano}));
            assert_eq!(recordDesired.fsaDescribeDrift(&recordRunning), [format!(
                "This container runs with {sExpected}, but vaibify.yml asks for 1; the next Restart will apply 1."
            )]);
        }
    }
}
