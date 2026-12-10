"""Build-only, comment-preserving updates to a project's host vaibify.yml.

Supports three host-side helpers for turning container build warnings and
ad-hoc pip installs into reviewed edits of ``vaibify.yml``:

- Comparing installed Python distributions in a running container against
  the build-time baseline ``/etc/vaibify/image-packages.txt`` (three-state:
  an older image with no baseline reports ``noBaseline``, never zero added).
- Slicing and credential-redacting the container startup log tail.
- Validating, diffing, and atomically applying build-only patches
  (``pythonPackages``, ``systemPackages``, and existing repositories'
  ``installMethod`` or ``branch``) without disturbing hand-written YAML
  comments or key ordering.
"""

__all__ = [
    "S_PACKAGE_STATE_MEASURED",
    "S_PACKAGE_STATE_NO_BASELINE",
    "S_PACKAGE_STATE_NOT_RUNNING",
    "S_PACKAGE_STATE_TIMEOUT",
    "S_PACKAGE_STATE_UNREADABLE",
    "SET_ALLOWED_REPOSITORY_FIELDS",
    "fbIsSafePythonPackageSpecification",
    "fbIsSafeSystemPackageName",
    "fdictApplyBuildConfigPatch",
    "fdictComputeAdHocPackages",
    "fdictPlanBuildConfigPatch",
    "fdictSliceStartupLogs",
    "flistAppendYamlListItems",
    "flistMatchImportedPackages",
    "flistUpdateRepositoryField",
]

import difflib
import os
import re
import stat
import tempfile

import yaml

from vaibify.config import projectConfig
from vaibify.reproducibility.credentialRedactor import fsRedactCredentials
from vaibify.reproducibility.declaredPackages import flistParseRequirementNames

from .dependencyScan import DICT_MODULE_TO_DISTRIBUTION

S_PACKAGE_STATE_MEASURED = "measured"
S_PACKAGE_STATE_NO_BASELINE = "noBaseline"
S_PACKAGE_STATE_NOT_RUNNING = "notRunning"
S_PACKAGE_STATE_TIMEOUT = "timeout"
S_PACKAGE_STATE_UNREADABLE = "unreadable"

SET_ALLOWED_REPOSITORY_FIELDS = frozenset({"installMethod", "branch"})

_I_MAX_PACKAGE_LENGTH = 128
_I_MAX_PATCH_ITEMS = 200
_I_LOG_CONTEXT_BEFORE = 5
_I_LOG_CONTEXT_AFTER = 25

_REGEX_PYTHON_SPECIFICATION = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*"
    r"(?:\[[A-Za-z0-9._,-]+\])?"
    r"(?:(?:===|==|!=|<=|>=|~=|<|>)[A-Za-z0-9._*+!-]+"
    r"(?:,(?:===|==|!=|<=|>=|~=|<|>)[A-Za-z0-9._*+!-]+)*)?$"
)
_REGEX_PYTHON_BASE_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")
_REGEX_SYSTEM_PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,127}$")
_REGEX_LIST_ITEM = re.compile(r"^([ \t]*)-[ \t]+(.*)$")
_REGEX_EMPTY_LIST_ITEM = re.compile(r"^([ \t]*)-[ \t]*$")
_REGEX_MAPPING_ENTRY = re.compile(r"^([A-Za-z0-9_]+)[ \t]*:[ \t]*(.*)$")
_REGEX_BODY_MAPPING_ENTRY = re.compile(
    r"^([ \t]+)([A-Za-z0-9_]+)[ \t]*:[ \t]*(.*)$"
)
_REGEX_DASH_MAPPING_ENTRY = re.compile(
    r"^([ \t]*-[ \t]+)([A-Za-z0-9_]+)[ \t]*:[ \t]*(.*)$"
)


def _fsNormalizePythonName(sName):
    """Return lowercase hyphen-folded Python distribution name."""
    return sName.strip().lower().replace("_", "-")


def _fsExtractPythonBaseName(sSpecification):
    """Return normalized distribution name from a validated PEP 508 spec."""
    matchName = _REGEX_PYTHON_BASE_NAME.match(sSpecification.strip())
    if not matchName:
        return ""
    return _fsNormalizePythonName(matchName.group(1))


def fbIsSafePythonPackageSpecification(sSpecification):
    """True when sSpecification is a safe PyPI name plus optional bounds."""
    if not isinstance(sSpecification, str):
        return False
    sTrimmed = sSpecification.strip()
    if not sTrimmed or len(sTrimmed) > _I_MAX_PACKAGE_LENGTH:
        return False
    return bool(_REGEX_PYTHON_SPECIFICATION.match(sTrimmed))


def fbIsSafeSystemPackageName(sPackageName):
    """True when sPackageName matches Debian package naming syntax."""
    if not isinstance(sPackageName, str):
        return False
    sTrimmed = sPackageName.strip()
    if not sTrimmed or len(sTrimmed) > _I_MAX_PACKAGE_LENGTH:
        return False
    return bool(_REGEX_SYSTEM_PACKAGE.match(sTrimmed))


def fdictComputeAdHocPackages(dictSnapshot, listDeclaredPackages=()):
    """Split newly installed packages since image build into top-level/transitive."""
    if not isinstance(dictSnapshot, dict) or not dictSnapshot.get("bHasBaseline"):
        return {
            "sState": S_PACKAGE_STATE_NO_BASELINE,
            "listTopLevel": [],
            "listTransitive": [],
            "sReason": (
                "This image predates the build-time package baseline "
                "(/etc/vaibify/image-packages.txt)."
            ),
        }
    setBaseline = {
        _fsNormalizePythonName(sName)
        for sName in (dictSnapshot.get("listBaseline") or [])
        if isinstance(sName, str) and sName.strip()
    }
    setDeclared = set(
        flistParseRequirementNames("\n".join(listDeclaredPackages or ()))
    )
    dictAdded = {}
    for dictDistribution in dictSnapshot.get("listDistributions") or []:
        if not isinstance(dictDistribution, dict):
            continue
        sName = _fsNormalizePythonName(str(dictDistribution.get("sName") or ""))
        if not sName or dictDistribution.get("bEditable"):
            continue
        if sName in setBaseline or sName in setDeclared:
            continue
        listRequires = [
            _fsNormalizePythonName(str(sRequired))
            for sRequired in (dictDistribution.get("listRequires") or [])
            if str(sRequired).strip()
        ]
        dictAdded[sName] = listRequires
    setRequiredByAdded = set()
    for sOwner, listRequires in dictAdded.items():
        for sRequired in listRequires:
            if sRequired != sOwner and sRequired in dictAdded:
                setRequiredByAdded.add(sRequired)
    listTopLevel = sorted(
        sName for sName in dictAdded if sName not in setRequiredByAdded
    )
    listTransitive = sorted(setRequiredByAdded)
    return {
        "sState": S_PACKAGE_STATE_MEASURED,
        "listTopLevel": listTopLevel,
        "listTransitive": listTransitive,
        "sReason": "",
    }


def flistMatchImportedPackages(listCandidatePackages, dictImportSnapshot):
    """Return subset of candidate package names imported by repository scripts."""
    if not listCandidatePackages or not isinstance(dictImportSnapshot, dict):
        return []
    setOwn = {
        str(sName) for sName in (dictImportSnapshot.get("listOwn") or [])
    }
    setImportedDistributions = set()
    for sModule in dictImportSnapshot.get("listModules") or []:
        sModuleName = str(sModule or "").strip()
        if not sModuleName or sModuleName in setOwn:
            continue
        sMapped = DICT_MODULE_TO_DISTRIBUTION.get(sModuleName, sModuleName)
        setImportedDistributions.add(_fsNormalizePythonName(sMapped))
    listMatched = []
    for sCandidate in listCandidatePackages:
        sNormalized = _fsNormalizePythonName(str(sCandidate or ""))
        if sNormalized in setImportedDistributions and sNormalized not in listMatched:
            listMatched.append(sNormalized)
    return listMatched


def _flistMergeIndexSpans(listSpans):
    """Merge sorted overlapping or adjacent inclusive (iStart, iEnd) spans."""
    listMerged = []
    for iStart, iEnd in listSpans:
        if listMerged and iStart <= listMerged[-1][1] + 1:
            listMerged[-1] = (listMerged[-1][0], max(listMerged[-1][1], iEnd))
        else:
            listMerged.append((iStart, iEnd))
    return listMerged


def fdictSliceStartupLogs(sRawLog, sSubject="", iMaxLines=200):
    """Redact credentials and optionally focus log lines around sSubject."""
    sRedacted = fsRedactCredentials(str(sRawLog or ""))
    listAllLines = sRedacted.splitlines()
    sCleanSubject = str(sSubject or "").strip()
    bFiltered = False
    listSelected = listAllLines
    if sCleanSubject:
        listHits = [
            iIndex for iIndex, sLine in enumerate(listAllLines)
            if sCleanSubject in sLine
        ]
        if listHits:
            bFiltered = True
            iLast = len(listAllLines) - 1
            listSpans = _flistMergeIndexSpans([
                (
                    max(0, iHit - _I_LOG_CONTEXT_BEFORE),
                    min(iLast, iHit + _I_LOG_CONTEXT_AFTER),
                )
                for iHit in listHits
            ])
            listSelected = []
            for iSpanIndex, (iStart, iEnd) in enumerate(listSpans):
                if iSpanIndex > 0:
                    listSelected.append("...")
                listSelected.extend(listAllLines[iStart:iEnd + 1])
    iLimit = max(1, int(iMaxLines))
    bTruncated = len(listSelected) > iLimit
    if bTruncated:
        listSelected = listSelected[-iLimit:]
    return {
        "sState": "available",
        "sSubject": sCleanSubject,
        "bFiltered": bFiltered,
        "bTruncated": bTruncated,
        "iLineCount": len(listSelected),
        "sLog": "\n".join(listSelected),
    }


def _fsStripYamlInlineComment(sValue):
    """Return the portion of a YAML value before an unquoted '#' comment."""
    bInSingle = False
    bInDouble = False
    for iIndex, sCharacter in enumerate(sValue):
        if sCharacter == "'" and not bInDouble:
            bInSingle = not bInSingle
        elif sCharacter == '"' and not bInSingle:
            bInDouble = not bInDouble
        elif sCharacter == "#" and not bInSingle and not bInDouble:
            if iIndex == 0 or sValue[iIndex - 1] in (" ", "\t"):
                return sValue[:iIndex].strip()
    return sValue.strip()


def _fsFormatYamlScalar(sValue):
    """Format sValue as plain YAML scalar, or double-quoted when needed."""
    try:
        jsonParsed = yaml.safe_load(sValue)
    except yaml.YAMLError:
        jsonParsed = None
    if isinstance(jsonParsed, str) and jsonParsed == sValue:
        return sValue
    sEscaped = sValue.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{sEscaped}"'


def _fiFindTopLevelKeyLine(listLines, sKey):
    """Return the 0-based index of top-level ``sKey:`` or -1 if absent."""
    sPrefix = f"{sKey}:"
    for iIndex, sLine in enumerate(listLines):
        if sLine.startswith((" ", "\t", "#")):
            continue
        if sLine.startswith(sPrefix):
            return iIndex
    return -1


def _fnEnsureTrailingNewline(listLines, iIndex):
    """Append a newline to listLines[iIndex] when it is missing one."""
    if 0 <= iIndex < len(listLines) and not listLines[iIndex].endswith("\n"):
        listLines[iIndex] = listLines[iIndex] + "\n"


def _ftScanBlockListExtent(listLines, iKeyIndex):
    """Return ``(iLastItemIndex, sItemIndent)`` for a top-level block list."""
    iLastItem = iKeyIndex
    sItemIndent = None
    iCursor = iKeyIndex + 1
    while iCursor < len(listLines):
        sLine = listLines[iCursor]
        sStripped = sLine.strip()
        if not sStripped or sStripped.startswith("#"):
            iCursor += 1
            continue
        matchItem = (
            _REGEX_LIST_ITEM.match(sLine)
            or _REGEX_EMPTY_LIST_ITEM.match(sLine)
        )
        if matchItem:
            sIndent = matchItem.group(1)
            if sItemIndent is None:
                sItemIndent = sIndent
            if len(sIndent) < len(sItemIndent):
                break
            iLastItem = iCursor
            iCursor += 1
            continue
        iLeading = len(sLine) - len(sLine.lstrip(" \t"))
        if sItemIndent is not None and iLeading > len(sItemIndent):
            iLastItem = iCursor
            iCursor += 1
            continue
        break
    return iLastItem, ("" if sItemIndent is None else sItemIndent)


def flistAppendYamlListItems(listLines, sKey, listItems):
    """Return updated lines with listItems appended to top-level YAML list sKey.

    Preserves comments, ordering, and existing block-list indentation
    (both unindented ``- item`` and indented ``  - item``). Raises
    ``ValueError`` when ``sKey`` holds a non-empty inline list or scalar.
    """
    listResult = list(listLines)
    if not listItems:
        return listResult
    iKeyIndex = _fiFindTopLevelKeyLine(listResult, sKey)
    if iKeyIndex < 0:
        if listResult:
            _fnEnsureTrailingNewline(listResult, len(listResult) - 1)
        listResult.append(f"{sKey}:\n")
        for sItem in listItems:
            listResult.append(f"- {_fsFormatYamlScalar(sItem)}\n")
        return listResult
    sAfterColon = _fsStripYamlInlineComment(listResult[iKeyIndex].split(":", 1)[1])
    if sAfterColon not in ("", "[]"):
        raise ValueError(
            f"{sKey} in vaibify.yml is not a list vaibify can extend; "
            "edit it by hand"
        )
    if sAfterColon == "[]":
        listResult[iKeyIndex] = f"{sKey}:\n"
    iLastItem, sItemIndent = _ftScanBlockListExtent(listResult, iKeyIndex)
    _fnEnsureTrailingNewline(listResult, iLastItem)
    listRendered = [
        f"{sItemIndent}- {_fsFormatYamlScalar(sItem)}\n"
        for sItem in listItems
    ]
    listResult[iLastItem + 1:iLastItem + 1] = listRendered
    return listResult


def _fsParseScalarName(sRawValue):
    """Parse a YAML scalar value on a repository ``name:`` line."""
    sClean = _fsStripYamlInlineComment(sRawValue)
    if not sClean:
        return ""
    try:
        jsonParsed = yaml.safe_load(sClean)
    except yaml.YAMLError:
        return sClean
    return jsonParsed if isinstance(jsonParsed, str) else ""


def _flistSegmentRepositoryItems(listLines, iKeyIndex):
    """Return descriptors for each YAML block item inside ``repositories:``."""
    listItems = []
    sDashIndent = None
    dictCurrent = None
    iCursor = iKeyIndex + 1
    while iCursor < len(listLines):
        sLine = listLines[iCursor]
        sStripped = sLine.strip()
        if not sStripped or sStripped.startswith("#"):
            iCursor += 1
            continue
        matchDash = (
            _REGEX_LIST_ITEM.match(sLine)
            or _REGEX_EMPTY_LIST_ITEM.match(sLine)
        )
        if matchDash and (sDashIndent is None or matchDash.group(1) == sDashIndent):
            sDashIndent = matchDash.group(1)
            dictCurrent = {
                "iStart": iCursor,
                "iLastContent": iCursor,
                "sDashIndent": sDashIndent,
                "sFieldIndent": sDashIndent + "  ",
                "bSawBodyIndent": False,
                "sName": "",
                "dictFieldLines": {},
            }
            matchInline = _REGEX_DASH_MAPPING_ENTRY.match(sLine)
            if matchInline:
                sDashPrefix, sField, sRaw = matchInline.groups()
                dictCurrent["sFieldIndent"] = " " * len(sDashPrefix)
                dictCurrent["dictFieldLines"][sField] = (iCursor, sDashPrefix)
                if sField == "name":
                    dictCurrent["sName"] = _fsParseScalarName(sRaw)
            listItems.append(dictCurrent)
            iCursor += 1
            continue
        iLeading = len(sLine) - len(sLine.lstrip(" \t"))
        if dictCurrent is None or iLeading <= len(sDashIndent):
            break
        dictCurrent["iLastContent"] = iCursor
        matchBody = _REGEX_BODY_MAPPING_ENTRY.match(sLine)
        if matchBody:
            sIndent, sField, sRaw = matchBody.groups()
            if not dictCurrent["bSawBodyIndent"]:
                dictCurrent["sFieldIndent"] = sIndent
                dictCurrent["bSawBodyIndent"] = True
            if sIndent == dictCurrent["sFieldIndent"]:
                dictCurrent["dictFieldLines"][sField] = (iCursor, sIndent)
                if sField == "name":
                    dictCurrent["sName"] = _fsParseScalarName(sRaw)
        iCursor += 1
    return listItems


def flistUpdateRepositoryField(listLines, sRepositoryName, sFieldKey, sNewValue):
    """Update or insert ``sFieldKey`` on one existing ``repositories:`` item."""
    if sFieldKey not in SET_ALLOWED_REPOSITORY_FIELDS:
        raise ValueError(f"Repository field '{sFieldKey}' cannot be patched here")
    listResult = list(listLines)
    iKeyIndex = _fiFindTopLevelKeyLine(listResult, "repositories")
    if iKeyIndex < 0:
        raise ValueError(
            f"Repository '{sRepositoryName}' was not found in vaibify.yml"
        )
    sAfterColon = _fsStripYamlInlineComment(listResult[iKeyIndex].split(":", 1)[1])
    if sAfterColon != "":
        raise ValueError(
            "repositories in vaibify.yml is not a block list vaibify can "
            "update; edit it by hand"
        )
    listItems = _flistSegmentRepositoryItems(listResult, iKeyIndex)
    listMatches = [
        dictItem for dictItem in listItems
        if dictItem["sName"] == sRepositoryName
    ]
    if not listMatches:
        raise ValueError(
            f"Repository '{sRepositoryName}' was not found in vaibify.yml"
        )
    if len(listMatches) > 1:
        raise ValueError(
            f"Repository '{sRepositoryName}' appears more than once in "
            "vaibify.yml; edit it by hand"
        )
    dictTarget = listMatches[0]
    sRendered = _fsFormatYamlScalar(sNewValue)
    if sFieldKey in dictTarget["dictFieldLines"]:
        iFieldLine, sPrefix = dictTarget["dictFieldLines"][sFieldKey]
        listResult[iFieldLine] = f"{sPrefix}{sFieldKey}: {sRendered}\n"
    else:
        iInsertAfter = dictTarget["iLastContent"]
        _fnEnsureTrailingNewline(listResult, iInsertAfter)
        sIndent = dictTarget["sFieldIndent"]
        listResult.insert(iInsertAfter + 1, f"{sIndent}{sFieldKey}: {sRendered}\n")
    return listResult


def _fnValidateAndCollectPythonPackages(
    listRequested, listExisting, listToAdd, listSkipped,
):
    """Validate and deduplicate requested Python package specifications."""
    setSeen = set(flistParseRequirementNames("\n".join(listExisting or ())))
    for sRaw in listRequested:
        if not fbIsSafePythonPackageSpecification(sRaw):
            raise ValueError(f"Invalid Python package specification: {sRaw!r}")
        sTrimmed = sRaw.strip()
        sNormalized = _fsExtractPythonBaseName(sTrimmed)
        if sNormalized in setSeen:
            listSkipped.append(sTrimmed)
            continue
        setSeen.add(sNormalized)
        listToAdd.append(sTrimmed)


def _fnValidateAndCollectSystemPackages(
    listRequested, listExisting, listToAdd, listSkipped,
):
    """Validate and deduplicate requested apt system package names."""
    setSeen = {
        str(sName).strip().lower()
        for sName in (listExisting or ())
        if str(sName).strip()
    }
    for sRaw in listRequested:
        if not fbIsSafeSystemPackageName(sRaw):
            raise ValueError(f"Invalid system package name: {sRaw!r}")
        sTrimmed = sRaw.strip()
        sLower = sTrimmed.lower()
        if sLower in setSeen:
            listSkipped.append(sTrimmed)
            continue
        setSeen.add(sLower)
        listToAdd.append(sTrimmed)


def _flistValidateRepositoryUpdates(listRequested, listExistingRepositories):
    """Validate requested repository field edits against existing entries."""
    dictByName = {
        str(dictEntry.get("name") or ""): dictEntry
        for dictEntry in (listExistingRepositories or ())
        if isinstance(dictEntry, dict)
    }
    listValidated = []
    for dictUpdate in listRequested:
        sName = str(dictUpdate.get("sName") or "").strip()
        if not sName or sName not in dictByName:
            raise ValueError(
                f"Repository '{sName}' was not found in vaibify.yml"
            )
        dictCurrent = dictByName[sName]
        sMethod = dictUpdate.get("sInstallMethod")
        sBranch = dictUpdate.get("sBranch")
        if sMethod is None and sBranch is None:
            raise ValueError(
                f"Repository update for '{sName}' must set sInstallMethod "
                "or sBranch"
            )
        if sMethod is not None:
            sMethodClean = str(sMethod).strip()
            if sMethodClean not in projectConfig._SET_VALID_INSTALL_METHODS:
                raise ValueError(
                    f"Invalid installMethod '{sMethodClean}' for '{sName}'"
                )
            sCurrentMethod = str(
                dictCurrent.get("installMethod") or "pip_editable"
            )
            if sCurrentMethod != sMethodClean:
                listValidated.append((sName, "installMethod", sMethodClean))
        if sBranch is not None:
            sBranchClean = str(sBranch).strip()
            if not sBranchClean or not projectConfig._fbIsSafeGitRef(sBranchClean):
                raise ValueError(
                    f"Invalid branch '{sBranchClean}' for '{sName}'"
                )
            sCurrentBranch = str(dictCurrent.get("branch") or "")
            if sCurrentBranch != sBranchClean:
                listValidated.append((sName, "branch", sBranchClean))
    return listValidated


def _fnValidateRenderedYamlText(sCandidateText):
    """Ensure the rendered YAML text parses and passes ProjectConfig rules."""
    dictParsed = yaml.safe_load(sCandidateText)
    if not isinstance(dictParsed, dict):
        raise ValueError("Patched vaibify.yml did not parse as a mapping")
    if not projectConfig.fbValidateConfig(dictParsed):
        raise ValueError("Patched vaibify.yml failed configuration validation")
    projectConfig.fconfigFromYamlDict(dictParsed)


def fdictPlanBuildConfigPatch(
    sConfigurationPath,
    listAddPythonPackages=(),
    listAddSystemPackages=(),
    listRepositoryUpdates=(),
):
    """Return a validated in-memory patch plan and unified diff without writing."""
    iTotalRequested = (
        len(listAddPythonPackages)
        + len(listAddSystemPackages)
        + len(listRepositoryUpdates)
    )
    if iTotalRequested > _I_MAX_PATCH_ITEMS:
        raise ValueError(
            f"Patch exceeds maximum of {_I_MAX_PATCH_ITEMS} items"
        )
    configCurrent = projectConfig.fconfigLoadFromFile(sConfigurationPath)
    with open(sConfigurationPath, "r", encoding="utf-8") as fileHandle:
        listOriginalLines = fileHandle.readlines()
    listAddedPython = []
    listAddedSystem = []
    listSkipped = []
    _fnValidateAndCollectPythonPackages(
        listAddPythonPackages, configCurrent.listPythonPackages,
        listAddedPython, listSkipped,
    )
    _fnValidateAndCollectSystemPackages(
        listAddSystemPackages, configCurrent.listSystemPackages,
        listAddedSystem, listSkipped,
    )
    listRepoEdits = _flistValidateRepositoryUpdates(
        listRepositoryUpdates, configCurrent.listRepositories,
    )
    listUpdatedLines = flistAppendYamlListItems(
        listOriginalLines, "pythonPackages", listAddedPython,
    )
    listUpdatedLines = flistAppendYamlListItems(
        listUpdatedLines, "systemPackages", listAddedSystem,
    )
    listAppliedRepoUpdates = []
    for sRepoName, sFieldKey, sNewValue in listRepoEdits:
        listUpdatedLines = flistUpdateRepositoryField(
            listUpdatedLines, sRepoName, sFieldKey, sNewValue,
        )
        listAppliedRepoUpdates.append({
            "sName": sRepoName,
            "sField": sFieldKey,
            "sValue": sNewValue,
        })
    sOriginalText = "".join(listOriginalLines)
    sCandidateText = "".join(listUpdatedLines)
    bChanged = sCandidateText != sOriginalText
    if bChanged:
        _fnValidateRenderedYamlText(sCandidateText)
    sDiff = "".join(difflib.unified_diff(
        listOriginalLines, listUpdatedLines,
        fromfile="vaibify.yml (current)",
        tofile="vaibify.yml (proposed)",
    ))
    return {
        "bChanged": bChanged,
        "bRebuildRequired": bChanged,
        "sDiff": sDiff,
        "sCandidateText": sCandidateText,
        "listAddedPythonPackages": listAddedPython,
        "listAddedSystemPackages": listAddedSystem,
        "listAppliedRepositoryUpdates": listAppliedRepoUpdates,
        "listSkippedAlreadyPresent": listSkipped,
    }


def _fnWriteAtomicallyValidated(sConfigurationPath, sCandidateText):
    """Write candidate YAML beside sConfigurationPath, validate, then replace."""
    sDirectory = os.path.dirname(os.path.abspath(sConfigurationPath))
    iMode = stat.S_IMODE(os.stat(sConfigurationPath).st_mode)
    iFileDescriptor, sTemporaryPath = tempfile.mkstemp(
        prefix=".vaibify-yml-", suffix=".tmp", dir=sDirectory,
    )
    try:
        with os.fdopen(iFileDescriptor, "w", encoding="utf-8") as fileTemp:
            fileTemp.write(sCandidateText)
        os.chmod(sTemporaryPath, iMode)
        projectConfig.fconfigLoadFromFile(sTemporaryPath)
        os.replace(sTemporaryPath, sConfigurationPath)
    except Exception:
        if os.path.exists(sTemporaryPath):
            try:
                os.unlink(sTemporaryPath)
            except OSError:
                pass
        raise


def fdictApplyBuildConfigPatch(
    sConfigurationPath,
    listAddPythonPackages=(),
    listAddSystemPackages=(),
    listRepositoryUpdates=(),
    bDryRun=False,
):
    """Plan and (unless bDryRun) atomically apply a build-only vaibify.yml edit."""
    dictPlan = fdictPlanBuildConfigPatch(
        sConfigurationPath,
        listAddPythonPackages=listAddPythonPackages,
        listAddSystemPackages=listAddSystemPackages,
        listRepositoryUpdates=listRepositoryUpdates,
    )
    bApplied = False
    if dictPlan["bChanged"] and not bDryRun:
        _fnWriteAtomicallyValidated(
            sConfigurationPath, dictPlan["sCandidateText"],
        )
        bApplied = True
    return {
        "bApplied": bApplied,
        "bChanged": dictPlan["bChanged"],
        "bRebuildRequired": dictPlan["bRebuildRequired"],
        "sDiff": dictPlan["sDiff"],
        "listAddedPythonPackages": dictPlan["listAddedPythonPackages"],
        "listAddedSystemPackages": dictPlan["listAddedSystemPackages"],
        "listAppliedRepositoryUpdates": dictPlan["listAppliedRepositoryUpdates"],
        "listSkippedAlreadyPresent": dictPlan["listSkippedAlreadyPresent"],
    }
