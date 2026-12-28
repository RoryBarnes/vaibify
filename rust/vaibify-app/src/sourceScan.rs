//! Which files the source code of a script names, found by looking for the usual calls that read a
//! file and for quoted text that looks like a data file. This finds hints and proves nothing: a
//! name that the script puts together from pieces is not found.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerfileComposer::SA_LINE_ENDS;
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonCharacters::fbIsPythonWordCharacter;

// The patterns below are read by foptionalsMatchHere. In them, `~` stands for any space, `+` for
// at least one, `#` for a word, `*` for anything as short as possible, `&` for anything but `)` as
// long as possible, `$` for a quoted name, `?` for a quoted name or any word, `!` for no letter
// before, `%` for no letter or dot before, and `|` for a quotation mark and then one of the
// letters after it. A pattern that starts with `^` ignores the case.
const LIST_PYTHON_READS: [(&str, &[&str]); 19] = [
    ("np.load", &["np.load~(~$", "numpy.load~(~$"]), ("np.loadtxt", &["np.loadtxt~(~$", "numpy.loadtxt~(~$"]), ("np.genfromtxt", &["np.genfromtxt~(~$", "numpy.genfromtxt~(~$"]),
    ("pd.read_csv", &["pd.read_csv~(~$", "pandas.read_csv~(~$"]), ("pd.read_excel", &["pd.read_excel~(~$", "pandas.read_excel~(~$"]), ("pd.read_parquet", &["pd.read_parquet~(~$", "pandas.read_parquet~(~$"]),
    ("pd.read_json", &["pd.read_json~(~$", "pandas.read_json~(~$"]), ("pd.read_hdf", &["pd.read_hdf~(~$", "pandas.read_hdf~(~$"]), ("pd.read_stata", &["pd.read_stata~(~$", "pandas.read_stata~(~$"]),
    ("pd.read_spss", &["pd.read_spss~(~$", "pandas.read_spss~(~$"]), ("pd.read_sas", &["pd.read_sas~(~$", "pandas.read_sas~(~$"]), ("h5py.File", &["h5py.File~(~$"]), ("fits.open", &["%fits.open~(~$"]),
    ("loadmat", &["loadmat~(~$"]), ("Image.open", &["Image.open~(~$"]), ("csv.reader(open)", &["csv.reader~(~open~(~$", "csv.DictReader~(~open~(~$"]), ("json.load(open)", &["json.load~(~open~(~$"]),
    ("os.path.join", &["os.path.join~(~$"]), ("open", &["%open~(~$"]),
];
const LIST_R_READS: [(&str, &[&str]); 10] = [
    ("read.csv", &["read.csv~(~$"]), ("read.table", &["read.table~(~$"]), ("read.delim", &["read.delim~(~$"]), ("readRDS", &["readRDS~(~$"]), ("load", &["!load~(~$"]),
    ("readLines", &["readLines~(~$"]), ("scan", &["scan~(~$"]), ("read_csv", &["read_csv~(~$"]), ("read_excel", &["read_excel~(~$"]), ("fread", &["fread~(~$"]),
];
const LIST_C_READS: [(&str, &[&str]); 3] = [("fopen", &["fopen~(~$"]), ("ifstream", &["ifstream+#~(~$"]), ("H5Fopen", &["H5Fopen~(~$"])];
const LIST_FORTRAN_READS: [(&str, &[&str]); 1] = [("OPEN(FILE=)", &["^open~(&file~=~$"])];
const LIST_RUST_READS: [(&str, &[&str]); 3] = [("File::open", &["File::open~(~$"]), ("fs::read", &["fs::read~(~$"]), ("fs::read_to_string", &["fs::read_to_string~(~$"])];
const LIST_JAVASCRIPT_READS: [(&str, &[&str]); 3] = [("fs.readFileSync", &["fs.readFileSync~(~$"]), ("fs.readFile", &["fs.readFile~(~$"]), ("require", &["require~(~$"])];
const LIST_PERL_READS: [(&str, &[&str]); 2] = [("open", &["!open~(~#~,~$"]), ("IO::File->new", &["IO::File->new~(~$"])];
const LIST_SHELL_READS: [(&str, &[&str]); 3] = [("cat", &["!cat+?"]), ("source", &["!source+?"]), ("<", &["<~?"])];
const LIST_JULIA_READS: [(&str, &[&str]); 5] = [("CSV.read", &["CSV.read~(~$"]), ("open", &["%open~(~$"]), ("read", &["%read~(~$"]), ("load", &["%load~(~$"]), ("readlines", &["%readlines~(~$"])];
const LIST_MATLAB_READS: [(&str, &[&str]); 6] = [("load", &["!load~(~$"]), ("fopen", &["fopen~(~$"]), ("readtable", &["readtable~(~$"]), ("csvread", &["csvread~(~$"]), ("dlmread", &["dlmread~(~$"]), ("importdata", &["importdata~(~$"])];
const LIST_GO_READS: [(&str, &[&str]); 4] = [("os.Open", &["os.Open~(~$"]), ("os.ReadFile", &["os.ReadFile~(~$"]), ("ioutil.ReadFile", &["ioutil.ReadFile~(~$"]), ("os.OpenFile", &["os.OpenFile~(~$"])];
const LIST_PYTHON_WRITES: [(&str, &[&str]); 11] = [
    ("np.save", &["np.save~(~$"]), ("np.savez", &["np.savez~(~$"]), ("np.savez_compressed", &["np.savez_compressed~(~$"]), ("np.savetxt", &["np.savetxt~(~$"]), (".to_csv", &[".to_csv~(~$"]), (".to_excel", &[".to_excel~(~$"]),
    (".to_parquet", &[".to_parquet~(~$"]), (".to_hdf", &[".to_hdf~(~$"]), ("json.dump", &["json.dump~(*,~open~(~$"]), ("pickle.dump", &["pickle.dump~(*,~open~(~$"]), ("open(write)", &["open~(~$&|wa"]),
];
const LIST_R_WRITES: [(&str, &[&str]); 4] = [("write.csv", &["write.csv~(*,~$"]), ("saveRDS", &["saveRDS~(*,~$"]), ("write.table", &["write.table~(*,~$"]), ("writeLines", &["writeLines~(*,~$"])];
const LIST_C_WRITES: [(&str, &[&str]); 1] = [("fopen(write)", &["fopen~(~$&|w"])];
const LIST_SHELL_WRITES: [(&str, &[&str]); 2] = [(">", &[">~?"]), (">>", &[">>~?"])];
const LIST_FILE_ENDINGS: [&str; 35] = [
    ".csv", ".dat", ".txt", ".tsv", ".json", ".hdf5", ".h5", ".fits", ".mat", ".npy", ".npz", ".pkl", ".parquet", ".xlsx", ".xls", ".sav", ".sas7bdat", ".dta", ".nc", ".xml",
    ".yaml", ".yml", ".ini", ".cfg", ".log", ".out", ".in", ".png", ".jpg", ".pdf", ".svg", ".bmp", ".tif", ".tiff", ".gif",
];

fn fbIsQuote(sText: &str) -> bool { sText.starts_with(['"', '\'']) }

fn fsSkipSpaces(sText: &str) -> &str { sText.trim_start_matches(|sOne| fbIsPythonWhitespace(u32::from(sOne))) }

/// Measure a quoted name with its quotation marks, or any word if `bAnyWord`. Zero means that
/// there is none. The two marks may differ, as in Python's pattern.
fn fiMeasureName(sText: &str, bAnyWord: bool) -> usize {
    if fbIsQuote(sText) {
        let iInside = sText[1..].find(['"', '\'']).unwrap_or(0);
        if iInside > 0 { return iInside + 2; }
    }
    if bAnyWord { sText.find(|sOne| fbIsPythonWhitespace(u32::from(sOne))).unwrap_or(sText.len()) } else { 0 }
}

/// Match a pattern from `iAt` to its end, and give the name that it found.
fn foptionalsMatchHere<'a>(sPattern: &str, sLine: &'a str, iAt: usize, sName: &'a str) -> Option<&'a str> {
    let Some(sMark) = sPattern.get(..1) else { return Some(sName) };
    let (sLeft, sRest) = (&sPattern[1..], &sLine[iAt..]);
    let optionalsBefore = sLine[..iAt].chars().next_back();
    let bAfterWord = optionalsBefore.is_some_and(|sOne| fbIsPythonWordCharacter(u32::from(sOne)));
    let fiterFindEnds = |sText: &'a str| sText.char_indices().map(|(iOffset, _)| iOffset).chain([sText.len()]);
    match sMark {
        // Counted only here: a line of nothing but spaces would otherwise take very long.
        "~" | "+" => {
            let iSpaces = sRest.len() - fsSkipSpaces(sRest).len();
            if sMark == "+" && iSpaces == 0 { None } else { foptionalsMatchHere(sLeft, sLine, iAt + iSpaces, sName) }
        }
        "#" => {
            let iLength = sRest.len() - sRest.trim_start_matches(|sOne| fbIsPythonWordCharacter(u32::from(sOne))).len();
            if iLength > 0 { foptionalsMatchHere(sLeft, sLine, iAt + iLength, sName) } else { None }
        }
        "!" => if bAfterWord { None } else { foptionalsMatchHere(sLeft, sLine, iAt, sName) },
        "%" => if bAfterWord || optionalsBefore == Some('.') { None } else { foptionalsMatchHere(sLeft, sLine, iAt, sName) },
        "$" | "?" => match fiMeasureName(sRest, sMark == "?") {
            0 => None,
            iLength => foptionalsMatchHere(sLeft, sLine, iAt + iLength, &sRest[..iLength]),
        },
        "*" => fiterFindEnds(sRest).find_map(|iSkip| foptionalsMatchHere(sLeft, sLine, iAt + iSkip, sName)),
        "&" => {
            let sInside = &sRest[..sRest.find(')').unwrap_or(sRest.len())];
            let iaSkips: Vec<usize> = fiterFindEnds(sInside).collect();
            iaSkips.into_iter().rev().find_map(|iSkip| foptionalsMatchHere(sLeft, sLine, iAt + iSkip, sName))
        }
        "|" => (fbIsQuote(sRest) && sRest[1..].starts_with(|sOne| sLeft.contains([sOne]))).then_some(sName),
        // A single `<` reads a file; two of them start a text in the script itself.
        "<" if optionalsBefore == Some('<') || sRest.starts_with("<<") => None,
        _ => if sRest.starts_with(sMark) { foptionalsMatchHere(sLeft, sLine, iAt + 1, sName) } else { None },
    }
}

/// Find the first place in a line where one of the patterns matches, and give its name.
fn foptionalsFindName<'a>(saPatterns: &[&str], sLine: &'a str, sLower: &'a str) -> Option<&'a str> {
    sLine.char_indices().find_map(|(iAt, _)| saPatterns.iter().find_map(|sPattern| match sPattern.strip_prefix('^') {
        // Only ASCII letters change in the lower line, so every place in it is the same.
        Some(sFolded) => foptionalsMatchHere(sFolded, sLower, iAt, "").map(|sName| {
            let iStart = sName.as_ptr() as usize - sLower.as_ptr() as usize;
            &sLine[iStart..iStart + sName.len()]
        }),
        None => foptionalsMatchHere(sPattern, sLine, iAt, ""),
    }))
}

/// Give the ending of a file name with its dot, in lower case.
fn fsReadEnding(sName: &str) -> String {
    let sLast = sName.rsplit('/').next().unwrap_or_default().trim_start_matches('.');
    sLast.rfind('.').map_or(String::new(), |iDot| sLast[iDot..].to_lowercase())
}

fn fbIsAddress(sName: &str) -> bool { ["http://", "https://", "ftp://"].iter().any(|sStart| sName.starts_with(sStart)) }

fn fbHasKnownEnding(sEnding: &str) -> bool { LIST_FILE_ENDINGS.contains(&sEnding) }

/// Report whether a name in a call that reads a file looks like a file and not like a module.
fn fbLooksLikePath(sName: &str) -> bool {
    let sName = fsTrim(sName);
    if sName.is_empty() || fbIsAddress(sName) { return false; }
    let sEnding = fsReadEnding(sName);
    sName.contains(['/', '{']) || fbHasKnownEnding(&sEnding) || (2..=6).contains(&sEnding.chars().count())
}

/// Report whether any quoted text looks like a data file. This is stricter, because most quoted
/// text is something else.
fn fbLooksLikeDataFile(sText: &str) -> bool {
    let sText = fsTrim(sText);
    if sText.is_empty() || fbIsAddress(sText) || sText.contains('{') || sText.ends_with('/') || sText.matches(' ').count() >= 3 { return false; }
    fbHasKnownEnding(&fsReadEnding(sText)) || sText.contains('/')
}

/// List the lines of code with their numbers, without empty lines and comments.
fn flistNumberCode<'a>(sSource: &'a str, sComment: &str) -> Vec<(usize, &'a str)> {
    let iterLines = flistSplitLines(sSource).into_iter().enumerate().map(|(iLine, sLine)| (iLine + 1, sLine.trim_end_matches(SA_LINE_ENDS)));
    iterLines.filter(|(_, sLine)| !fsTrim(sLine).is_empty() && !fsTrim(sLine).starts_with(sComment)).collect()
}

fn flistFindCalls(sSource: &str, listPatterns: &[(&str, &[&str])], sComment: &str) -> Vec<Value> {
    let mut listFound = Vec::new();
    for (iLine, sLine) in flistNumberCode(sSource, sComment) {
        let sLower = sLine.to_ascii_lowercase();
        for (sLabel, saPatterns) in listPatterns {
            let Some(sRaw) = foptionalsFindName(saPatterns, sLine, &sLower) else { continue };
            let optionalsInside = ['"', '\''].into_iter().find_map(|sQuote| sRaw.strip_prefix(sQuote).map(|sRest| sRest.strip_suffix(sQuote).unwrap_or(if sRest.is_empty() { "" } else { sRaw })));
            let sName = optionalsInside.unwrap_or(sRaw);
            if fbLooksLikePath(sName) { listFound.push(json!({"sFileName":sName, "sLoadFunction":sLabel, "iLineNumber":iLine})); }
        }
    }
    listFound
}

/// List the quoted texts of a line, without their marks. A backslash keeps the next character.
fn flistReadQuoted(sLine: &str) -> Vec<&str> {
    let mut saFound = Vec::new();
    let mut iStart = 0;
    while let Some(iQuote) = sLine[iStart..].find(['"', '\'']).map(|iFound| iStart + iFound) {
        let mut bKept = false;
        let optionaliEnd = sLine[iQuote + 1..].char_indices().find_map(|(iOffset, sOne)| {
            let bEnds = !bKept && matches!(sOne, '"' | '\'');
            bKept = !bKept && sOne == '\\';
            bEnds.then_some(iQuote + 1 + iOffset)
        });
        iStart = match optionaliEnd {
            Some(iEnd) if iEnd > iQuote + 1 => { saFound.push(&sLine[iQuote + 1..iEnd]); iEnd + 1 }
            _ => iQuote + 1,
        };
    }
    saFound
}

fn flistFindQuoted(sSource: &str, sComment: &str, sLabel: &str, fbIsWanted: impl Fn(&str) -> bool) -> Vec<Value> {
    flistNumberCode(sSource, sComment).into_iter().flat_map(|(iLine, sLine)| flistReadQuoted(sLine).into_iter().map(move |sText| (iLine, sText)))
        .filter(|(_, sText)| fbIsWanted(sText)).map(|(iLine, sText)| json!({"sFileName":sText, "sLoadFunction":sLabel, "iLineNumber":iLine})).collect()
}

/// Choose what starts a comment in a language, the calls that read a file and the ones that write.
fn ftChoosePatterns(sLanguage: &str) -> (&'static str, &'static [(&'static str, &'static [&'static str])], &'static [(&'static str, &'static [&'static str])]) {
    match sLanguage {
        "python" => ("#", &LIST_PYTHON_READS, &LIST_PYTHON_WRITES),
        "r" => ("#", &LIST_R_READS, &LIST_R_WRITES),
        "shell" => ("#", &LIST_SHELL_READS, &LIST_SHELL_WRITES),
        "c" => ("//", &LIST_C_READS, &LIST_C_WRITES),
        "rust" => ("//", &LIST_RUST_READS, &[]),
        "javascript" => ("//", &LIST_JAVASCRIPT_READS, &[]),
        "go" => ("//", &LIST_GO_READS, &[]),
        "fortran" => ("!", &LIST_FORTRAN_READS, &[]),
        "matlab" => ("%", &LIST_MATLAB_READS, &[]),
        "julia" => ("#", &LIST_JULIA_READS, &[]),
        "perl" => ("#", &LIST_PERL_READS, &[]),
        _ => ("#", &[], &[]),
    }
}

/// List the files that a script seems to read: first the ones in a call that reads, then other
/// quoted texts that look like data files. A file that the script writes is left out, wherever
/// it has the same name.
pub(crate) fn flistScanForReads(sSource: &str, sLanguage: &str) -> Vec<Value> {
    let (sComment, listReads, listWrites) = ftChoosePatterns(sLanguage);
    let mut listFound = flistFindCalls(sSource, listReads, sComment);
    if matches!(sLanguage, "json" | "yaml") { listFound = flistFindQuoted(sSource, "\n", "config-reference", fbLooksLikePath); }
    // `require` names a module more often than a file.
    listFound.retain(|jsonFound| jsonFound["sLoadFunction"] != "require" || jsonFound["sFileName"].as_str().is_some_and(|sName| sName.starts_with("./") || sName.starts_with("../") || fbHasKnownEnding(&fsReadEnding(sName))));
    let setCalled: BTreeSet<String> = listFound.iter().filter_map(|jsonFound| jsonFound["sFileName"].as_str().map(str::to_string)).collect();
    listFound.extend(flistFindQuoted(sSource, sComment, "string-literal", |sText| fbLooksLikeDataFile(sText) && !setCalled.contains(sText)));
    let fsNameLast = |jsonFound: &Value| jsonFound["sFileName"].as_str().and_then(|sName| sName.rsplit('/').next()).unwrap_or_default().to_string();
    let setWritten: BTreeSet<String> = flistFindCalls(sSource, listWrites, sComment).iter().map(fsNameLast).collect();
    listFound.retain(|jsonFound| !setWritten.contains(&fsNameLast(jsonFound)));
    listFound
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fsListNames(sSource: &str, sLanguage: &str) -> String {
        flistScanForReads(sSource, sLanguage).iter().map(|jsonFound| format!("{}:{}:{}", jsonFound["iLineNumber"], jsonFound["sLoadFunction"].as_str().unwrap(), jsonFound["sFileName"].as_str().unwrap())).collect::<Vec<String>>().join(" ")
    }

    #[test]
    fn fnFindTheCallsThatRead() {
        for (sLanguage, sSource, sExpected) in [
            ("python", "# np.load('no.npy')\n\nx = numpy.load ( 'a.npy')\nfits.open('b.fits'); my.fits.open('c')", "3:np.load:a.npy 4:fits.open:b.fits"),
            ("python", "with reopen('a.q'): pass\nopen('b.q')\nf.open('c.q')\ncsv.reader(open('d.q'))", "2:open:b.q 4:csv.reader(open):d.q 4:open:d.q"),
            ("fortran", "! open(file='no.d')\n      Open(UNIT=1, File = 'Data/A.d', FILE='B.d')", "2:OPEN(FILE=):B.d 2:string-literal:Data/A.d"),
            ("c", "std::ifstream  in(\"a.d\"); // x\n// fopen(\"no.d\")", "1:ifstream:a.d"),
            ("shell", "cat a.txt | sort\nconcat no.txt\nprog < in.dat\nprog << END.x\nprog <<END.x", "1:cat:a.txt 3:<:in.dat"),
            ("perl", "open(FH, 'a.d')", "1:open:a.d"),
            ("javascript", "require('fs.x')\nrequire('./b')\nrequire('c.json')", "2:require:./b 3:require:c.json"),
            ("yaml", "# file: 'a.csv'\nname: 'word'\npath: \"{b}\"", "1:config-reference:a.csv 3:config-reference:{b}"),
        ] { assert_eq!(fsListNames(sSource, sLanguage), sExpected, "{sSource}"); }
    }

    #[test]
    fn fnScanALongLineOfSpacesInTime() {
        let recordStart = std::time::Instant::now();
        assert!(flistScanForReads(&format!("x{}y", " ".repeat(200_000)), "python").is_empty());
        assert!(recordStart.elapsed().as_secs() < 20);
    }

    #[test]
    fn fnFindQuotedDataFiles() {
        for (sSource, sExpected) in [("x = 'a.csv' + \"d/e\"", "1:string-literal:a.csv 1:string-literal:d/e"), ("x = 'https://a/b.csv', 'a{b}.csv', 'dir/', 'a b c d.csv', 'word', 'v.xyz'", ""), ("x = 'a\\'b.csv' 'c.csv'", "1:string-literal:a\\'b.csv 1:string-literal:c.csv"), ("x = f('', 'c.csv')", ""), ("x = 'open", "")] { assert_eq!(fsListNames(sSource, "python"), sExpected, "{sSource}"); }
    }

    #[test]
    fn fnLeaveOutWhatTheScriptWrites() {
        for (sLanguage, sSource) in [("python", "np.savetxt('out/a.csv', x)\nnp.loadtxt('a.csv')"), ("python", "open('a.csv', mode='w')"), ("python", "json.dump(dict(a=1), open('a.json', 'w'))"), ("r", "write.csv(x, 'a.csv')"), ("c", "fopen(\"a.csv\", \"w\")"), ("shell", "sort >> 'a.csv'")] { assert_eq!(fsListNames(sSource, sLanguage), "", "{sSource}"); }
        assert_eq!(fsListNames("open('a.csv', 'r')", "python"), "1:open:a.csv");
    }
}
