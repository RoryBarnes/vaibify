"""Independent dependency-direction and effect-free domain checks for W3."""

import hashlib
import importlib.util
import json
import pathlib
import subprocess

import pytest

PATH_REPOSITORY = pathlib.Path(__file__).resolve().parent.parent
DICT_ALLOWED_LOCAL_EDGES = {
    "vaibify-domain": set(),
    "vaibify-runtime": {"vaibify-domain"},
    "vaibify-app": {"vaibify-domain", "vaibify-runtime"},
}
DICT_REQUIRED_LOCAL_EDGES = {
    "vaibify-domain": set(),
    "vaibify-runtime": {"vaibify-domain"},
    "vaibify-app": {"vaibify-runtime"},
}
SET_FORBIDDEN_DOMAIN_PATHS = {
    ("std", "fs"), ("std", "net"), ("std", "process"), ("std", "thread"),
    ("std", "env"), ("std", "io"), ("std", "os"),
    ("std", "time", "Instant"), ("std", "time", "SystemTime"),
}


def _flistCheckLocalEdges(dictEdges):
    listProblems = []
    for sCrate, setDependencies in dictEdges.items():
        if sCrate not in DICT_ALLOWED_LOCAL_EDGES:
            listProblems.append("unexpected owned crate: " + sCrate)
            continue
        for sDependency in sorted(setDependencies - DICT_ALLOWED_LOCAL_EDGES[sCrate]):
            listProblems.append(sCrate + " -> " + sDependency)
        for sDependency in sorted(DICT_REQUIRED_LOCAL_EDGES[sCrate] - setDependencies):
            listProblems.append("missing " + sCrate + " -> " + sDependency)
    return listProblems


def testActualThreeCrateWorkspaceRetainsTheAllowedDirection():
    pathLock = PATH_REPOSITORY / "Cargo.lock"
    sLockBefore = hashlib.sha256(pathLock.read_bytes()).hexdigest()
    resultMetadata = subprocess.run(
        ["cargo", "+1.92.0", "metadata", "--manifest-path",
         str(PATH_REPOSITORY / "Cargo.toml"), "--locked", "--offline",
         "--format-version", "1", "--no-deps"],
        cwd=PATH_REPOSITORY, capture_output=True, text=True,
        timeout=120, check=False)
    assert resultMetadata.returncode == 0, resultMetadata.stderr
    assert hashlib.sha256(pathLock.read_bytes()).hexdigest() == sLockBefore
    dictMetadata = json.loads(resultMetadata.stdout)
    dictPackages = {dictPackage["name"]: dictPackage
                    for dictPackage in dictMetadata["packages"]}
    assert set(dictPackages) == set(DICT_ALLOWED_LOCAL_EDGES)
    setOwnedIds = {dictPackage["id"] for dictPackage in dictPackages.values()}
    assert set(dictMetadata["workspace_members"]) == setOwnedIds
    dictEdges = {
        sCrate: {dictDependency["name"]
                 for dictDependency in dictPackage["dependencies"]
                 if dictDependency["name"] in dictPackages}
        for sCrate, dictPackage in dictPackages.items()
    }
    assert _flistCheckLocalEdges(dictEdges) == []
    for sCrate, setRequired in DICT_REQUIRED_LOCAL_EDGES.items():
        setNormal = {dictDependency["name"]
                     for dictDependency in dictPackages[sCrate]["dependencies"]
                     if dictDependency["kind"] is None and dictDependency["target"] is None}
        assert setRequired <= setNormal
    assert dictPackages["vaibify-domain"]["dependencies"] == []
    dictRuntimeExternal = {dictDependency["name"]: dictDependency
                           for dictDependency in dictPackages["vaibify-runtime"]["dependencies"]
                           if dictDependency["name"] not in dictPackages}
    assert dictRuntimeExternal["sha2"]["req"] == "=0.10.9"
    assert dictRuntimeExternal["sha2"]["uses_default_features"] is False
    assert set(dictRuntimeExternal["sha2"]["features"]) == {"std"}


@pytest.mark.falsification
def testIndependentUpwardEdgeCounterexampleIsRejected():
    """Kills: permitting an upward dependency from the effect-free domain."""
    dictEdges = {
        "vaibify-domain": {"vaibify-runtime"},
        "vaibify-runtime": {"vaibify-domain"},
        "vaibify-app": {"vaibify-runtime"},
    }
    assert _flistCheckLocalEdges(dictEdges) == ["vaibify-domain -> vaibify-runtime"]


def testIndependentFourthCrateCannotPassAnEmptyDirectionCheck():
    dictEdges = {"unreviewed-worker": set()}
    assert _flistCheckLocalEdges(dictEdges) == ["unexpected owned crate: unreviewed-worker"]


def _fmoduleLoadRustLexer():
    pathTool = PATH_REPOSITORY / "tools" / "checkRustStyle.py"
    moduleLexer = importlib.util.module_from_spec(
        importlib.util.spec_from_file_location("checkRustStyleDependencyLexer", pathTool))
    moduleLexer.__spec__.loader.exec_module(moduleLexer)
    return moduleLexer


def _flistFindForbiddenDomainPaths(sSource):
    listTokens = [sToken for sToken, _ in _fmoduleLoadRustLexer().flistTokenizeRust(sSource)]
    listProblems = []
    for tPath in sorted(SET_FORBIDDEN_DOMAIN_PATHS):
        listExpected = []
        for sName in tPath:
            if listExpected:
                listExpected.append("::")
            listExpected.append(sName)
        if any(listTokens[iPosition:iPosition + len(listExpected)] == listExpected
               for iPosition in range(len(listTokens))):
            listProblems.append("::".join(tPath))
    if "unsafe" in listTokens:
        listProblems.append("unsafe requires a separate explicit domain disposition")
    if "std" in listTokens:
        listProblems.append("std is outside the selected no_std domain")
    return listProblems


def testProductionDomainSourceHasNoEffectImports():
    pathDomain = PATH_REPOSITORY / "rust" / "vaibify-domain" / "src"
    listSources = sorted(pathDomain.rglob("*.rs"))
    assert listSources, "effect-free checking cannot pass a missing domain"
    listProblems = []
    for pathSource in listSources:
        listProblems.extend((str(pathSource), sProblem)
                            for sProblem in _flistFindForbiddenDomainPaths(pathSource.read_text()))
    assert listProblems == []


@pytest.mark.parametrize("sSource,sForbidden", [
    ("use std::fs;", "std::fs"),
    ("use std :: net :: TcpStream;", "std::net"),
    ("fn fnStart() { std::process::Command::new(\"program\"); }", "std::process"),
    ("use std::time::Instant;", "std::time::Instant"),
])
def testIndependentDomainEffectCounterexamplesAreDetected(sSource, sForbidden):
    assert sForbidden in _flistFindForbiddenDomainPaths(sSource)


def testCommentsAndStringsAreNotMisrepresentedAsDomainEffects():
    assert _flistFindForbiddenDomainPaths(
        '// use std::fs;\nfn fnRead() { let sText = "std::net"; }') == []


def testGroupedStdImportsCannotBypassTheNoStdDomainBoundary():
    assert _flistFindForbiddenDomainPaths("use std::{fs, net as connection};") == [
        "std is outside the selected no_std domain"]
