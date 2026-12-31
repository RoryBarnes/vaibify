"""Manage deterministic test file templates and their content hashes.

The quantitative standards JSON consumed by the parametrized
``test_quantitative_benchmark`` template carries the following
required fields per entry: ``sName``, ``sDataFile``, ``sAccessPath``,
``fValue``, ``sUnit``. Optional fields recognized by the template:

- ``sFormat``     — explicit format override
- ``fRtol``       — per-entry relative tolerance (defaults to
  ``fDefaultRtol`` from the top-level dict)
- ``fAtol``       — per-entry absolute tolerance (defaults ``1e-8``)
- ``sMetricKind`` — ``single`` / ``mean`` / ``std`` /
  ``percentile_5`` / ``percentile_25`` / ``percentile_50`` /
  ``percentile_75`` / ``percentile_95``
- ``iSampleSize`` — N from the pilot run (used to audit ``fRtol``)
- ``fObservedCv`` — pilot-run coefficient of variation (or ``null``)
- ``sNote``       — free-form annotation, e.g. unseeded-randomness
  placeholder warning

The top-level dict also carries an optional
``sStochasticityClassification`` (``deterministic`` / ``stochastic``
/ ``stochastic_unseeded`` / ``unintrospectable``) and, when the
classification is ``unintrospectable``, an ``sIntrospectorError``
string, and ``sGenerator`` -- who derived the standards:
``deterministic`` (vaibify, from the outputs), ``llm-fallback`` (a
language model, after vaibify could not understand the outputs) or
``llm`` (a language model, at the researcher's request). Adding new
optional fields does not require a template-hash bump; the runtime
ignores fields it does not consume.
"""

__all__ = [
    "fsQuantitativeTemplateHash",
    "fsIntegrityTemplateHash",
    "fbIsVaibifyTemplateHash",
    "fbStampedFileIsUnmodified",
    "fbFileCarriesTemplateStamp",
    "SET_PRIOR_TEMPLATE_HASHES",
    "T_QUALITATIVE_NAME_FORMATS",
    "fsQualitativeTemplateHash",
    "fsBuildQuantitativeTestCode",
    "fsBuildIntegrityTestCode",
    "fsBuildQualitativeTestCode",
    "S_GENERATOR_DETERMINISTIC",
    "S_GENERATOR_LLM_FALLBACK",
    "S_GENERATOR_LLM",
]

import hashlib
import re


S_GENERATOR_DETERMINISTIC = "deterministic"
S_GENERATOR_LLM_FALLBACK = "llm-fallback"
S_GENERATOR_LLM = "llm"


def _fsComputeTemplateHash(sTemplate):
    """Strip any existing hash line, then SHA-256 the remainder.

    The stamp sits on the SECOND line of a generated file, so the strip
    must match at any line start: hashing a generated file then yields
    the hash stamped into it.
    """
    sStripped = re.sub(
        r"^# vaibify-template-hash: [0-9a-f]+\n", "",
        sTemplate, count=1, flags=re.MULTILINE,
    )
    sDigest = hashlib.sha256(sStripped.encode("utf-8")).hexdigest()
    return sDigest[:16]


# The hash of each earlier version of a shipped test template. A test
# file stamped with one of these was written by vaibify from a template
# that has since changed, so it is neither a researcher's custom test
# nor unsafe to regenerate. When a template changes, add its outgoing
# hash here; testTemplateHashesArePinned fails until you do. This set
# was recovered from every template state on every branch since stamps
# began (2026-04-07), including the loader source the quantitative
# template embeds from dataLoaders.py.
SET_PRIOR_TEMPLATE_HASHES = frozenset({
    "090a2a920c2b644d", "0ccc97aca67bf292", "11cc91e482b8d820",
    "40f3ee6077b966f0", "7e22364c432d473b", "821f14ef71f21392",
    "c57bb651124ec908", "ceb9b5c2df7d9688", "d51b9f208b37d5b9",
    "d9eaaaee8d060432", "e8ecfeb08b7c4baa",
    "2f2bcca297cdbe84", "a0b0edd935351486", "cb40b69c8238fb37",
    "306871107a074847", "58c5e9fcc16b62ec",
    "15914651d5c3886f", "8b0221fffe19b9af",
    "bfc1b56b32586ac9",
})


def fbIsVaibifyTemplateHash(sStampedHash, sCurrentHash):
    """Return True if a stamped hash names the current or an earlier template."""
    return (
        sStampedHash == sCurrentHash
        or sStampedHash in SET_PRIOR_TEMPLATE_HASHES
    )


def _fsEmbedTemplateHash(sTemplate):
    """Prepend a template-hash comment as the second line."""
    sHash = _fsComputeTemplateHash(sTemplate)
    listLines = sTemplate.split("\n", 1)
    sFirstLine = listLines[0]
    sRest = listLines[1] if len(listLines) > 1 else ""
    return (
        sFirstLine + "\n"
        + f"# vaibify-template-hash: {sHash}\n"
        + sRest
    )


def _fbFileMatchesTemplate(
    connectionDocker, sContainerId, sFilePath, sTemplate,
):
    """Return True if the file is safe to overwrite."""
    from .llmInvoker import fsReadFileFromContainer
    sExisting = fsReadFileFromContainer(
        connectionDocker, sContainerId, sFilePath,
    )
    if not sExisting or not isinstance(sExisting, str):
        return True
    sExpectedHash = _fsComputeTemplateHash(sTemplate)
    matchHash = re.search(
        r"^# vaibify-template-hash: ([0-9a-f]+)",
        sExisting, re.MULTILINE,
    )
    if matchHash:
        return fbStampedFileIsUnmodified(sExisting, sExpectedHash)
    sEmbedded = _fsEmbedTemplateHash(sTemplate)
    return sExisting.strip() == sEmbedded.strip()


def fbFileCarriesTemplateStamp(sFileText):
    """Return True when a file's text carries a vaibify template stamp.

    A file without one was written before stamping or by hand, and
    nothing in it says which.
    """
    return re.search(
        r"^# vaibify-template-hash: [0-9a-f]+", sFileText, re.MULTILINE,
    ) is not None


def fbStampedFileIsUnmodified(sFileText, sCurrentHash):
    """Return True when a stamped file is vaibify's own, byte for byte.

    The stamp alone only says which template the file STARTED as: a
    researcher who appended a test kept the stamp, so trusting it let
    regeneration overwrite their edit without asking. The file is
    vaibify's unmodified output only when its stamp names a known
    template AND its own text, with the stamp line stripped exactly as
    stamping inserted it, still hashes to that stamp.
    """
    matchHash = re.search(
        r"^# vaibify-template-hash: ([0-9a-f]+)",
        sFileText, re.MULTILINE,
    )
    if not matchHash:
        return False
    sStampedHash = matchHash.group(1)
    return (
        fbIsVaibifyTemplateHash(sStampedHash, sCurrentHash)
        and _fsComputeTemplateHash(sFileText) == sStampedHash
    )


def fsQuantitativeTemplateHash():
    """Return the current quantitative template hash."""
    return _fsComputeTemplateHash(fsBuildQuantitativeTestCode())


def fsIntegrityTemplateHash():
    """Return the current integrity template hash."""
    return _fsComputeTemplateHash(fsBuildIntegrityTestCode())


def fsQualitativeTemplateHash():
    """Return the current qualitative template hash."""
    return _fsComputeTemplateHash(fsBuildQualitativeTestCode())


_QUANTITATIVE_TEMPLATE_HEADER = \
    '"""Quantitative benchmark tests generated by vaibify."""\n\nimport pytest\n\n'

_QUANTITATIVE_TEMPLATE_FOOTER = '''

def _fdictLoadStandardsFile():
    """Load the quantitative standards JSON file."""
    # The standards file carries the SAME step suffix as this test
    # file ("test_quantitative_<step>.py" pairs with
    # "quantitative_standards_<step>.json"), derived from __file__ so
    # one template serves suffixed and legacy fixed names alike.
    sSuffix = pathlib.Path(__file__).stem[len("test_quantitative"):]
    sJsonPath = str(
        pathlib.Path(__file__).parent
        / ("quantitative_standards" + sSuffix + ".json")
    )
    with open(sJsonPath, encoding="utf-8") as fileHandle:
        return json.load(fileHandle)


_DICT_STANDARDS = _fdictLoadStandardsFile()
_F_DEFAULT_RTOL = _DICT_STANDARDS.get("fDefaultRtol", 1e-6)
_LIST_STANDARDS = _DICT_STANDARDS["listStandards"]
_STEP_DIRECTORY = str(pathlib.Path(__file__).parent.parent)


@pytest.mark.parametrize(
    "dictStandard",
    _LIST_STANDARDS,
    ids=[s["sName"] for s in _LIST_STANDARDS],
)
def test_quantitative_benchmark(dictStandard):
    """Compare output value against stored benchmark within tolerance."""
    fActual = _ffLoadValue(
        dictStandard["sDataFile"],
        dictStandard["sAccessPath"],
        _STEP_DIRECTORY,
        sFormat=dictStandard.get("sFormat", ""),
    )
    fExpected = dictStandard["fValue"]
    fRtol = dictStandard.get("fRtol", _F_DEFAULT_RTOL)
    fAtol = dictStandard.get("fAtol", 1e-08)
    assert np.allclose(fActual, fExpected, rtol=fRtol, atol=fAtol), (
        f"{dictStandard[\'sName\']}: expected {fExpected}, got {fActual}"
    )
'''


def fsBuildQuantitativeTestCode():
    """Return the deterministic quantitative test file content."""
    from .dataLoaders import fsReadLoaderSource
    sLoaderSource = fsReadLoaderSource()
    sTemplate = (
        _QUANTITATIVE_TEMPLATE_HEADER
        + sLoaderSource
        + _QUANTITATIVE_TEMPLATE_FOOTER
    )
    return _fsEmbedTemplateHash(sTemplate)


_INTEGRITY_TEST_TEMPLATE = '''"""Integrity tests generated by vaibify."""

import json
import os
import pathlib

import numpy as np
import pytest

try:
    import h5py
except ImportError:
    h5py = None

try:
    import csv as csvModule
except ImportError:
    csvModule = None


def _fdictLoadIntegrityStandards():
    """Load the integrity standards JSON file."""
    # The standards file carries the SAME step suffix as this test
    # file ("test_integrity_<step>.py" pairs with
    # "integrity_standards_<step>.json"), derived from __file__ so
    # one template serves suffixed and legacy fixed names alike.
    sSuffix = pathlib.Path(__file__).stem[len("test_integrity"):]
    sJsonPath = str(
        pathlib.Path(__file__).parent
        / ("integrity_standards" + sSuffix + ".json")
    )
    with open(sJsonPath, encoding="utf-8") as fileHandle:
        return json.load(fileHandle)


_DICT_STANDARDS = _fdictLoadIntegrityStandards()
_LIST_STANDARDS = _DICT_STANDARDS["listStandards"]
_STEP_DIRECTORY = str(pathlib.Path(__file__).parent.parent)


def _fnCheckFileExists(sFullPath):
    """Assert the file exists and is non-empty."""
    assert os.path.isfile(sFullPath), f"File not found: {sFullPath}"
    assert os.path.getsize(sFullPath) > 0, f"File is empty: {sFullPath}"


def _fnCheckShape(daData, tExpectedShape, sFullPath):
    """Assert the data array shape matches the expected shape."""
    if tExpectedShape is not None:
        assert list(daData.shape) == tExpectedShape, (
            f"{sFullPath}: expected shape {tExpectedShape}, "
            f"got {list(daData.shape)}"
        )


def _fnCheckNanInf(daData, bCheckNaN, bCheckInf, sFullPath):
    """Assert no NaN or Inf values in numeric data."""
    if not np.issubdtype(daData.dtype, np.number):
        return
    if bCheckNaN:
        assert not np.any(np.isnan(daData)), (
            f"{sFullPath}: contains NaN values"
        )
    if bCheckInf:
        assert not np.any(np.isinf(daData)), (
            f"{sFullPath}: contains Inf values"
        )


def _fnCheckNpy(sFullPath, dictStandard):
    """Validate a numpy .npy file."""
    daData = np.load(sFullPath, allow_pickle=False)
    tShape = dictStandard.get("tExpectedShape")
    _fnCheckShape(daData, tShape, sFullPath)
    _fnCheckNanInf(
        daData, dictStandard.get("bCheckNaN", False),
        dictStandard.get("bCheckInf", False), sFullPath,
    )


def _fnCheckNpz(sFullPath, dictStandard):
    """Validate a numpy .npz archive."""
    archiveNpz = np.load(sFullPath, allow_pickle=False)
    assert len(archiveNpz.files) > 0, f"{sFullPath}: empty npz archive"
    for sKey in archiveNpz.files:
        daData = archiveNpz[sKey]
        if np.issubdtype(daData.dtype, np.number):
            _fnCheckNanInf(
                daData, dictStandard.get("bCheckNaN", False),
                dictStandard.get("bCheckInf", False), sFullPath,
            )


def _fnCheckCsv(sFullPath, dictStandard):
    """Validate a CSV file."""
    import csv
    with open(sFullPath, newline="", encoding="utf-8") as fileHandle:
        listRows = list(csv.DictReader(fileHandle))
    tShape = dictStandard.get("tExpectedShape")
    if tShape is not None and len(tShape) >= 1:
        assert len(listRows) == tShape[0], (
            f"{sFullPath}: expected {tShape[0]} rows, got {len(listRows)}"
        )
    if dictStandard.get("bCheckNaN", False):
        for dictRow in listRows:
            for sVal in dictRow.values():
                try:
                    fVal = float(sVal)
                    assert not np.isnan(fVal), (
                        f"{sFullPath}: contains NaN"
                    )
                    if dictStandard.get("bCheckInf", False):
                        assert not np.isinf(fVal), (
                            f"{sFullPath}: contains Inf"
                        )
                except ValueError:
                    pass


def _fnCheckJson(sFullPath, dictStandard):
    """Validate a JSON file."""
    with open(sFullPath, encoding="utf-8") as fileHandle:
        json.load(fileHandle)


def _fnCheckHdf5(sFullPath, dictStandard):
    """Validate an HDF5 file."""
    assert h5py is not None, "h5py is not installed"
    with h5py.File(sFullPath, "r") as fileHandle:
        assert len(fileHandle.keys()) > 0, f"{sFullPath}: empty HDF5 file"
        if dictStandard.get("bCheckNaN", False):
            def fnCheckDataset(sName, obj):
                if isinstance(obj, h5py.Dataset):
                    daData = np.array(obj)
                    if np.issubdtype(daData.dtype, np.number):
                        _fnCheckNanInf(
                            daData, True,
                            dictStandard.get("bCheckInf", False),
                            sFullPath,
                        )
            fileHandle.visititems(fnCheckDataset)


def _fnCheckWhitespace(sFullPath, dictStandard):
    """Validate a whitespace-delimited file."""
    with open(sFullPath, encoding="utf-8") as fileHandle:
        listRows = [
            s for s in fileHandle if s.strip()
            and not s.strip().startswith("#")
        ]
    tShape = dictStandard.get("tExpectedShape")
    if tShape is not None and len(tShape) >= 1:
        assert len(listRows) >= tShape[0], (
            f"{sFullPath}: expected >= {tShape[0]} rows"
        )
    if dictStandard.get("bCheckNaN", False):
        for sLine in listRows:
            for sToken in sLine.split():
                try:
                    fVal = float(sToken)
                    assert not np.isnan(fVal)
                    if dictStandard.get("bCheckInf", False):
                        assert not np.isinf(fVal)
                except ValueError:
                    pass


def _fnCheckKeyvalue(sFullPath, dictStandard):
    """Validate a key=value text file."""
    with open(sFullPath, encoding="utf-8") as fileHandle:
        listLines = [s for s in fileHandle if "=" in s]
    assert len(listLines) > 0, f"{sFullPath}: no key=value pairs"


def _fnCheckJsonl(sFullPath, dictStandard):
    """Validate a JSON Lines file."""
    import json as jsonMod
    with open(sFullPath, encoding="utf-8") as fileHandle:
        listRecords = [jsonMod.loads(s) for s in fileHandle if s.strip()]
    assert len(listRecords) > 0, f"{sFullPath}: empty JSONL"


def _fnCheckGenericText(sFullPath, dictStandard):
    """Validate a file with no dedicated checker by checking it is non-empty.

    Text must hold something besides whitespace. A file that is not
    UTF-8 text (an image, a binary table) has no structure this
    template can inspect, so it must hold at least one byte.
    """
    with open(sFullPath, "rb") as fileHandle:
        baContent = fileHandle.read()
    try:
        sContent = baContent.decode("utf-8")
    except UnicodeDecodeError:
        assert len(baContent) > 0, f"{sFullPath}: empty file"
        return
    assert len(sContent.strip()) > 0, f"{sFullPath}: empty file"


_DICT_INTEGRITY_CHECKERS = {
    "npy": _fnCheckNpy,
    "npz": _fnCheckNpz,
    "csv": _fnCheckCsv,
    "json": _fnCheckJson,
    "hdf5": _fnCheckHdf5,
    "whitespace": _fnCheckWhitespace,
    "keyvalue": _fnCheckKeyvalue,
    "jsonl": _fnCheckJsonl,
}


def _fnDispatchIntegrityCheck(sFullPath, dictStandard):
    """Load and check the file using the appropriate format checker."""
    sFormat = dictStandard.get("sFormat", "")
    fnChecker = _DICT_INTEGRITY_CHECKERS.get(
        sFormat, _fnCheckGenericText,
    )
    fnChecker(sFullPath, dictStandard)


if not _LIST_STANDARDS:
    def test_no_integrity_outputs():
        """Placeholder when no data files are present."""
        assert True
else:
    @pytest.mark.parametrize(
        "dictStandard",
        _LIST_STANDARDS,
        ids=[s["sFileName"] for s in _LIST_STANDARDS],
    )
    def test_integrity_check(dictStandard):
        """Validate structural integrity of a data file."""
        sFullPath = os.path.join(
            _STEP_DIRECTORY, dictStandard["sFileName"],
        )
        _fnCheckFileExists(sFullPath)
        _fnDispatchIntegrityCheck(sFullPath, dictStandard)
'''


# The formats whose names the qualitative template below reads back
# from the file itself, by the rule the introspection recorded them by.
# The generator asks names only of these: a name the generated test
# cannot find is a test that cannot pass.
T_QUALITATIVE_NAME_FORMATS = ("npz", "csv", "whitespace", "keyvalue", "jsonl")


_QUALITATIVE_TEST_TEMPLATE = '''"""Qualitative tests generated by vaibify."""

import json
import os
import pathlib

import pytest


def _fdictLoadQualitativeStandards():
    """Load the qualitative standards JSON file."""
    # The standards file carries the SAME step suffix as this test
    # file ("test_qualitative_<step>.py" pairs with
    # "qualitative_standards_<step>.json"), derived from __file__ so
    # one template serves suffixed and legacy fixed names alike.
    sSuffix = pathlib.Path(__file__).stem[len("test_qualitative"):]
    sJsonPath = str(
        pathlib.Path(__file__).parent
        / ("qualitative_standards" + sSuffix + ".json")
    )
    with open(sJsonPath, encoding="utf-8") as fileHandle:
        return json.load(fileHandle)


_DICT_STANDARDS = _fdictLoadQualitativeStandards()
_LIST_STANDARDS = _DICT_STANDARDS["listStandards"]
_STEP_DIRECTORY = str(pathlib.Path(__file__).parent.parent)


def _flistLoadKeyvalueKeys(sFullPath):
    """Load the keys of a file of ``key = value`` lines."""
    listKeys = []
    with open(sFullPath, encoding="utf-8", errors="replace") as fileHandle:
        for sLine in fileHandle:
            sStripped = sLine.strip()
            if sStripped.startswith("#") or "=" not in sStripped:
                continue
            sKey = sStripped.split("=", 1)[0].strip()
            if sKey:
                listKeys.append(sKey)
    return listKeys


def _flistLoadJsonLinesKeys(sFullPath):
    """Load the keys of the first record of a JSON-lines file."""
    with open(sFullPath, encoding="utf-8", errors="replace") as fileHandle:
        for sLine in fileHandle:
            if sLine.strip():
                jsonRecord = json.loads(sLine)
                if isinstance(jsonRecord, dict):
                    return list(jsonRecord.keys())
                return []
    return []


def _flistLoadHeaderTokens(sFullPath):
    """Load the tokens of the first line that is neither blank nor a comment."""
    with open(sFullPath, encoding="utf-8", errors="replace") as fileHandle:
        for sLine in fileHandle:
            sStripped = sLine.strip()
            if sStripped and not sStripped.startswith("#"):
                return sStripped.split()
    return []


def _flistLoadColumns(sFullPath, sFormat):
    """Load the names a file carries, by the rule that recorded them."""
    if sFormat == "npz":
        import numpy as np
        return list(np.load(sFullPath, allow_pickle=False).files)
    if sFormat in ("npy", "hdf5"):
        return []
    if sFormat == "csv":
        import csv
        with open(sFullPath, newline="", encoding="utf-8",
                  errors="replace") as fileHandle:
            reader = csv.DictReader(fileHandle)
            return list(reader.fieldnames or [])
    if sFormat == "keyvalue":
        return _flistLoadKeyvalueKeys(sFullPath)
    if sFormat == "jsonl":
        return _flistLoadJsonLinesKeys(sFullPath)
    return _flistLoadHeaderTokens(sFullPath)


def _flistKeysOfEveryRecord(listValues):
    """Return the keys every object in a JSON list carries."""
    listRecords = [item for item in listValues if isinstance(item, dict)]
    if not listRecords:
        return []
    return [
        sKey for sKey in listRecords[0]
        if all(sKey in dictRecord for dictRecord in listRecords)
    ]


def _flistLoadJsonKeys(sFullPath):
    """Load the keys a JSON file carries.

    An object's own keys; for a list of records, the keys every record
    carries, so a key that one record loses is a key not found. A file
    whose JSON is itself a string of JSON (written as
    json.dumps(json.dumps(...))) is decoded once more, as the
    quantitative tests' loader and the generator both do.
    """
    with open(sFullPath, encoding="utf-8") as fileHandle:
        jsonData = json.load(fileHandle)
    if isinstance(jsonData, str):
        try:
            jsonData = json.loads(jsonData)
        except ValueError:
            return []
    if isinstance(jsonData, list):
        return _flistKeysOfEveryRecord(jsonData)
    if isinstance(jsonData, dict):
        return list(jsonData.keys())
    return []


def _fnCheckExpectedColumns(sFullPath, sFormat, listExpected):
    """Assert all expected columns are present in the file."""
    if not listExpected:
        return
    listActual = _flistLoadColumns(sFullPath, sFormat)
    for sColumn in listExpected:
        assert sColumn in listActual, (
            f"{sFullPath}: missing column {sColumn!r}"
        )


def _fnCheckExpectedJsonKeys(sFullPath, listExpected):
    """Assert all expected JSON keys are present in the file."""
    if not listExpected:
        return
    listActual = _flistLoadJsonKeys(sFullPath)
    for sKey in listExpected:
        assert sKey in listActual, (
            f"{sFullPath}: missing JSON key {sKey!r}"
        )


if not _LIST_STANDARDS:
    def test_no_qualitative_outputs():
        """Placeholder when no qualitative checks are needed."""
        assert True
else:
    @pytest.mark.parametrize(
        "dictStandard",
        _LIST_STANDARDS,
        ids=[s["sFileName"] for s in _LIST_STANDARDS],
    )
    def test_qualitative_check(dictStandard):
        """Validate qualitative properties of a data file."""
        sFullPath = os.path.join(
            _STEP_DIRECTORY, dictStandard["sFileName"],
        )
        sFormat = dictStandard.get("sFormat", "")
        _fnCheckExpectedColumns(
            sFullPath, sFormat,
            dictStandard.get("listExpectedColumns", []),
        )
        _fnCheckExpectedJsonKeys(
            sFullPath,
            dictStandard.get("listExpectedJsonKeys", []),
        )
'''


def fsBuildIntegrityTestCode():
    """Return the deterministic integrity test file content."""
    return _fsEmbedTemplateHash(_INTEGRITY_TEST_TEMPLATE)


def fsBuildQualitativeTestCode():
    """Return the deterministic qualitative test file content."""
    return _fsEmbedTemplateHash(_QUALITATIVE_TEST_TEMPLATE)
