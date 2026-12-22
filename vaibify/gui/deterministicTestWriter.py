"""What the deterministic generator writes for each test tier, and when it may.

Every requested tier is PLANNED before anything is written: its test
file, its standards, and whether it applies at all. Three answers are
possible, and each is a claim the dashboard will show:

* the tier applies -- its standards and stamped test file are written;
* the tier is N/A -- every declared output loaded and was analyzed and
  none holds anything of the tier's kind; nothing is written, and
  vaibify's own unedited files from an earlier generation are named
  for removal (ruling R3, R5);
* the answer is unknown -- an output could not be read; the tier is a
  named error, never N/A and never a placeholder test that passes.

Then every file a plan would replace or remove is checked for a
researcher's edits (the test file by its body hash, the standards by
their digest), and a single pending confirmation touches nothing.

A plan can also RELEASE a file: the step declares a test or standards
file under another name (hand-written, or an older vaibify's unsuffixed
one) that the regenerated category will no longer run. Vaibify's own
unedited file, proved the same two ways, is replaced and removed; any
other asks first, as an overwrite does, and stays on disk if the
researcher confirms. Every released file is named in the answer
(ruling D6, 2026-12-17). A plan that failed releases nothing, because
its category keeps its declaration -- unless the researcher's consented
model will write that category instead (the quantitative fallback in
``llmTestGeneration``), in which case its files are checked here too,
before anything at all is written. The model lanes put their own
targets through this same guard.

Every generator helper is looked up on the ``testGenerator`` module at
call time, as ``llmTestGeneration`` does, so a patch of a
``testGenerator`` name applies here too.
"""

import posixpath

from . import testGenerator as moduleGenerator


__all__ = [
    "fdictWriteAllDeterministicTests",
]


def _fbEveryOutputWasAnalyzed(listdictReports):
    """Return True when every declared output loaded and was analyzed.

    Only then can "nothing of this kind was found" mean the category is
    inapplicable; an unloadable or unsupported output means the answer
    is unknown, which is never N/A.
    """
    return all(
        dictReport.get("bLoadable") and not dictReport.get("sError")
        for dictReport in listdictReports
    )


def _fsIntegrityNotApplicableReason(listdictReports, dictStandards):
    """Return why integrity is N/A, or ""; raise on a contradiction."""
    if dictStandards["listStandards"]:
        return ""
    if not listdictReports:
        return "This step declares no output data files to check."
    raise RuntimeError(
        "Integrity standards came out empty although the step's outputs "
        "exist; an existing output always yields existence and size "
        "checks."
    )


def _fsQualitativeNotApplicableReason(listdictReports, dictStandards):
    """Return why qualitative checks are N/A, or "" when they apply."""
    if dictStandards["listStandards"]:
        return ""
    if not listdictReports:
        return "This step declares no output data files to check."
    if not _fbEveryOutputWasAnalyzed(listdictReports):
        return ""
    return (
        "The outputs have no column names or JSON keys to check."
    )


def _fsQuantitativeNotApplicableReason(listdictReports):
    """Return why quantitative checks are N/A, or "" when they apply."""
    if not listdictReports:
        return "This step declares no output data files to check."
    if not _fbEveryOutputWasAnalyzed(listdictReports):
        return ""
    if any(dictReport.get("listBenchmarks") for dictReport in listdictReports):
        return ""
    return "The outputs hold no numeric values to compare."


def _fsQualitativeUnknownReason(listdictReports, dictStandards):
    """Return why qualitative checks could not be derived, or "".

    No column names or keys were found, but an output could not be read
    -- so whether it has any is unknown. That is an error to report,
    never N/A, and never a placeholder test that passes.
    """
    if dictStandards["listStandards"] or not listdictReports:
        return ""
    if _fbEveryOutputWasAnalyzed(listdictReports):
        return ""
    listUnread = [
        f"{dictReport.get('sFileName', '')}: "
        f"{dictReport.get('sError') or 'could not be loaded'}"
        for dictReport in listdictReports
        if not dictReport.get("bLoadable") or dictReport.get("sError")
    ]
    return (
        "Qualitative checks could not be derived because these outputs "
        "could not be read: " + "; ".join(listUnread) + "."
    )


def _fdictPlanIntegrity(listdictReports, sDirectory):
    dictStandards = moduleGenerator._fdictBuildIntegrityStandards(
        listdictReports,
    )
    dictStandards.setdefault(
        "sGenerator", moduleGenerator.S_GENERATOR_DETERMINISTIC,
    )
    return {
        "sKey": "dictIntegrity",
        "sTestPath": moduleGenerator.fsIntegrityTestPath(sDirectory),
        "sTestCode": moduleGenerator.fsBuildIntegrityTestCode(),
        "sStandardsPath": moduleGenerator.fsIntegrityStandardsPath(
            sDirectory,
        ),
        "dictStandards": dictStandards,
        "sNotApplicableReason": _fsIntegrityNotApplicableReason(
            listdictReports, dictStandards,
        ),
        "bRecordsStandardsPath": False,
    }


def _fdictPlanQualitative(listdictReports, sDirectory):
    dictStandards = moduleGenerator._fdictBuildQualitativeStandards(
        listdictReports,
    )
    dictStandards.setdefault(
        "sGenerator", moduleGenerator.S_GENERATOR_DETERMINISTIC,
    )
    return {
        "sError": _fsQualitativeUnknownReason(
            listdictReports, dictStandards,
        ),
        "sKey": "dictQualitative",
        "sTestPath": moduleGenerator.fsQualitativeTestPath(sDirectory),
        "sTestCode": moduleGenerator.fsBuildQualitativeTestCode(),
        "sStandardsPath": moduleGenerator.fsQualitativeStandardsPath(
            sDirectory,
        ),
        "dictStandards": dictStandards,
        "sNotApplicableReason": _fsQualitativeNotApplicableReason(
            listdictReports, dictStandards,
        ),
        "bRecordsStandardsPath": False,
    }


def _fsQuantitativeUnknownReason(sClassification, dictStandards):
    """Return why no quantitative standards could be derived, or "".

    No output could be read, so there is nothing to compare -- and that
    is unknown, never N/A. It used to write an empty standards file
    whose test skipped, which a run recorded as a pass. The researcher's
    route may still hand it to a consented model; the classification
    rides along so it can.
    """
    if sClassification != "unintrospectable":
        return ""
    return (
        "No quantitative standards could be derived ("
        + (dictStandards.get("sIntrospectorError")
           or "no output could be loaded") + ")."
    )


def _fdictPlanQuantitative(
    connectionDocker, sContainerId, listdictReports, sDirectory,
    fTolerance, sClassification,
):
    sStandardsPath = moduleGenerator.fsQuantitativeStandardsPath(sDirectory)
    dictStandards = moduleGenerator._fdictBuildQuantitativeStandards(
        listdictReports, fTolerance, sClassification,
    )
    dictStandards.setdefault(
        "sGenerator", moduleGenerator.S_GENERATOR_DETERMINISTIC,
    )
    return {
        "sError": _fsQuantitativeUnknownReason(sClassification, dictStandards),
        "dictErrorFields": {
            "sStochasticityClassification": sClassification,
            "sIntrospectorError": dictStandards.get("sIntrospectorError", ""),
        },
        "sKey": "dictQuantitative",
        "sTestPath": moduleGenerator.fsQuantitativeTestPath(sDirectory),
        "sTestCode": moduleGenerator.fsBuildQuantitativeTestCode(),
        "sStandardsPath": sStandardsPath,
        "dictStandards": moduleGenerator._fdictMergeWithExistingStandards(
            connectionDocker, sContainerId, sStandardsPath, dictStandards,
        ),
        "sNotApplicableReason": _fsQuantitativeNotApplicableReason(
            listdictReports,
        ),
        "bRecordsStandardsPath": True,
    }


def _flistPlanCategories(
    connectionDocker, sContainerId, sDirectory, listdictReports,
    fTolerance, sClassification, setCategories,
):
    """Return one write plan per requested category, in a fixed order."""
    listPlans = []
    if "integrity" in setCategories:
        listPlans.append(_fdictPlanIntegrity(listdictReports, sDirectory))
    if "qualitative" in setCategories:
        listPlans.append(_fdictPlanQualitative(listdictReports, sDirectory))
    if "quantitative" in setCategories:
        listPlans.append(_fdictPlanQuantitative(
            connectionDocker, sContainerId, listdictReports, sDirectory,
            fTolerance, sClassification,
        ))
    return listPlans


def _fbPlanWritesItsFiles(dictPlan):
    """Return True when the plan's files will be written, here or by a model.

    A failed plan writes nothing, unless the consented model will write
    the category's own target files in its place (``bAModelFillsIt``).
    """
    return not dictPlan.get("sError") or dictPlan.get("bAModelFillsIt", False)


def _flistFilesAPlanWouldOverwrite(connectionDocker, sContainerId, dictPlan):
    """Return the researcher-modified files a plan would replace or remove.

    A category that applies replaces its test file, as it always has. A
    category that has become N/A removes both of vaibify's files, so
    BOTH must be vaibify's unedited output: the test file by its body
    hash, the standards file by its digest.
    """
    listModified = []
    if not _fbPlanWritesItsFiles(dictPlan):
        return listModified
    if not moduleGenerator._fbFileMatchesTemplate(
        connectionDocker, sContainerId, dictPlan["sTestPath"],
        dictPlan["sTestCode"],
    ):
        listModified.append(dictPlan["sTestPath"])
    if dictPlan["sNotApplicableReason"]:
        sStandardsText = moduleGenerator.fsReadFileFromContainer(
            connectionDocker, sContainerId, dictPlan["sStandardsPath"],
        )
        if isinstance(sStandardsText, str) and sStandardsText and not (
            moduleGenerator.fbStandardsTextIsUnmodified(sStandardsText)
        ):
            listModified.append(dictPlan["sStandardsPath"])
    return listModified


S_RELEASED_ABSENT = "absent"
S_RELEASED_VAIBIFY = "vaibify"
S_RELEASED_RESEARCHER = "researcher"


def _fsResolveDeclaredPath(sPath, sProjectRepoPath):
    """Return a declared repo-relative or absolute path, container-absolute."""
    if not isinstance(sPath, str) or not sPath:
        return ""
    if posixpath.isabs(sPath):
        return posixpath.normpath(sPath)
    return posixpath.normpath(posixpath.join(sProjectRepoPath, sPath))


def _flistFilesAPlanReleases(dictPlan, dictDeclaredTests, sProjectRepoPath):
    """Return ``(sPath, sTemplate)`` for each declared file the plan stops running.

    ``sTemplate`` is the category's test template for a test file and
    "" for a standards file, so each is proved by its own rule. A target
    of "" means the category will declare no such file at all.
    """
    if not _fbPlanWritesItsFiles(dictPlan):
        return []
    dictDeclared = (dictDeclaredTests or {}).get(dictPlan["sKey"])
    if not isinstance(dictDeclared, dict):
        return []
    listReleased = []
    for sField, sTarget, sTemplate in (
        ("sFilePath", dictPlan["sTestPath"], dictPlan["sTestCode"]),
        ("sStandardsPath", dictPlan["sStandardsPath"], ""),
    ):
        sDeclared = _fsResolveDeclaredPath(
            dictDeclared.get(sField), sProjectRepoPath)
        if sDeclared and sDeclared != posixpath.normpath(sTarget):
            listReleased.append((sDeclared, sTemplate))
    return listReleased


def _fsClassifyReleasedFile(connectionDocker, sContainerId, sPath, sTemplate):
    """Say whose a released file is: absent, vaibify's unedited, or not proven.

    A file that exists but cannot be read is never assumed to be
    vaibify's: removing it would destroy what nobody looked at.
    """
    if not connectionDocker.flistContainerPathsExist(sContainerId, [sPath])[0]:
        return S_RELEASED_ABSENT
    sText = moduleGenerator.fsReadFileFromContainer(
        connectionDocker, sContainerId, sPath,
    )
    if not isinstance(sText, str) or not sText:
        return S_RELEASED_RESEARCHER
    if sTemplate:
        bVaibifys = moduleGenerator._fbFileMatchesTemplate(
            connectionDocker, sContainerId, sPath, sTemplate,
        )
    else:
        bVaibifys = moduleGenerator.fbStandardsTextIsUnmodified(sText)
    return S_RELEASED_VAIBIFY if bVaibifys else S_RELEASED_RESEARCHER


def _fdictClassifyReleases(
    connectionDocker, sContainerId, listPlans, dictDeclaredTests,
    sProjectRepoPath,
):
    """Return ``{category key: [(sPath, sOwner)]}`` for every released file.

    A plan needs only ``sKey``, ``sTestPath``, ``sTestCode`` and
    ``sStandardsPath`` here, so a model lane describes its own targets
    the same way and is checked by the same rule.
    """
    dictReleases = {}
    for dictPlan in listPlans:
        listReleased = [
            (sPath, _fsClassifyReleasedFile(
                connectionDocker, sContainerId, sPath, sTemplate))
            for sPath, sTemplate in _flistFilesAPlanReleases(
                dictPlan, dictDeclaredTests, sProjectRepoPath)
        ]
        if listReleased:
            dictReleases[dictPlan["sKey"]] = listReleased
    return dictReleases


def _fnRecordReleasedFiles(dictResult, dictReleases):
    """Name every released file, and hand vaibify's own to the removal.

    The route removes ``listFilesToRemove`` under its own admission. A
    file not proven vaibify's is only named: it reached here because
    the researcher confirmed, and it stays on disk. A category that
    came back in error releases nothing: it keeps its declaration. The
    list is added only when something was released, so a result
    otherwise holds exactly the requested categories.
    """
    listReleasedPaths = []
    for sKey, listReleased in dictReleases.items():
        if dictResult[sKey].get("sError"):
            continue
        for sPath, sOwner in listReleased:
            listReleasedPaths.append(sPath)
            if sOwner == S_RELEASED_VAIBIFY:
                dictResult[sKey].setdefault("listFilesToRemove", []).append(
                    sPath)
    if listReleasedPaths:
        dictResult.setdefault("listFilesNoLongerDeclared", []).extend(
            listReleasedPaths)


def _flistExistingFilesOfPlan(connectionDocker, sContainerId, dictPlan):
    """Return which of a plan's two files exist, for an N/A removal."""
    listPaths = [dictPlan["sTestPath"], dictPlan["sStandardsPath"]]
    listExists = connectionDocker.flistContainerPathsExist(
        sContainerId, listPaths,
    )
    return [
        sPath for sPath, bExists in zip(listPaths, listExists) if bExists
    ]


def _fdictCarryOutPlan(connectionDocker, sContainerId, dictPlan):
    """Write an applicable category's files, or describe an N/A one.

    An N/A category writes nothing: no placeholder that passes by
    asserting True. Its old files, already proven unmodified, are
    returned for the route to remove under its own admission.
    """
    if dictPlan.get("sError"):
        return dict(
            moduleGenerator._fdictErrorResult(dictPlan["sError"]),
            **dictPlan.get("dictErrorFields", {}),
        )
    if dictPlan["sNotApplicableReason"]:
        return {
            "sFilePath": "", "sStandardsPath": "", "saCommands": [],
            "sNotApplicableReason": dictPlan["sNotApplicableReason"],
            "listFilesToRemove": _flistExistingFilesOfPlan(
                connectionDocker, sContainerId, dictPlan,
            ),
        }
    sJsonContent = moduleGenerator.fsSerializeStandards(
        dictPlan["dictStandards"],
    )
    connectionDocker.fnWriteFile(
        sContainerId, dictPlan["sStandardsPath"],
        sJsonContent.encode("utf-8"),
    )
    connectionDocker.fnWriteFile(
        sContainerId, dictPlan["sTestPath"],
        dictPlan["sTestCode"].encode("utf-8"),
    )
    dictResult = {
        "sFilePath": dictPlan["sTestPath"],
        "sContent": dictPlan["sTestCode"],
        "sStandardsPath": dictPlan["sStandardsPath"],
        "sStandardsContent": sJsonContent,
        "saCommands": [
            "python3 -m pytest tests/"
            + posixpath.basename(dictPlan["sTestPath"])
        ],
    }
    if dictPlan["bRecordsStandardsPath"]:
        dictResult.update(moduleGenerator._fdictQuantitativeSummary(
            dictPlan["dictStandards"],
        ))
    return dictResult


def fdictWriteAllDeterministicTests(
    connectionDocker, sContainerId, sDirectory,
    listdictReports, fTolerance, bForceOverwrite, sProjectRepoPath,
    sClassification="deterministic", setCategories=None,
    dictDeclaredTests=None, bModelFillsUnknownQuantitative=False,
):
    """Write the requested deterministic test files; return result dict.

    ``setCategories`` names the short category names to write; None
    means all three, which is what every pre-existing caller wants. A
    category left out is absent from the result rather than empty in
    it, so ``_fnApplyGeneratedTests`` -- which copies only the keys it
    finds -- leaves that category's existing declaration untouched. A
    researcher asking for one tier must not have the other two
    silently rewritten underneath them.

    Every category is planned, and every file it would replace or
    remove is checked, BEFORE anything is written: a pending overwrite
    confirmation touches nothing at all, where it used to leave the
    other categories' files, and its own standards, already rewritten.

    ``dictDeclaredTests`` is the step's ``dictTests`` as it stands, so
    a file it declares that a plan would stop running is checked too.

    ``bModelFillsUnknownQuantitative`` says the researcher's consented
    model will write a quantitative tier that cannot be derived here;
    only the researcher's route sets it, so the agent's route never
    asks about, or releases, a file on a model's behalf.
    """
    if setCategories is None:
        setCategories = set(moduleGenerator.T_GENERATED_TEST_CATEGORIES)
    listPlans = _flistPlanCategories(
        connectionDocker, sContainerId, sDirectory, listdictReports,
        fTolerance, sClassification, setCategories,
    )
    for dictPlan in listPlans:
        dictPlan["bAModelFillsIt"] = bModelFillsUnknownQuantitative and (
            dictPlan["sKey"] == "dictQuantitative")
    dictReleases = _fdictClassifyReleases(
        connectionDocker, sContainerId, listPlans, dictDeclaredTests,
        sProjectRepoPath,
    )
    if not bForceOverwrite:
        dictConfirm = _fdictConfirmationNeeded(
            connectionDocker, sContainerId, listPlans, dictReleases,
        )
        if dictConfirm:
            return dictConfirm
    if any(
        not dictPlan["sNotApplicableReason"] and not dictPlan.get("sError")
        for dictPlan in listPlans
    ):
        moduleGenerator.fnEnsureTestsDirectory(
            connectionDocker, sContainerId, sDirectory,
        )
        moduleGenerator.fnWriteConftestMarker(
            connectionDocker, sContainerId, sDirectory, sProjectRepoPath,
        )
    dictResult = {
        dictPlan["sKey"]: _fdictCarryOutPlan(
            connectionDocker, sContainerId, dictPlan,
        )
        for dictPlan in listPlans
    }
    _fnRecordReleasedFiles(dictResult, dictReleases)
    return dictResult


def _fdictConfirmationNeeded(
    connectionDocker, sContainerId, listPlans, dictReleases,
):
    """Return the overwrite-confirmation answer, or {} when none is needed.

    ``listModifiedFiles`` would be overwritten or removed;
    ``listFilesNoLongerDeclared`` are declared files not proven
    vaibify's that the regeneration would stop running.
    """
    dictConfirm = {}
    listModified = []
    listReleased = []
    for dictPlan in listPlans:
        listPlanModified = _flistFilesAPlanWouldOverwrite(
            connectionDocker, sContainerId, dictPlan,
        )
        listPlanReleased = [
            sPath for sPath, sOwner in dictReleases.get(dictPlan["sKey"], [])
            if sOwner == S_RELEASED_RESEARCHER
        ]
        if listPlanModified or listPlanReleased:
            dictConfirm[dictPlan["sKey"]] = {
                "bNeedsOverwriteConfirm": True,
                "sFilePath": (listPlanModified + listPlanReleased)[0],
            }
        listModified.extend(listPlanModified)
        listReleased.extend(listPlanReleased)
    if listModified or listReleased:
        dictConfirm["bNeedsOverwriteConfirm"] = True
        dictConfirm["listModifiedFiles"] = listModified
        dictConfirm["listFilesNoLongerDeclared"] = listReleased
    return dictConfirm
