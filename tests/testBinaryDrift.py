"""Tests for L3 binary-drift detection and step-binary attribution.

'Reproducible' (L3) requires the binary on disk to match the hash
captured in environment.json. A rebuilt/replaced binary drifts and
must fail L3 for every step that depends on it — including a step
that only depends on the binary IMPLICITLY (declared via
saBinaryDependencies because a command-scan cannot see it, e.g.
maxlev invoking vplanet internally).
"""

import hashlib
import json
import os

import pytest

from vaibify.reproducibility.levelGates import (
    fdictComputeStepLevelStates,
    flistLevel3Blockers,
    flistStepDependedBinaryPaths,
    flistWorkflowBinaryPaths,
)


def _fnWriteBinary(sDir, sName, baContent):
    """Create a fake binary file; return (abs path, sha256)."""
    os.makedirs(sDir, exist_ok=True)
    sPath = os.path.join(sDir, sName)
    with open(sPath, "wb") as fileHandle:
        fileHandle.write(baContent)
    return sPath, hashlib.sha256(baContent).hexdigest()


def _fnWriteEnvironmentJson(sRepo, listBinaryEntries):
    """Write .vaibify/environment.json capturing binary hashes."""
    sDir = os.path.join(sRepo, ".vaibify")
    os.makedirs(sDir, exist_ok=True)
    with open(
        os.path.join(sDir, "environment.json"), "w", encoding="utf-8",
    ) as fileHandle:
        json.dump(
            {"dictHostBinaries": {"listBinaries": listBinaryEntries}},
            fileHandle,
        )


def _fnWriteManifest(sRepo, dictEntries):
    with open(
        os.path.join(sRepo, "MANIFEST.sha256"), "w", encoding="utf-8",
    ) as fileHandle:
        for sPath, sHash in dictEntries.items():
            fileHandle.write(f"{sHash}  {sPath}\n")


def _fdictWorkflow(sRepo, sBinaryPath, listSteps):
    return {
        "sProjectRepoPath": sRepo,
        "listDeclaredBinaries": [{
            "sBinaryPath": sBinaryPath,
            "sPurpose": "forward model",
            "sExpectedVersion": "3.0",
        }],
        "bNoStandaloneBinaries": False,
        "listSteps": listSteps,
    }


def _flistDriftBlockers(sRepo, dictWorkflow):
    return [
        d for d in flistLevel3Blockers(dictWorkflow, sRepo, False)
        if d["sCriterion"] == "binary-drifted"
    ]


# --------- attribution helpers ---------


def test_workflow_binary_paths_lists_declared_binaries(tmp_path):
    dictWorkflow = _fdictWorkflow(
        str(tmp_path), "/opt/bin/vplanet", [],
    )
    assert flistWorkflowBinaryPaths(dictWorkflow) == ["/opt/bin/vplanet"]


def test_explicit_dependency_attributes_an_implicit_binary():
    """A step that only names the binary in saBinaryDependencies (its
    command runs maxlev, which calls vplanet internally) still depends
    on vplanet — the command scan alone would miss it."""
    listDeclared = [{"sBinaryPath": "/opt/bin/vplanet"}]
    dictStep = {
        "sName": "MaxLikelihood", "sDirectory": "MaxLev",
        "saDataCommands": ["maxlev config.in"],  # no 'vplanet' token
        "saBinaryDependencies": ["vplanet"],
    }
    assert flistStepDependedBinaryPaths(dictStep, listDeclared) == [
        "/opt/bin/vplanet",
    ]


def test_command_scan_still_attributes_direct_invocation():
    listDeclared = [{"sBinaryPath": "/opt/bin/vplanet"}]
    dictStep = {
        "sDirectory": "Sim", "saDataCommands": ["vplanet vpl.in"],
    }
    assert flistStepDependedBinaryPaths(dictStep, listDeclared) == [
        "/opt/bin/vplanet",
    ]


# --------- L3 drift blocker (end-to-end with real files) ---------


def test_drifted_binary_fails_l3_for_the_implicit_dependent(tmp_path):
    """The reported scenario: vplanet rebuilt after outputs produced,
    the Max Likelihood step depends on it implicitly, so L3 fails."""
    sRepo = str(tmp_path)
    sBin, sOrigHash = _fnWriteBinary(
        str(tmp_path / "bin"), "vplanet", b"OLD vplanet build",
    )
    os.makedirs(os.path.join(sRepo, "MaxLev"), exist_ok=True)
    baOutput = b"{}"
    with open(os.path.join(sRepo, "MaxLev", "out.json"), "wb") as f:
        f.write(baOutput)
    # The output matches the manifest — only the binary drifts, so
    # binary-drifted is the sole (dominant) L3 failure on this step.
    _fnWriteManifest(sRepo, {
        "MaxLev/out.json": hashlib.sha256(baOutput).hexdigest(),
    })
    _fnWriteEnvironmentJson(sRepo, [
        {"sBinaryPath": sBin, "sSha256": sOrigHash, "sVersion": "3.0"},
    ])
    dictWorkflow = _fdictWorkflow(sRepo, sBin, [{
        "sName": "MaxLikelihood", "sDirectory": "MaxLev",
        "saDataCommands": ["maxlev config.in"],
        # Step-relative: the collectors prefix sDirectory, so this
        # resolves to "MaxLev/out.json". Declaring the repo-relative
        # form resolved to "MaxLev/MaxLev/out.json".
        "saOutputDataFiles": ["out.json"],
        "saBinaryDependencies": ["vplanet"],
    }])

    # Matching binary → no drift.
    assert _flistDriftBlockers(sRepo, dictWorkflow) == []

    # Rebuild the binary (different bytes) → drift fails L3.
    from vaibify.reproducibility.levelGates import fnClearLevelBlockerCache
    fnClearLevelBlockerCache()
    with open(sBin, "wb") as f:
        f.write(b"NEW vplanet build")
    listDrift = _flistDriftBlockers(sRepo, dictWorkflow)
    assert len(listDrift) == 1
    assert listDrift[0]["iStepIndex"] == 0
    assert listDrift[0]["listOffendingFiles"] == [sBin]


def test_no_drift_when_binary_has_no_captured_hash(tmp_path):
    """binary-not-captured owns the 'never captured' gap; drift is only
    meaningful against a real captured hash."""
    sRepo = str(tmp_path)
    sBin, _sHash = _fnWriteBinary(
        str(tmp_path / "bin"), "vplanet", b"a binary",
    )
    os.makedirs(os.path.join(sRepo, "MaxLev"), exist_ok=True)
    _fnWriteEnvironmentJson(sRepo, [
        {"sBinaryPath": sBin, "sSha256": None, "sVersion": None},
    ])
    dictWorkflow = _fdictWorkflow(sRepo, sBin, [{
        "sDirectory": "MaxLev", "saDataCommands": ["maxlev x"],
        "saBinaryDependencies": ["vplanet"],
    }])
    assert _flistDriftBlockers(sRepo, dictWorkflow) == []


# --------- L3 blocker-cache fingerprint over binary state ---------


def test_fingerprint_is_none_only_without_declared_binaries(tmp_path):
    """The no-binaries sentinel and the hashing path must not swap.

    A workflow with no declared binaries fingerprints to the literal
    ``"none"``; a workflow WITH a declared binary must fingerprint to a
    real digest. If the emptiness guard were inverted, every
    binary-declaring workflow would share the constant sentinel and a
    rebuilt binary could never invalidate the L3 blocker cache.
    """
    from vaibify.reproducibility.levelGates import (
        _fsBinaryStateFingerprint,
    )
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    sRepo = str(tmp_path)
    sBin, sHash = _fnWriteBinary(
        str(tmp_path / "bin"), "vplanet", b"a binary",
    )
    _fnWriteEnvironmentJson(sRepo, [
        {"sBinaryPath": sBin, "sSha256": sHash, "sVersion": "3.0"},
    ])
    filesRepo = ffilesEnsureRepoFiles(sRepo)
    dictNoBinaries = {"sProjectRepoPath": sRepo, "listSteps": []}
    assert _fsBinaryStateFingerprint(dictNoBinaries, filesRepo) == "none"
    dictWithBinary = _fdictWorkflow(sRepo, sBin, [])
    sFingerprint = _fsBinaryStateFingerprint(dictWithBinary, filesRepo)
    assert sFingerprint != "none"
    assert len(sFingerprint) == 64


def test_fingerprint_changes_when_the_binary_is_rebuilt(tmp_path):
    """A rebuilt binary must move the fingerprint (cache invalidation)."""
    from vaibify.reproducibility.levelGates import (
        _fsBinaryStateFingerprint,
    )
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    sRepo = str(tmp_path)
    sBin, sHash = _fnWriteBinary(
        str(tmp_path / "bin"), "vplanet", b"OLD build",
    )
    _fnWriteEnvironmentJson(sRepo, [
        {"sBinaryPath": sBin, "sSha256": sHash, "sVersion": "3.0"},
    ])
    dictWorkflow = _fdictWorkflow(sRepo, sBin, [])
    sBefore = _fsBinaryStateFingerprint(
        dictWorkflow, ffilesEnsureRepoFiles(sRepo),
    )
    with open(sBin, "wb") as fileHandle:
        fileHandle.write(b"NEW build")
    sAfter = _fsBinaryStateFingerprint(
        dictWorkflow, ffilesEnsureRepoFiles(sRepo),
    )
    assert sBefore != sAfter


# --------- which programs a step uses ---------


@pytest.mark.falsification
@pytest.mark.parametrize("sCommand, sBinaryPath, bExpected", [
    ("g++ a.c", "/b/g++", True),
    ("/opt/b/g++ a.c", "/b/g++", True),
    ("clang++ a.c", "/b/g++", False),
    ("g++x", "/b/g++", False),
    ("run -x", "/b/run", True),
    ("./run.sh", "/b/run/", True),
    ("rerun", "/b/run", False),
    ("run_all; run", "/b/run", True),
    ("run_all", "/b/run", False),
    ("Run", "/b/run", False),
    ("\u00e9run", "/b/run", False),
    ("ls", "/", False),
    ("--", "/", True),
])
def test_a_program_name_is_found_as_a_whole_word(
    sCommand, sBinaryPath, bExpected,
):
    """A name ending in a symbol is found; part of a longer word is not.

    The Rust test ``fnMatchAProgramNameAsAWholeWord`` holds the same
    cases.

    Kills: levelGates._fbCommandsInvokeBinary matching with ``\\b`` on
    both sides, which misses ``g++`` followed by a space.
    """
    listFound = flistStepDependedBinaryPaths(
        {"saDataCommands": [sCommand]}, [{"sBinaryPath": sBinaryPath}])
    assert listFound == ([sBinaryPath] if bExpected else [])


@pytest.mark.falsification
@pytest.mark.parametrize("dictCommands", [
    {}, {"saDataCommands": ["maxlev config.in"]},
])
def test_an_unhashed_program_the_step_only_lists_blocks_level_three(
    tmp_path, dictCommands,
):
    """A listed dependency needs a recorded hash as a run one does.

    Kills: levelGates._flistDeclaredBinariesNotCaptured looking only at
    the step's commands, so a program named only in
    ``saBinaryDependencies`` passed with no hash at all.
    """
    dictWorkflow = _fdictWorkflow(str(tmp_path), "/opt/bin/vplanet", [
        {"sDirectory": "MaxLev", "saBinaryDependencies": ["vplanet"],
         **dictCommands}])
    listBlockers = flistLevel3Blockers(dictWorkflow, str(tmp_path), False)
    listStep = [d for d in listBlockers if d["iStepIndex"] == 0]
    assert [d["sCriterion"] for d in listStep] == ["binary-not-captured"]
    assert listStep[0]["listOffendingFiles"] == ["/opt/bin/vplanet"]
    dictCell = fdictComputeStepLevelStates(
        dictWorkflow, [], [], listBlockers)[0]["s3"]
    assert {"sName": "binary-not-captured", "bMet": False} in (
        dictCell["listRequirements"])


@pytest.mark.falsification
@pytest.mark.parametrize("dictAdded, sCriterion", [
    ({"saBinaryDependencies": ["vplanet"]}, "binary-not-captured"),
    ({"sDeclarationFile": "declaration.md"}, "missing-from-manifest"),
])
def test_a_step_field_level_three_reads_is_not_answered_from_the_cache(
    tmp_path, dictAdded, sCriterion,
):
    """Adding the field changes the answer although no file changed.

    Kills: leaving ``saBinaryDependencies`` or ``sDeclarationFile`` out
    of the blocker cache key, so a cached Level 3 pass outlived the
    dependency that denies it.
    """
    _fnWriteManifest(str(tmp_path), {})
    dictStep = {
        "sDirectory": "MaxLev", "sStepKind": "ai-declaration",
        "saDataCommands": ["maxlev config.in"]}

    def fsetStepCriteria(dictStepNow):
        return {
            sName for dictBlocker in flistLevel3Blockers(
                _fdictWorkflow(
                    str(tmp_path), "/opt/bin/vplanet", [dictStepNow]),
                str(tmp_path), False)
            if dictBlocker["iStepIndex"] == 0
            for sName in dictBlocker["listFailingCriteria"]}

    assert sCriterion not in fsetStepCriteria(dictStep)
    assert sCriterion in fsetStepCriteria({**dictStep, **dictAdded})
    assert sCriterion not in fsetStepCriteria(dictStep)
