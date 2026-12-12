"""Generate this private leaf's Unicode15.1 source tables from pinned official data."""

import hashlib
import json
import pathlib
import sys

S_UNICODE_VERSION = "15.1.0"
S_EXPECTED_MANIFEST_SHA256 = "f5ed45f00da61868bf4e30ed70e09b14659531a85597aed3f8001bd9a37f9287"
DICT_EXPECTED_SHA256 = {
    "UnicodeData.txt": "2fc713e6a31a87c4850a37fe2caffa4218180fadb5de86b43a143ddb4581fb86",
    "SpecialCasing.txt": "55a477efd933a52cd27e6a9bf70265bb2d8814af31aab07767abc8eb421f27ef",
    "ReadMe.txt": "0d2da782ead4e85630d510f50808355e8c3355e670841d257dd1e6fbd40db9fa",
    "UCD.zip": "cb1c663d053926500cd501229736045752713a066bd75802098598b7a7056177",
    "LICENSE.txt": "e7a93b009565cfce55919a381437ac4db883e9da2126fa28b91d12732bc53d96",
}
SET_CONDITION_TOKENS = {
    "tr", "az", "lt", "Final_Sigma", "After_Soft_Dotted", "More_Above",
    "Before_Dot", "Not_Before_Dot", "After_I",
}


def fsReadPinnedFile(pathInput, sExpectedSha256):
    if pathInput.is_symlink() or not pathInput.is_file():
        raise ValueError(f"not a regular owned input: {pathInput.name}")
    baData = pathInput.read_bytes()
    if hashlib.sha256(baData).hexdigest() != sExpectedSha256:
        raise ValueError(f"input digest changed: {pathInput.name}")
    return baData.decode("utf-8")


def fiReadCodepoint(sHex, bAllowSurrogate=False):
    if not 4 <= len(sHex) <= 6 or any(sDigit not in "0123456789ABCDEF" for sDigit in sHex):
        raise ValueError(f"invalid hexadecimal codepoint: {sHex!r}")
    iCodepoint = int(sHex, 16)
    if iCodepoint > 0x10FFFF or (not bAllowSurrogate and 0xD800 <= iCodepoint <= 0xDFFF):
        raise ValueError(f"invalid Unicode mapping scalar: {sHex}")
    return iCodepoint


def ftParseUnicodeData(sText):
    dictUppercase, dictDecimal = {}, {}
    setCodepoints = set()
    iPrevious = -1
    iRangeStart = -1
    sRangeName = ""
    for iLineNumber, sLine in enumerate(sText.splitlines(), 1):
        listFields = sLine.split(";")
        if len(listFields) != 15:
            raise ValueError(f"UnicodeData field count at line{iLineNumber}")
        iCodepoint = fiReadCodepoint(listFields[0], True)
        if iCodepoint <= iPrevious or iCodepoint in setCodepoints:
            raise ValueError(f"UnicodeData duplicate/order at line{iLineNumber}")
        iPrevious = iCodepoint
        setCodepoints.add(iCodepoint)
        sName = listFields[1]
        if sName.endswith(", First>"):
            if iRangeStart >= 0 or any(listFields[iField] for iField in (6, 12, 13, 14)):
                raise ValueError(f"invalid UnicodeData range start at line{iLineNumber}")
            iRangeStart, sRangeName = iCodepoint, sName.removesuffix(", First>")
        elif sName.endswith(", Last>"):
            if iRangeStart < 0 or iCodepoint <= iRangeStart or sName.removesuffix(", Last>") != sRangeName:
                raise ValueError(f"invalid UnicodeData range end at line{iLineNumber}")
            if any(listFields[iField] for iField in (6, 12, 13, 14)):
                raise ValueError("cased/decimal ranges require an explicit parser revision")
            iRangeStart = -1
        elif iRangeStart >= 0:
            raise ValueError(f"unclosed UnicodeData range at line{iLineNumber}")
        for iField in (12, 13, 14):
            if listFields[iField]:
                iMapped = fiReadCodepoint(listFields[iField])
                if 0xD800 <= iCodepoint <= 0xDFFF:
                    raise ValueError("surrogate has a case mapping")
                if iField == 12:
                    dictUppercase[iCodepoint] = (iMapped,)
        if listFields[6]:
            if listFields[2] != "Nd" or listFields[6] not in "0123456789" or len(listFields[6]) != 1:
                raise ValueError(f"invalid decimal record at line{iLineNumber}")
            dictDecimal[iCodepoint] = int(listFields[6])
    if iRangeStart >= 0:
        raise ValueError("unterminated UnicodeData range")
    if not setCodepoints or not dictUppercase or len(dictDecimal) != 680:
        raise ValueError("unexpected Unicode15.1 data extent")
    return dictUppercase, dictDecimal, setCodepoints


def ftApplyUnconditionalSpecialCasing(sText, dictUppercase, setCodepoints):
    if not sText.startswith("# SpecialCasing-15.1.0.txt\n"):
        raise ValueError("wrong SpecialCasing version/header")
    setRecords = set()
    setUnconditional = set()
    iConditionalRecords = 0
    for iLineNumber, sRawLine in enumerate(sText.splitlines(), 1):
        sLine = sRawLine.split("#", 1)[0].strip()
        if not sLine:
            continue
        listFields = [sField.strip() for sField in sLine.split(";")]
        if len(listFields) == 6 and not listFields[-1]:
            listFields.pop()
        if len(listFields) != 5:
            raise ValueError(f"SpecialCasing field count at line{iLineNumber}")
        iCodepoint = fiReadCodepoint(listFields[0])
        if iCodepoint not in setCodepoints:
            raise ValueError("SpecialCasing source not present in UnicodeData")
        listMappings = [tuple(fiReadCodepoint(sHex) for sHex in sField.split()) for sField in listFields[1:4]]
        if any(iMapped not in setCodepoints for tMapping in listMappings for iMapped in tMapping):
            raise ValueError("SpecialCasing target not present in UnicodeData")
        tConditions = tuple(listFields[4].split())
        if set(tConditions) - SET_CONDITION_TOKENS:
            raise ValueError(f"unknown condition at line{iLineNumber}")
        tRecord = (iCodepoint, tConditions)
        if tRecord in setRecords:
            raise ValueError(f"duplicate SpecialCasing record at line{iLineNumber}")
        setRecords.add(tRecord)
        if tConditions:
            iConditionalRecords += 1
            continue
        if iCodepoint in setUnconditional or not 1 <= len(listMappings[2]) <= 3:
            raise ValueError("duplicate/invalid unconditional uppercase mapping")
        setUnconditional.add(iCodepoint)
        dictUppercase[iCodepoint] = listMappings[2]
    if not setUnconditional:
        raise ValueError("SpecialCasing has no unconditional records")
    return len(setUnconditional), iConditionalRecords


def flistReadDecimalZeroes(dictDecimal):
    listZeroes = sorted(iCodepoint for iCodepoint, iDigit in dictDecimal.items() if iDigit == 0)
    if len(listZeroes) != 68:
        raise ValueError("unexpected Unicode15.1 decimal block count")
    for iZero in listZeroes:
        if any(dictDecimal.get(iZero + iDigit) != iDigit for iDigit in range(10)):
            raise ValueError("decimal digits are not a complete contiguous zero-nine block")
    return listZeroes


def fsRenderRustTable(dictUppercase, listZeroes):
    listLines = [
        "// Generated by tools/generateUnicodeUppercase.py; do not hand-edit.",
        "// Unicode15.1 official UnicodeData + unconditional SpecialCasing.",
        "// Copyright (c) 1991-2026 Unicode, Inc. See unicodeData/LICENSE.txt.",
        "pub(super) const T_UNICODE_VERSION: (u8, u8, u8) = (15, 1, 0);",
        "pub(super) const IA_DECIMAL_ZEROES: &[u32] = &[",
    ]
    for iOffset in range(0, len(listZeroes), 8):
        listLines.append("    " + ", ".join(f"0x{iCodepoint:06X}" for iCodepoint in listZeroes[iOffset:iOffset + 8]) + ",")
    listLines.extend([
        "];", "", "pub(super) const LIST_UPPERCASE_MAPPINGS: &[(u32, &[u32])] = &[",
    ])
    for iCodepoint, tMapping in sorted(dictUppercase.items()):
        if not 1 <= len(tMapping) <= 3 or 0xD800 <= iCodepoint <= 0xDFFF:
            raise ValueError("invalid full uppercase mapping extent")
        if tMapping == (iCodepoint,):
            continue
        sMapping = ", ".join(f"0x{iMapped:06X}" for iMapped in tMapping)
        listLines.append(f"    (0x{iCodepoint:06X}, &[{sMapping}]),")
    listLines.append("];")
    return "\n".join(listLines) + "\n"


def fnMain():
    if sys.argv[1:] not in ([], ["--check"]):
        raise ValueError("only no arguments or --check is supported")
    pathRoot = pathlib.Path(__file__).resolve().parent.parent
    pathData = pathRoot / "unicodeData"
    sManifest = fsReadPinnedFile(pathData / "manifest.json", S_EXPECTED_MANIFEST_SHA256)
    dictManifest = json.loads(sManifest)
    if dictManifest["sUnicodeVersion"] != S_UNICODE_VERSION:
        raise ValueError("wrong manifest Unicode version")
    dictSources = {}
    for sName, sSha256 in DICT_EXPECTED_SHA256.items():
        if sName == "UCD.zip":
            pathArchive = pathData / sName
            if pathArchive.is_symlink() or hashlib.sha256(pathArchive.read_bytes()).hexdigest() != sSha256:
                raise ValueError("archive provenance digest changed")
        else:
            dictSources[sName] = fsReadPinnedFile(pathData / sName, sSha256)
    if "Version 15.1.0" not in dictSources["ReadMe.txt"] or not dictSources["LICENSE.txt"].startswith("UNICODE LICENSE V3\n"):
        raise ValueError("version/license evidence changed")
    dictUppercase, dictDecimal, setCodepoints = ftParseUnicodeData(dictSources["UnicodeData.txt"])
    iSpecial, iConditional = ftApplyUnconditionalSpecialCasing(dictSources["SpecialCasing.txt"], dictUppercase, setCodepoints)
    listZeroes = flistReadDecimalZeroes(dictDecimal)
    sOutput = fsRenderRustTable(dictUppercase, listZeroes)
    pathOutput = pathRoot / "src" / "unicodeUppercase.rs"
    if pathOutput.is_symlink() or pathOutput.parent.is_symlink():
        raise ValueError("generated source path is a symlink")
    dictReport = {
        "sState": "deterministic source-data generation only; no target function/compiler/test execution",
        "sUnicodeVersion": S_UNICODE_VERSION,
        "sGeneratorSha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
        "sManifestSha256": S_EXPECTED_MANIFEST_SHA256,
        "dictInputSha256": DICT_EXPECTED_SHA256,
        "sOutputSha256": hashlib.sha256(sOutput.encode("utf-8")).hexdigest(),
        "iUnicodeDataRecords": len(setCodepoints),
        "iUnconditionalSpecialCasingRecords": iSpecial,
        "iIgnoredConditionalRecords": iConditional,
        "iNonIdentityUppercaseMappings": sum(tMapping != (iCodepoint,) for iCodepoint, tMapping in dictUppercase.items()),
        "iDecimalCharacters": len(dictDecimal),
        "iDecimalZeroBlocks": len(listZeroes),
    }
    sReport = json.dumps(dictReport, indent=2, ensure_ascii=True) + "\n"
    pathReport = pathRoot / "unicodeData" / "generation.json"
    if sys.argv[1:]:
        if pathOutput.read_text() != sOutput or pathReport.read_text() != sReport:
            raise ValueError("generated bytes differ from deterministic source-data result")
    else:
        if pathOutput.exists() or pathReport.exists():
            raise ValueError("refusing to replace existing generated source; use --check")
        with pathOutput.open("x") as fileOutput:
            fileOutput.write(sOutput)
        pathOutput.chmod(0o600)
        with pathReport.open("x") as fileReport:
            fileReport.write(sReport)
        pathReport.chmod(0o600)
    print(sReport, end="")


if __name__ == "__main__":
    try:
        fnMain()
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as errorFailure:
        print(f"Unicode15.1 source generation refused: {errorFailure}", file=sys.stderr)
        sys.exit(1)
