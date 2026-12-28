//! Name the libraries in a project's dependency lock that choose their own code by
//! processor. No execution profile reaches them, so a project that uses one must be told.
//! The lock is only what a project declares, and these notes say so.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;

/// The packages that bring Intel MKL. NumPy from pip brings OpenBLAS and none of these.
const SA_MKL: [&str; 7] = ["mkl", "mkl-service", "intel-openmp", "mkl_fft", "mkl-fft", "mkl_random", "mkl-random"];

/// Each family of libraries, with the packages that bring it.
const LIST_FAMILIES: [(&str, &[&str]); 5] = [
    ("SciPy's own OpenBLAS", &["scipy"]),
    ("oneDNN (inside PyTorch or TensorFlow)", &["torch", "tensorflow", "tensorflow-cpu"]),
    ("Numba", &["numba", "llvmlite"]),
    ("FFTW", &["pyfftw"]),
    ("Julia", &["juliacall", "julia", "juliapkg"]),
];

fn fbIsForGpu(sPackage: &str) -> bool { sPackage == "pycuda" || ["cupy", "nvidia-", "jax-cuda"].iter().any(|sStart| sPackage.starts_with(sStart)) }

/// List the families that the lock brings, with their packages. The last is everything that
/// runs on a graphics processor.
fn flistFindFamilies(setNames: &BTreeSet<String>) -> Vec<(&'static str, Vec<String>)> {
    let setPlain: BTreeSet<String> = setNames.iter().map(|sName| sName.replace('_', "-")).collect();
    let mut listFound: Vec<(&'static str, Vec<String>)> = LIST_FAMILIES.iter().map(|tFamily| (tFamily.0, setPlain.iter().filter(|sName| tFamily.1.contains(&sName.as_str())).cloned().collect())).collect();
    listFound.push(("GPU libraries", setPlain.iter().filter(|sName| fbIsForGpu(sName)).cloned().collect()));
    listFound.retain(|tFamily| !tFamily.1.is_empty());
    listFound
}

fn fsDescribeFamilies(listFound: &[(&str, Vec<String>)]) -> String {
    if listFound.is_empty() { return String::new(); }
    let saNamed: Vec<String> = listFound.iter().map(|tFamily| format!("{} ({})", tFamily.0, tFamily.1.join(", "))).collect();
    format!("Your requirements.lock also pins libraries that choose their own code by processor or run on a GPU, which neither execution profile covers: {}. Files they produce can differ between computers whichever answer you give; Level 3 judges them by your published comparisons.", saNamed.join("; "))
}

/// Say what the lock shows. `resultLock` holds nothing when there is no lock, and an error
/// when it could not be read. In both cases the answer is that nobody knows.
pub(crate) fn fjsonDescribeLibraries(resultLock: Result<Option<&str>, String>) -> Value {
    let fjsonUnknown = |sNote: &str| json!({"bMklFound":null, "listMklPackages":[], "sNote":sNote, "sHeadline":"Maths library: could not tell.", "listUncoveredLibraries":[], "sUncoveredNote":""});
    let sLock = match resultLock {
        Ok(Some(sText)) => sText,
        Ok(None) => return fjsonUnknown("There is no requirements.lock to read, so vaibify cannot tell which maths library this project uses."),
        Err(_) => return fjsonUnknown("The requirements.lock could not be read, so vaibify cannot tell which maths library this project uses."),
    };
    let setNames: BTreeSet<String> = flistSplitLines(sLock).into_iter().map(|sLine| fsTrim(sLine).split(['=', '<', '>', '!', ';', '[', ' ']).next().unwrap_or("").to_lowercase()).collect();
    let saMkl: Vec<&String> = setNames.iter().filter(|sName| SA_MKL.contains(&sName.as_str())).collect();
    let listFound = flistFindFamilies(&setNames);
    let (sHeadline, sNote) = if saMkl.is_empty() {
        ("Maths library: no Intel MKL package in your dependency lock; the profiles cover the OpenBLAS a pip-installed NumPy uses.",
         "Your requirements.lock names no Intel MKL package, so this project most likely uses OpenBLAS, which the execution profiles cover. Note this reads what the environment DECLARES: a package installed by hand, or one already in the base image, would not show up here.".to_string())
    } else {
        ("Maths library: your dependency lock pins Intel MKL, which no execution profile covers.",
         format!("Your requirements.lock pins {}, so this project probably uses Intel MKL. Neither answer covers it: the execution profiles set NumPy, OpenBLAS and the C math library, and MKL chooses its own routines by processor. Its CNR mode (MKL_CBWR) is the setting that pins them, and it is yours to set.", saMkl.iter().map(|sName| sName.as_str()).collect::<Vec<_>>().join(", ")))
    };
    json!({"bMklFound":!saMkl.is_empty(), "listMklPackages":saMkl, "sNote":sNote, "sHeadline":sHeadline, "sUncoveredNote":fsDescribeFamilies(&listFound),
        "listUncoveredLibraries":listFound.iter().map(|tFamily| json!({"sLibrary":tFamily.0, "listPackages":tFamily.1})).collect::<Vec<_>>()})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNameTheLibrariesThatNoProfileCovers() {
        let jsonFound = fjsonDescribeLibraries(Ok(Some("MKL_fft==1 \\\n    --hash=sha256:a\nscipy[x]>1\nnumpy==2\ncupy-cuda12x==1\nLLVMlite==1\nnumba==1\n")));
        assert_eq!((&jsonFound["bMklFound"], &jsonFound["listMklPackages"]), (&json!(true), &json!(["mkl_fft"])));
        assert_eq!(jsonFound["listUncoveredLibraries"], json!([{"sLibrary":"SciPy's own OpenBLAS", "listPackages":["scipy"]}, {"sLibrary":"Numba", "listPackages":["llvmlite", "numba"]}, {"sLibrary":"GPU libraries", "listPackages":["cupy-cuda12x"]}]));
        assert!(jsonFound["sUncoveredNote"].as_str().unwrap().contains("covers: SciPy's own OpenBLAS (scipy); Numba (llvmlite, numba); GPU libraries (cupy-cuda12x). Files"));
        assert!(jsonFound["sNote"].as_str().unwrap().contains("pins mkl_fft, so"));
        let jsonPlain = fjsonDescribeLibraries(Ok(Some("numpy==2\n")));
        assert_eq!((&jsonPlain["bMklFound"], &jsonPlain["sUncoveredNote"]), (&json!(false), &json!("")));
    }

    #[test]
    fn fnSayWhenNobodyKnows() {
        for (resultLock, sReason) in [(Ok(None), "There is no"), (Err("denied".to_string()), "could not be read")] {
            let jsonUnknown = fjsonDescribeLibraries(resultLock);
            assert!(jsonUnknown["bMklFound"].is_null());
            assert!(jsonUnknown["sNote"].as_str().unwrap().contains(sReason));
        }
    }
}
