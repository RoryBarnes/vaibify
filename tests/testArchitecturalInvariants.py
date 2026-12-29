"""Architectural invariants for the vaibify package encoded as pytest tests."""

import ast
import importlib
import json
import re
from pathlib import Path

import pytest


__all__ = [
    "testLeafModuleHasNoIntraPackageImports",
    "testEveryRouteModuleExportsRegisterAll",
    "testAllRouteModulesRegisteredInInit",
    "testAllPackageModulesDefineDunderAll",
    "testWorkflowManagerUsesPosixPath",
    "testNoScienceSpecificIdentifiersInSource",
    "testNoScienceSpecificIdentifiersInShippedTemplates",
    "testScienceTermScanMatchesSeparatedSpellings",
    "testScienceTermScanKeepsItsLeadingWordBoundary",
    "testRouteModulesDoNotImportSiblings",
    "testNoRawFetchInFeatureModules",
    "testNoRawOnMessageInFeatureModules",
    "testOrchestratorReExportsAreComplete",
    "testEveryJsFileIsRecognizedAsIIFE",
    "testDockerfileDisablesAptSandboxBeforeFirstUpdate",
    "testGitRoutesAlwaysPassProjectRepoToContainerGit",
    "testNoWorkspaceRootedMarkerHardcodeInSource",
    "testNoUnscopedDockerExecOutsideConnection",
    "testNoRootUserInDispatcherCalls",
    "testFnWriteFileDefaultsToContainerUserOwnership",
    "testAgentActionRegistered",
    "testAgentActionCatalogShape",
    "testWireFormatPathsAreRepoRelative",
    "testStepPayloadsCarrySLabel",
    "testDepsExpandedShowsStepStatusAndTimingAxes",
    "testPipelineStateCarriesLivenessFields",
    "testContainerUserUidIsOneThousand",
    "testManifestWriterKnowsEverySaPathListInGuiSource",
    "testConftestTemplateHasVersionStamp",
    "testNoFlatTestMarkerWritesInSource",
    "testNoDirectTruthClaimWrites",
    "testEmptyCommandCategoryIsUnnecessaryAfterLoad",
    "testAtLeastLevel1IffAllFourCriteria",
    "testHashCheckRunsRegardlessOfMtime",
    "testMarkerCoversAllDeclaredOutputs",
    "testTemplateCommandsUseStepTokens",
    "testTemplateStepDirectoriesHonorTheSlugContract",
    "testTemplateCommandsNameScriptsThatExist",
    "testStepCountCapEnforcedOnAddRoutes",
    "testClaimRejectsForeignLease",
    "testReleaseRejectsNonOwner",
    "testWebSocketGatesUseSharedAuthorizationGuard",
    "testLockPayloadCarriesStartedIso",
    "testSetAllowedContainersRemoved",
    "testKeepAliveDirectoryChmod700",
    "testEveryHomeStateStoreIsRedirectedForTestsOrExempted",
]


REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = REPO_ROOT / "vaibify"
GUI_DIR = REPO_ROOT / "vaibify" / "gui"
ROUTES_DIR = GUI_DIR / "routes"
STATIC_DIR = GUI_DIR / "static"

# Modules that may legitimately omit __all__ (only dunder-init shims).
SET_DUNDER_ALL_EXCEPTIONS = {"__init__.py"}

# Science-specific identifiers forbidden in vaibify source. Extend freely.
LIST_FORBIDDEN_SCIENCE_TERMS = [
    "gj1132",
    "kepler",
    "trappist",
    "proxima",
    # A step-directory name from a user's own project, which reached a
    # source comment through a live-incident postmortem rather than
    # through an example. The seed list catches mission names; nothing
    # was watching for the project vocabulary a debugging session drags
    # in, which is the likelier route now that incidents get written up
    # where they were diagnosed.
    "xuvevolution",
    # The maintainer's own tool names, which shipped in the toolkit
    # template README (caught 2026-07-29). Their one deliberate home,
    # levelGates.TUPLE_COMMON_SCIENTIFIC_BINARIES, is scoped below in
    # SET_ALLOWED_SCIENCE_TERM_SOURCE_FILES.
    "vplanet",
    "vspace",
    "multiplanet",
]

# (sTerm, repo-relative path) pairs the source scan tolerates. Each
# entry scopes ONE term to ONE file with a stated reason; the scan
# stays strict everywhere else. levelGates.py names the tool terms on
# purpose: its command-scan heuristic recognizes common scientific
# binaries to defend against false L3 waivers, and renaming them
# would change behavior.
SET_ALLOWED_SCIENCE_TERM_SOURCE_FILES = {
    ("vplanet", "vaibify/reproducibility/levelGates.py"),
    ("vspace", "vaibify/reproducibility/levelGates.py"),
    ("multiplanet", "vaibify/reproducibility/levelGates.py"),
}

# PENDING (2026-07-27): this scan covers *.py/*.html/*.js/*.css under
# vaibify/ only. Markdown is not scanned and repo-root docs/ is
# outside the scanned tree, so occurrences there are not enforced.
#
# CLEARED (2026-07-27): the documentation occurrences recorded here on
# 2026-07-26 have been genericised into one running example -- the
# projects ParameterSweep and SurveyCatalog, with steps
# PosteriorSamples and PosteriorCorner -- across
# docs/architecture.md, docs/dashboard.md, and
# vaibify/docs/scriptAuthoring.md. The docs/vision.md citation is gone
# too, but by attrition: the "Where vaibify sits" section was rewritten
# upstream and no longer names the paper, so the allow-list carve-out
# that entry called for is not needed.
#
# CLEARED (2026-07-27): the matcher now tolerates separators between a
# term's characters, and the two occurrences that motivated it are
# gone. The index.html placeholder was the interesting one: it WAS
# inside the scanned tree and WAS a scanned glob, yet passed for
# months, because the string is spaced ("GJ 1132 b ...") while the term
# is written "gj1132" -- a term list of bare identifiers could not
# match the spaced form of the same name, so the scan was blind to
# exactly the way a human types it. That was the second structural
# blindness in this one check, after the trailing \b. Both are now
# pinned by tests, not by prose:
# testScienceTermScanMatchesSeparatedSpellings and
# testScienceTermScanKeepsItsLeadingWordBoundary.
#
# Also genericised: the TOI-540 example in vaibify/gui/pipelineUtils.py
# (a real catalogue designation used to illustrate the slug contract's
# hyphen rule, which the rule can state without naming an object).
#
# STILL NOT ENFORCED:
#
#   *.md is not a scanned glob, so a science-specific example in a
#   skill is invisible to this scan (create-pipeline-step's step-name
#   example was genericised by hand, 2026-10-27).
#
#   tests/ is an excluded directory, and the fixtures there use real
#   object names freely (testStepSlugContract, testSyncRoutesCoverage,
#   testLatexAnnotation and others).
#
# CLEARED (2026-07-29): shipped templates are now enforced by their
# own lane, testNoScienceSpecificIdentifiersInShippedTemplates, which
# scans every file (markdown included) under vaibify/templates/ and
# exempts only the one shipped example workflow.
#
# To finish the job: add "*.md" to _TUPLE_SCIENCE_SCAN_GLOBS, extend the
# scan root to repo-root docs/ (which will also pick up AGENTS.md), and
# decide whether tests-of-record stay exempt. Only then does the
# AGENTS.md rule ("must not appear in vaibify source, templates,
# tests-of-record, or docs") hold everywhere it claims to.

# Directories excluded from source scans (virtualenvs, build artifacts, caches).
SET_EXCLUDED_SCAN_DIRECTORY_FRAGMENTS = (
    "/tests/",
    "/templates/",
    "/docs/",
    "/.venv/",
    "/venv/",
    "/build/",
    "/dist/",
    "/_build/",
    "/__pycache__/",
    "/.git/",
    "/node_modules/",
    "/.pytest_cache/",
)

# Route modules that import from a sibling route module with explicit intent.
# syncRoutes re-uses _fnStoreCommitHash from scriptRoutes to persist the
# upstream commit hash when a sync completes; this helper lives in scriptRoutes
# because the same behaviour runs for non-sync actions as well. Remove the
# entry once the helper is hoisted to a shared non-route module.
SET_ALLOWED_SIBLING_ROUTE_IMPORTS = {
    ("syncRoutes", "scriptRoutes"),
}

# Orchestrator modules and the child modules whose __all__ they re-export.
# pipelineRunner does not re-export pipelineState (it uses it as a namespace
# module via `from . import pipelineState`, not symbol-by-symbol).
DICT_ORCHESTRATOR_CHILDREN = {
    "pipelineRunner": [
        "pipelineValidator",
        "pipelineLogger",
        "pipelineTestRunner",
        "interactiveSteps",
        "pipelineUtils",
    ],
    "pipelineServer": [
        "fileStatusManager",
        "testStatusManager",
    ],
    "testGenerator": [
        "testParser",
        "dataPreview",
        "conftestManager",
        "llmInvoker",
        "templateManager",
    ],
    "syncDispatcher": [
        "fileIntegrity",
    ],
}

# JS files exempt from the raw-fetch ban.
# scriptApiClient.js implements the VaibifyApi wrapper every other module
# must call through. The remaining entries predate the wrapper and are
# tracked technical debt (see the architecture notes about pre-existing,
# unrefactored modules). Do not add new entries to this set; migrate the
# module onto VaibifyApi instead.
SET_FETCH_EXEMPT_JS_FILES = {
    "scriptApiClient.js",
    "scriptApplication.js",
    "scriptFigureViewer.js",
    "scriptResourceMonitor.js",
    "scriptSetupWizard.js",
    "scriptStepEditor.js",
}

# JS files exempt from the raw-onmessage ban: scriptWebSocket.js implements
# the VaibifyWebSocket dispatcher, and scriptTerminal.js runs xterm.js over a
# dedicated terminal WebSocket that predates the dispatcher.
SET_ONMESSAGE_EXEMPT_JS_FILES = {
    "scriptWebSocket.js",
    "scriptTerminal.js",
}

REGEX_RAW_FETCH = re.compile(r"\bfetch\s*\(")
REGEX_RAW_ONMESSAGE = re.compile(r"\.onmessage\b")
REGEX_IIFE_DECLARATION = re.compile(
    r"^\s*(?:var|const|let)\s+\w+\s*=\s*\(\s*function"
)


def fsReadSource(sPath):
    """Return the full text content of a file at sPath."""
    return Path(sPath).read_text(encoding="utf-8")


def flistExtractImports(treeAst):
    """Return a list of (moduleName, iLineNo) tuples for every import node."""
    listImports = []
    for node in ast.walk(treeAst):
        if isinstance(node, ast.Import):
            for alias in node.names:
                listImports.append((alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            sModule = node.module or ""
            iLevel = node.level or 0
            sPrefix = "." * iLevel
            listImports.append((sPrefix + sModule, node.lineno))
    return listImports


def fbHasTopLevelFunction(treeAst, sName):
    """Return True if treeAst defines a top-level function named sName."""
    for node in treeAst.body:
        bMatch = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        if bMatch and node.name == sName:
            return True
    return False


def fbHasTopLevelDunderAll(treeAst):
    """Return True if treeAst defines a module-level __all__ assignment."""
    for node in treeAst.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    return True
        if isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id == "__all__":
                return True
    return False


def ftParseFile(sPath):
    """Return (sourceText, astTree) for the file at sPath."""
    sSource = fsReadSource(sPath)
    return sSource, ast.parse(sSource, filename=str(sPath))


_T_LEAF_MODULE_NAMES = ("pipelineUtils.py", "truthDerivation.py")


def testLeafModuleHasNoIntraPackageImports():
    """Designated leaf modules must not import from the vaibify package.

    ``pipelineUtils.py`` and ``truthDerivation.py`` are deliberate
    leaf modules — they break circular dependency cycles and ensure
    the canonical truth-derivation home stays composable from
    anywhere in the package graph.
    """
    for sLeafName in _T_LEAF_MODULE_NAMES:
        sPath = GUI_DIR / sLeafName
        _, treeAst = ftParseFile(sPath)
        listImports = flistExtractImports(treeAst)
        listViolations = [
            (sName, iLine) for sName, iLine in listImports
            if sName.startswith("vaibify") or sName.startswith(".")
        ]
        assert listViolations == [], (
            f"{sLeafName} must be a leaf module but imports: "
            f"{listViolations}"
        )


def testStateManagerHasNoTopLevelIntraPackageImports():
    """stateManager.py must not import from vaibify.gui at module top.

    The dashboard depends on it being importable from
    workflowManager without a cycle. The bootstrap helper imports
    ``containerGit`` lazily inside the function body so the cycle
    is broken at module load time; the test only checks top-level
    nodes (``tree.body``), letting that exception through.
    """
    import ast
    sPath = GUI_DIR / "stateManager.py"
    sSource = sPath.read_text(encoding="utf-8")
    treeAst = ast.parse(sSource)
    listViolations = []
    for node in treeAst.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("vaibify"):
                    listViolations.append(
                        (alias.name, node.lineno),
                    )
        elif isinstance(node, ast.ImportFrom):
            sModule = node.module or ""
            iLevel = node.level or 0
            sFull = ("." * iLevel) + sModule
            if sFull.startswith("vaibify") or sFull.startswith("."):
                listViolations.append((sFull, node.lineno))
    assert listViolations == [], (
        f"stateManager.py top-level imports must be leaf-pure; "
        f"violations: {listViolations}"
    )


def testWorkflowJsonHasNoStatefulFieldsAfterSave():
    """The split must remove dictVerification/dictRunStats/sLabel from workflow.json.

    Asserts the contract by exercising ftSplitMergedDict on a
    representative merged dict and inspecting the declarative half.
    Catches regressions where a future change writes runtime state
    back into the persisted declarative file. Also exercises
    ``_fdictStripComputedFields`` so derived per-step caches
    (``saSourceCodeDeps``, ``saStepScripts``, ``saTestStandards``)
    cannot leak into ``workflow.json`` either.
    """
    from vaibify.gui import stateManager, workflowManager
    dictMerged = {
        "sPlotDirectory": "Plot",
        "bArchiveTrackingMigrated": True,
        "dictStateLoadNotice": {"sLevel": "warning", "sMessage": "x"},
        "listSteps": [
            {
                "sName": "A", "sDirectory": "A",
                "sLabel": "A01",
                "saPlotCommands": [], "saPlotFiles": [],
                "dictVerification": {"sUser": "passed"},
                "dictRunStats": {"fLastRunSeconds": 1.0},
                "saSourceCodeDeps": ["util.py"],
                "saStepScripts": ["A/data.py"],
                "saTestStandards": ["A/tests/quant.json"],
            },
        ],
    }
    dictStripped = workflowManager._fdictStripComputedFields(dictMerged)
    assert "dictStateLoadNotice" not in dictStripped
    for dictStep in dictStripped["listSteps"]:
        for sField in (
            "saSourceCodeDeps", "saStepScripts", "saTestStandards",
        ):
            assert sField not in dictStep, (
                f"step {dictStep['sName']} retained computed "
                f"field {sField!r} after strip"
            )
    dictDeclarative, _ = stateManager.ftSplitMergedDict(dictStripped)
    assert "bArchiveTrackingMigrated" not in dictDeclarative
    for dictStep in dictDeclarative["listSteps"]:
        for sField in (
            "sLabel", "dictVerification", "dictRunStats",
        ):
            assert sField not in dictStep, (
                f"step {dictStep['sName']} retained stateful "
                f"field {sField!r} after split"
            )


def testWorkflowMigrationsImportsOnlyLeafModules():
    """workflowMigrations.py must only depend on documented leaf modules.

    The migration registry is imported by workflowManager.py and
    director.py, so it must sit at the bottom of the dependency graph
    or those callers form a cycle. ``pathContract`` and
    ``pipelineUtils`` are themselves leaf modules (the latter is
    pinned as one by ``testLeafModuleHasNoIntraPackageImports``), so
    importing them cannot close a cycle; a migrator that normalizes a
    field must use the same reader production uses rather than a
    second copy of the rule. Any OTHER intra-package import here is
    almost always a sign that the migrator should pull state from its
    caller instead of reaching back into the package.
    """
    setAllowedLeaves = {".pathContract", ".pipelineUtils"}
    sPath = GUI_DIR / "workflowMigrations.py"
    _, treeAst = ftParseFile(sPath)
    listImports = flistExtractImports(treeAst)
    listViolations = [
        (sName, iLine) for sName, iLine in listImports
        if (sName.startswith("vaibify") or sName.startswith("."))
        and sName not in setAllowedLeaves
    ]
    assert listViolations == [], (
        f"workflowMigrations.py may only import from leaf modules "
        f"({setAllowedLeaves}); violations: {listViolations}"
    )


def testEveryRouteModuleExportsRegisterAll():
    """Every vaibify/gui/routes/*Routes.py defines fnRegisterAll at top level."""
    listRouteFiles = sorted(ROUTES_DIR.glob("*Routes.py"))
    assert listRouteFiles, "No *Routes.py modules found under routes/"
    listMissing = []
    for pathRoute in listRouteFiles:
        _, treeAst = ftParseFile(pathRoute)
        if not fbHasTopLevelFunction(treeAst, "fnRegisterAll"):
            listMissing.append(pathRoute.name)
    assert listMissing == [], (
        f"Route modules missing fnRegisterAll: {listMissing}"
    )


def _fsetGetImportedRouteNames(treeAst):
    """Extract names imported from the routes package in an __init__ AST."""
    setImported = set()
    for node in ast.walk(treeAst):
        if isinstance(node, ast.ImportFrom):
            bRelative = (node.level or 0) >= 1
            if bRelative and (node.module is None or node.module == ""):
                for alias in node.names:
                    setImported.add(alias.name)
    return setImported


def testAllRouteModulesRegisteredInInit():
    """Every *Routes.py is imported by vaibify/gui/routes/__init__.py."""
    sPath = ROUTES_DIR / "__init__.py"
    _, treeAst = ftParseFile(sPath)
    setImported = _fsetGetImportedRouteNames(treeAst)
    listRouteFiles = sorted(ROUTES_DIR.glob("*Routes.py"))
    listMissing = [
        pathRoute.stem for pathRoute in listRouteFiles
        if pathRoute.stem not in setImported
    ]
    assert listMissing == [], (
        f"Route modules not imported in routes/__init__.py: {listMissing}"
    )


def testAllPackageModulesDefineDunderAll():
    """Direct-child modules of vaibify/gui/ declare __all__ (except exceptions)."""
    listModules = sorted(GUI_DIR.glob("*.py"))
    assert listModules, "No python modules found under vaibify/gui/"
    listViolations = []
    for pathModule in listModules:
        if pathModule.name in SET_DUNDER_ALL_EXCEPTIONS:
            continue
        _, treeAst = ftParseFile(pathModule)
        if not fbHasTopLevelDunderAll(treeAst):
            listViolations.append(pathModule.name)
    assert listViolations == [], (
        f"Modules missing __all__: {listViolations}. "
        f"Add __all__ to each, or extend SET_DUNDER_ALL_EXCEPTIONS "
        f"with justification."
    )


def testWorkflowManagerUsesPosixPath():
    """workflowManager.py imports posixpath for container-path manipulation."""
    sPath = GUI_DIR / "workflowManager.py"
    sSource = fsReadSource(sPath)
    assert "import posixpath" in sSource, (
        "workflowManager.py must import posixpath for container paths"
    )


def _fbIsRouteSiblingImport(sModulePath, sOwnStem):
    """Return True when sModulePath resolves to a vaibify.gui.routes sibling."""
    sCandidate = sModulePath
    if sCandidate.startswith("."):
        sCandidate = sCandidate.lstrip(".")
    if not sCandidate:
        return False
    if sCandidate.startswith("vaibify.gui.routes."):
        sTail = sCandidate.split(".", 3)[-1]
    elif sModulePath.startswith(".") and not sModulePath.startswith(".."):
        sTail = sCandidate
    else:
        return False
    sSibling = sTail.split(".", 1)[0]
    return sSibling != "" and sSibling != sOwnStem


def _fsExtractSiblingName(sModulePath):
    """Return the route-module stem referenced by a sibling import path."""
    sStripped = sModulePath.lstrip(".")
    if sStripped.startswith("vaibify.gui.routes."):
        return sStripped.split(".", 3)[-1].split(".", 1)[0]
    return sStripped.split(".", 1)[0]


def testRouteModulesDoNotImportSiblings():
    """Route modules must not import from another vaibify/gui/routes/*Routes.py."""
    listRouteFiles = sorted(ROUTES_DIR.glob("*Routes.py"))
    listViolations = []
    for pathRoute in listRouteFiles:
        _, treeAst = ftParseFile(pathRoute)
        for sName, iLine in flistExtractImports(treeAst):
            if not _fbIsRouteSiblingImport(sName, pathRoute.stem):
                continue
            sSibling = _fsExtractSiblingName(sName)
            if (pathRoute.stem, sSibling) in SET_ALLOWED_SIBLING_ROUTE_IMPORTS:
                continue
            listViolations.append((pathRoute.name, sName, iLine))
    assert listViolations == [], (
        "Route modules must not import from sibling routes/*Routes.py:\n"
        + "\n".join(f"  {n}:{ln}: {m}" for n, m, ln in listViolations)
    )


def _flistJsFeatureFiles(setExemptFilenames):
    """Return JS files under static/ excluding the given exempt filenames."""
    return [
        pathFile for pathFile in sorted(STATIC_DIR.glob("*.js"))
        if pathFile.name not in setExemptFilenames
    ]


def _flistRegexHits(pathFile, regexPattern):
    """Return (iLine, sText) hits of regexPattern in the file at pathFile."""
    listHits = []
    sSource = fsReadSource(pathFile)
    for iLineNo, sLine in enumerate(sSource.splitlines(), start=1):
        if regexPattern.search(sLine):
            listHits.append((iLineNo, sLine.strip()))
    return listHits


def testNoRawFetchInFeatureModules():
    """JS feature modules must call VaibifyApi, not fetch() directly."""
    listFeatureFiles = _flistJsFeatureFiles(SET_FETCH_EXEMPT_JS_FILES)
    listViolations = []
    for pathFile in listFeatureFiles:
        for iLine, sText in _flistRegexHits(pathFile, REGEX_RAW_FETCH):
            listViolations.append((pathFile.name, iLine, sText))
    assert listViolations == [], (
        "JS feature modules must route HTTP through VaibifyApi, not fetch():\n"
        + "\n".join(f"  {n}:{ln}: {t}" for n, ln, t in listViolations)
    )


def testNoRawOnMessageInFeatureModules():
    """JS feature modules must route WS events through VaibifyWebSocket."""
    listFeatureFiles = _flistJsFeatureFiles(SET_ONMESSAGE_EXEMPT_JS_FILES)
    listViolations = []
    for pathFile in listFeatureFiles:
        for iLine, sText in _flistRegexHits(pathFile, REGEX_RAW_ONMESSAGE):
            listViolations.append((pathFile.name, iLine, sText))
    assert listViolations == [], (
        "JS feature modules must subscribe via VaibifyWebSocket, "
        "not attach raw .onmessage handlers:\n"
        + "\n".join(f"  {n}:{ln}: {t}" for n, ln, t in listViolations)
    )


def _fsExtractJsFunctionBody(sSource, sFunctionName):
    """Return the brace-matched body of a ``function`` declaration."""
    iAt = sSource.find(f"function {sFunctionName}(")
    if iAt == -1:
        return ""
    iOpen = sSource.find("{", iAt)
    iDepth = 0
    for iCursor in range(iOpen, len(sSource)):
        if sSource[iCursor] == "{":
            iDepth += 1
        elif sSource[iCursor] == "}":
            iDepth -= 1
            if iDepth == 0:
                return sSource[iOpen:iCursor + 1]
    return ""


@pytest.mark.falsification
def testTheResizeAcknowledgementWaitsForTheParser():
    """The reflow waits behind xterm's parser, not just the socket.

    The hub's acknowledgement marks a point in the OUTPUT STREAM, and
    that is all it can mark. xterm's ``write()`` is asynchronous -- it
    queues bytes and parses them in chunks across frames -- so output
    that arrived BEFORE the marker can still be unparsed when the
    marker is handled. Reflowing there re-wraps the buffer first and
    parses the old-width bytes into it afterwards, which is exactly
    the stranding the hub's ordering exists to prevent, reintroduced
    inside the browser.

    This is asserted STRUCTURALLY because the behavior cannot be
    asserted reliably. Measured on Firefox, removing the barrier
    strands frames on roughly a tenth of resizes and on Chromium never
    -- so the behavioral test
    (``testAResizeDoesNotStrandOldFrames``) would flake rather than
    fail, and a CI lane that fails one run in ten teaches people to
    re-run it. The shape is checkable every time; the symptom is not.

    Kills: routing the acknowledgement straight back to
    ``fnApplyProposedDimensions``, which reflows synchronously while
    bytes are still queued in the parser.
    """
    sSource = fsReadSource(STATIC_DIR / "scriptTerminal.js")
    sAcknowledge = _fsExtractJsFunctionBody(sSource, "fnAcknowledgeResize")
    assert sAcknowledge, (
        "fnAcknowledgeResize was not found in scriptTerminal.js; if it "
        "was renamed, this invariant must be re-pointed rather than "
        "deleted -- it guards an ordering with no reliable test."
    )
    assert "fnApplyProposedDimensions(" not in sAcknowledge, (
        "the resize acknowledgement reflows SYNCHRONOUSLY. Output that "
        "arrived before the acknowledgement may still be queued in "
        "xterm's parser, and resizing now re-wraps the buffer before "
        "those bytes are parsed into it. Route through the write "
        "barrier instead."
    )
    sBarrier = _fsExtractJsFunctionBody(
        sSource, "fnReflowOncePendingOutputIsParsed",
    )
    assert sBarrier, (
        "the write barrier fnReflowOncePendingOutputIsParsed is gone; "
        "without it nothing orders the reflow behind the parser."
    )
    iWrite = sBarrier.find(".write(")
    iApply = sBarrier.find("fnApplyProposedDimensions(")
    assert 0 <= iWrite < iApply, (
        "the barrier must call terminal.write() and reflow inside its "
        "callback -- write()'s callback is what fires once everything "
        f"queued ahead of it has been parsed (write at {iWrite}, "
        f"reflow at {iApply})."
    )


def _flistMissingReExports(sOrchestrator, listChildNames):
    """Return (sChild, sSymbol) pairs the orchestrator fails to re-export."""
    moduleOrchestrator = importlib.import_module(
        "vaibify.gui." + sOrchestrator
    )
    listMissing = []
    for sChild in listChildNames:
        moduleChild = importlib.import_module("vaibify.gui." + sChild)
        for sSymbol in getattr(moduleChild, "__all__", []):
            if not hasattr(moduleOrchestrator, sSymbol):
                listMissing.append((sChild, sSymbol))
    return listMissing


def testOrchestratorReExportsAreComplete():
    """Every symbol in each child's __all__ resolves on its orchestrator."""
    listViolations = []
    for sOrch, listChildren in DICT_ORCHESTRATOR_CHILDREN.items():
        for sChild, sSymbol in _flistMissingReExports(sOrch, listChildren):
            listViolations.append((sOrch, sChild, sSymbol))
    assert listViolations == [], (
        "Orchestrator re-export shims are incomplete:\n"
        + "\n".join(
            f"  {sOrch} does not expose {sChild}.{sSymbol}"
            for sOrch, sChild, sSymbol in listViolations
        )
    )


def testEveryJsFileIsRecognizedAsIIFE():
    """Every vaibify/gui/static/*.js declares an IIFE module at its top."""
    listJsFiles = sorted(STATIC_DIR.glob("*.js"))
    assert listJsFiles, "No JavaScript modules found under static/"
    listViolations = []
    for pathFile in listJsFiles:
        sSource = fsReadSource(pathFile)
        if not any(
            REGEX_IIFE_DECLARATION.match(sLine)
            for sLine in sSource.splitlines()
        ):
            listViolations.append(pathFile.name)
    assert listViolations == [], (
        f"JavaScript modules missing IIFE declaration: {listViolations}"
    )


def _fbIsExcludedScanPath(pathFile):
    """Return True when pathFile lives in an excluded build/vendor directory."""
    sPosix = pathFile.as_posix().lower()
    return any(
        sFragment in sPosix
        for sFragment in SET_EXCLUDED_SCAN_DIRECTORY_FRAGMENTS
    )


_TUPLE_SCIENCE_SCAN_GLOBS = ("*.py", "*.html", "*.js", "*.css")

# A forbidden term is listed as a run-together identifier ("gj1132"),
# but the same name is written with a separator between its parts
# wherever a human types it ("GJ 1132", "GJ-1132", "gj_1132"). Any run
# of separators may therefore sit between any two characters of a term.
_S_TERM_SEPARATOR_PATTERN = r"[\s\-_]*"


def _flistScanForTerm(pathRoot, sTerm, tupleGlobs=_TUPLE_SCIENCE_SCAN_GLOBS,
                      bSkipExcludedDirectories=True):
    """Return (pathFile, iLineNo, sLine, sMatchedToken) matches for sTerm.

    Scans user-facing source files (Python, HTML, JS, CSS) for the
    given identifier. HTML and JS coverage closes the gap left by the
    original Python-only sweep — placeholder strings, comments, and
    inline labels are the most likely vehicle for a project-specific
    name to leak into a release build.
    """
    # Anchored on a LEADING boundary only, and tolerant of separators
    # between characters. Two separate blindnesses produced that shape:
    #
    #   The trailing \b was the first: "_" and letters are word
    #   characters, so \bgj1132\b never matched GJ1132_XUV, GJ1132XUV,
    #   or KeplerFfdCorner -- i.e. every form the identifier actually
    #   takes in this repository.
    #
    #   Separator intolerance was the second: the term list holds
    #   run-together identifiers while a human types the spaced form,
    #   so a shipped placeholder reading "GJ 1132 b ..." sat inside the
    #   scanned tree, inside a scanned glob, and passed for months --
    #   exactly the leak this docstring says the scan exists to catch.
    #
    # The leading boundary stays: without it "proxima" matches inside
    # "approximation". Absence of a trailing boundary is equally
    # deliberate -- a suffixed form is still the same identifier.
    regexTerm = re.compile(
        r"\b" + _S_TERM_SEPARATOR_PATTERN.join(
            re.escape(sCharacter) for sCharacter in sTerm
        ),
        re.IGNORECASE,
    )
    listHits = []
    for sGlob in tupleGlobs:
        for pathFile in pathRoot.rglob(sGlob):
            if bSkipExcludedDirectories and _fbIsExcludedScanPath(pathFile):
                continue
            try:
                sSource = fsReadSource(pathFile)
            except (OSError, UnicodeDecodeError):
                continue
            for iLineNo, sLine in enumerate(
                sSource.splitlines(), start=1,
            ):
                matchTerm = regexTerm.search(sLine)
                if matchTerm:
                    listHits.append(
                        (pathFile, iLineNo, sLine.strip(),
                         matchTerm.group(0)),
                    )
    return listHits


def testNoScienceSpecificIdentifiersInSource():
    """Vaibify source contains no hard-coded science-mission identifiers."""
    pathRoot = REPO_ROOT / "vaibify"
    listViolations = []
    for sTerm in LIST_FORBIDDEN_SCIENCE_TERMS:
        listViolations.extend(
            (sTerm, p, iLine, sText, sToken)
            for p, iLine, sText, sToken in _flistScanForTerm(pathRoot, sTerm)
            if (sTerm, p.relative_to(REPO_ROOT).as_posix())
            not in SET_ALLOWED_SCIENCE_TERM_SOURCE_FILES
        )
    assert listViolations == [], (
        "Science-specific identifiers found in vaibify source:\n"
        + "\n".join(
            f"  [{sTerm} -> {sToken}] {p}:{iLine}: {sText}"
            for sTerm, p, iLine, sText, sToken in listViolations
        )
    )


# A published project lives wherever its authors put it, so the
# "Reproduce a published project" lane classifies a source by SHAPE
# (scheme, userinfo, path) and never by the forge that hosts it. A
# hostname in the classifier would be a vendor pinned into a rung's
# input, the same shape as a registry pinned into a rung's proof.
_TUPLE_REPRODUCTION_SOURCE_FILES = (
    "vaibify/reproducibility/reproductionSource.py",
    "tests/testReproductionSource.py",
    "tests/testReproduceFromSource.py",
    "tests/reproductionSourceFixtures.py",
)
_TUPLE_FORGE_HOSTNAMES = (
    "github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "sr.ht",
)


def testReproductionSourceNamesNoForgeHostname():
    """The source classifier and its tests name no code-hosting service."""
    listViolations = []
    for sRelative in _TUPLE_REPRODUCTION_SOURCE_FILES:
        sSource = (REPO_ROOT / sRelative).read_text(encoding="utf-8")
        for iLineNumber, sLine in enumerate(sSource.splitlines(), start=1):
            for sHost in _TUPLE_FORGE_HOSTNAMES:
                if sHost in sLine.lower():
                    listViolations.append(f"{sRelative}:{iLineNumber}: {sHost}")
    assert listViolations == [], (
        "forge hostnames in the reproduction-source lane:\n  "
        + "\n  ".join(listViolations)
    )


# The ONE shipped example workflow may carry science overlap by
# explicit ruling (2026-07-27): it is an allow-path, never a weakened
# pattern. Every other shipped template stays strict.
_PATH_ALLOWED_EXAMPLE_TEMPLATE = (
    REPO_ROOT / "vaibify" / "templates" / "workflow"
)


def testNoScienceSpecificIdentifiersInShippedTemplates():
    """Shipped template text carries no science or project-tool names.

    The source-wide scan excludes ``/templates/`` and never globs
    markdown, which is how the maintainer's own tool names shipped in
    the toolkit template README. This lane scans every file of every
    template, exempting only the one shipped example workflow.
    """
    pathTemplatesRoot = REPO_ROOT / "vaibify" / "templates"
    listViolations = []
    for sTerm in LIST_FORBIDDEN_SCIENCE_TERMS:
        listViolations.extend(
            (sTerm, p, iLine, sText, sToken)
            for p, iLine, sText, sToken in _flistScanForTerm(
                pathTemplatesRoot, sTerm, tupleGlobs=("*",),
                bSkipExcludedDirectories=False,
            )
            if _PATH_ALLOWED_EXAMPLE_TEMPLATE not in p.parents
        )
    assert listViolations == [], (
        "Science-specific identifiers found in shipped templates:\n"
        + "\n".join(
            f"  [{sTerm} -> {sToken}] {p}:{iLine}: {sText}"
            for sTerm, p, iLine, sText, sToken in listViolations
        )
    )


# Spellings of one listed term that the scan must catch, and text it
# must leave alone. Without the separator-tolerant matcher only the
# run-together spelling is found, so the scan reports clean on the
# spaced form a human actually types.
TUPLE_SEPARATED_TERM_SPELLINGS = (
    "GJ1132XUV", "GJ 1132 b flux", "GJ-1132", "gj_1132_run",
)
S_TERM_LOOKALIKE_TEXT = "an approximation of the posterior"


@pytest.mark.falsification
def testScienceTermScanMatchesSeparatedSpellings(tmp_path):
    """The scan finds a term however its parts are separated.

    Kills: reverting _flistScanForTerm to a separator-intolerant
    ``re.escape(sTerm)`` pattern, which reports clean on every spelling
    a human types.
    """
    for iIndex, sSpelling in enumerate(TUPLE_SEPARATED_TERM_SPELLINGS):
        pathSample = tmp_path / f"sample{iIndex}.html"
        pathSample.write_text(
            f'<input placeholder="e.g. {sSpelling}">', encoding="utf-8",
        )
    listHits = _flistScanForTerm(tmp_path, "gj1132")
    assert len(listHits) == len(TUPLE_SEPARATED_TERM_SPELLINGS), (
        "Separated spellings the scan failed to match: "
        + repr([
            sSpelling
            for sSpelling in TUPLE_SEPARATED_TERM_SPELLINGS
            if not any(
                sSpelling.lower().startswith(sToken.lower())
                for _, _, _, sToken in listHits
            )
        ])
    )


def testScienceTermScanKeepsItsLeadingWordBoundary(tmp_path):
    """Separator tolerance does not let a term match inside a word.

    Kills: dropping the leading ``\\b`` anchor, after which "proxima"
    matches inside "approximation" and the scan cries wolf.
    """
    (tmp_path / "sample.py").write_text(
        f'S_NOTE = "{S_TERM_LOOKALIKE_TEXT}"\n', encoding="utf-8",
    )
    assert _flistScanForTerm(tmp_path, "proxima") == []


# containerGit helpers that accept sWorkspace (all except the
# project-repo detector, which consumes sWorkflowPath instead).
SET_CONTAINER_GIT_WORKSPACE_FUNCTIONS = {
    "fdictGitStatusInContainer",
    "fdictComputeBlobShasInContainer",
    "fdictProbePushOutcome",
    "fdictRemoteHeadsInContainer",
    "flistListContainerFiles",
    "fsGitHeadShaInContainer",
    "ftResultGitAddInContainer",
    "ftResultGitCommitInContainer",
}


def _fbCallProvidesWorkspaceKwarg(nodeCall):
    """Return True when nodeCall passes sWorkspace as a keyword argument."""
    for keyword in nodeCall.keywords or []:
        if keyword.arg == "sWorkspace":
            return True
    return False


def _fbIsContainerGitCall(nodeCall):
    """Return True when nodeCall is a containerGit.<name>(...) attribute call."""
    if not isinstance(nodeCall.func, ast.Attribute):
        return False
    if not isinstance(nodeCall.func.value, ast.Name):
        return False
    return nodeCall.func.value.id == "containerGit"


def _flistWorkspaceKwargViolations(sPath):
    """Return (name, line) containerGit calls missing sWorkspace=."""
    _, treeAst = ftParseFile(sPath)
    listViolations = []
    for node in ast.walk(treeAst):
        if not isinstance(node, ast.Call):
            continue
        if not _fbIsContainerGitCall(node):
            continue
        sAttr = node.func.attr
        if sAttr not in SET_CONTAINER_GIT_WORKSPACE_FUNCTIONS:
            continue
        if not _fbCallProvidesWorkspaceKwarg(node):
            listViolations.append((sAttr, node.lineno))
    return listViolations


def testGitRoutesAlwaysPassProjectRepoToContainerGit():
    """Every containerGit.* route call passes sWorkspace explicitly.

    The workspace default is ``/workspace`` (a Docker-managed volume
    that is not itself a git work tree). Routes must resolve the
    active workflow's project repo and forward it explicitly — a
    silent fallback to the default would reintroduce the all-grey
    badge bug where every request runs git against a non-repo path.
    ``syncRoutes.py`` is scanned alongside ``gitRoutes.py`` because
    its push-hardening helpers also call containerGit.
    """
    listAllViolations = []
    for sFileName in ("gitRoutes.py", "syncRoutes.py"):
        for sAttr, iLine in _flistWorkspaceKwargViolations(
            ROUTES_DIR / sFileName,
        ):
            listAllViolations.append((sFileName, sAttr, iLine))
    assert listAllViolations == [], (
        "Route modules must pass sWorkspace=<project-repo> to every "
        "containerGit.* call; relying on the default reintroduces the "
        "/workspace-as-repo bug:\n"
        + "\n".join(
            f"  {sFile}: {sAttr}() on line {iLine}"
            for sFile, sAttr, iLine in listAllViolations
        )
    )


S_MARKER_HARDCODE_FORBIDDEN = "/workspace/.vaibify/test_markers"

SET_MARKER_HARDCODE_EXEMPT_FILES = {
    "stateContract.py",
}


def testNoWorkspaceRootedMarkerHardcodeInSource():
    """No vaibify/gui module may hardcode /workspace/.vaibify/test_markers.

    Test markers live under the active workflow's project repo —
    ``<sProjectRepoPath>/.vaibify/test_markers/`` — resolved from the
    workflow dict at request time. A string literal like
    ``/workspace/.vaibify/test_markers`` in module code reintroduces
    the workspace-rooted layout and causes badges/manifest to look at
    one directory while step-status reads from another. Keep the
    single exempt file list tight; ``stateContract.py`` refers to the
    directory name in a docstring/comment as documentation.
    """
    pathGui = GUI_DIR
    listViolations = []
    for pathFile in pathGui.rglob("*.py"):
        if pathFile.name in SET_MARKER_HARDCODE_EXEMPT_FILES:
            continue
        sSource = fsReadSource(pathFile)
        for iLineNo, sLine in enumerate(sSource.splitlines(), start=1):
            if S_MARKER_HARDCODE_FORBIDDEN in sLine:
                listViolations.append(
                    (pathFile.name, iLineNo, sLine.strip())
                )
    assert listViolations == [], (
        f"Modules must not hardcode {S_MARKER_HARDCODE_FORBIDDEN!r}:\n"
        + "\n".join(
            f"  {sFile}:{iLine}: {sText}"
            for sFile, iLine, sText in listViolations
        )
    )


SET_SUBPROCESS_RUN_ATTRS = {
    "run", "Popen", "call", "check_call", "check_output",
}


def _fbIsSubprocessRunCall(nodeCall):
    """Return True when nodeCall invokes one of subprocess's run-style APIs."""
    if not isinstance(nodeCall.func, ast.Attribute):
        return False
    if nodeCall.func.attr not in SET_SUBPROCESS_RUN_ATTRS:
        return False
    nodeValue = nodeCall.func.value
    if not isinstance(nodeValue, ast.Name):
        return False
    return nodeValue.id == "subprocess"


def _flistArgvFromListNode(nodeList):
    """Return string literals from an ``ast.List``; non-strings become None.

    A None entry marks "some value lives here, but it isn't a string
    literal" so adjacency checks (e.g. ``docker exec``) still work and
    flag presence checks (``-u``) remain conservative.
    """
    listValues = []
    for nodeElement in nodeList.elts:
        if isinstance(nodeElement, ast.Constant) and isinstance(
            nodeElement.value, str,
        ):
            listValues.append(nodeElement.value)
        else:
            listValues.append(None)
    return listValues


def _fnIndexAssignmentsInScope(nodeScope, dictByName):
    """Record every ``name = [literal-list]`` assignment within nodeScope.

    Does not descend into nested function or class definitions so each
    scope owns its own variable bindings (matters when the same name
    like ``listCommand`` is reused across helpers in the same module).
    """
    for nodeChild in ast.iter_child_nodes(nodeScope):
        if isinstance(nodeChild, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.ClassDef)):
            continue
        if isinstance(nodeChild, ast.Assign) and isinstance(
            nodeChild.value, ast.List,
        ):
            for nodeTarget in nodeChild.targets:
                if isinstance(nodeTarget, ast.Name):
                    dictByName[nodeTarget.id] = _flistArgvFromListNode(
                        nodeChild.value,
                    )
        _fnIndexAssignmentsInScope(nodeChild, dictByName)


def _fdictCollectScopedListAssignments(treeAst):
    """Map ``ast.Call`` -> ``{name: argv}`` resolved at the call's own scope.

    Each call inherits the module-level assignments plus the
    assignments inside its enclosing function/class. Names declared in
    sibling functions are intentionally invisible so a literal in one
    helper cannot poison the resolution of a same-named variable in
    another helper.
    """
    dictModule = {}
    _fnIndexAssignmentsInScope(treeAst, dictModule)
    dictByCall = {}
    for nodeScope in _flistFunctionLikeScopes(treeAst):
        dictScoped = dict(dictModule)
        _fnIndexAssignmentsInScope(nodeScope, dictScoped)
        for nodeCall in ast.walk(nodeScope):
            if isinstance(nodeCall, ast.Call):
                dictByCall[id(nodeCall)] = dictScoped
    return dictByCall, dictModule


def _flistFunctionLikeScopes(treeAst):
    """Return every FunctionDef/AsyncFunctionDef node in treeAst."""
    listScopes = []
    for nodeScope in ast.walk(treeAst):
        if isinstance(nodeScope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            listScopes.append(nodeScope)
    return listScopes


def _flistExtractStaticArgv(nodeCall, dictByCall, dictModule):
    """Return string literals from the call's first positional argv.

    Accepts an inline ``ast.List`` or an ``ast.Name`` that refers to a
    list assigned in the call's enclosing function (or module). Returns
    an empty list when argv is neither shape — the bug we guard against
    requires a statically resolvable command list to be useful.
    """
    if not nodeCall.args:
        return []
    nodeArgv = nodeCall.args[0]
    if isinstance(nodeArgv, ast.List):
        return _flistArgvFromListNode(nodeArgv)
    if isinstance(nodeArgv, ast.Name):
        dictScope = dictByCall.get(id(nodeCall), dictModule)
        return list(dictScope.get(nodeArgv.id, []))
    return []


def _fbArgvInvokesDockerExec(listArgv):
    """Return True when listArgv begins ``docker exec ...`` (as adjacent tokens)."""
    for iIndex in range(len(listArgv) - 1):
        if listArgv[iIndex] == "docker" and listArgv[iIndex + 1] == "exec":
            return True
    return False


def _fbArgvPinsUser(listArgv):
    """Return True when listArgv contains an explicit -u or --user flag."""
    return "-u" in listArgv or "--user" in listArgv


def testNoUnscopedDockerExecOutsideConnection():
    """Direct ``docker exec`` subprocess calls must pin -u explicitly.

    Prevents reintroduction of the root-default exec bug: any
    host-side code that bypasses ``dockerConnection`` and shells out
    to ``docker exec`` must specify the user, because plain
    ``docker exec`` inherits the container's runtime user — which is
    root for vaibify containers (the entrypoint phase requires
    ``docker run --user 0`` before ``gosu``-dropping to the install
    user for PID 1). Routing through ``dockerConnection`` is the
    preferred fix; an explicit ``-u`` flag is the escape hatch when
    the dispatcher is not available (e.g. CLI commands).
    """
    pathVaibify = REPO_ROOT / "vaibify"
    listOffenders = []
    for pathFile in pathVaibify.rglob("*.py"):
        if _fbIsExcludedScanPath(pathFile):
            continue
        try:
            _, treeAst = ftParseFile(pathFile)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        dictByCall, dictModule = _fdictCollectScopedListAssignments(treeAst)
        for node in ast.walk(treeAst):
            if not isinstance(node, ast.Call):
                continue
            if not _fbIsSubprocessRunCall(node):
                continue
            listArgv = _flistExtractStaticArgv(node, dictByCall, dictModule)
            if not _fbArgvInvokesDockerExec(listArgv):
                continue
            if _fbArgvPinsUser(listArgv):
                continue
            listOffenders.append(
                (pathFile.relative_to(REPO_ROOT), node.lineno)
            )
    assert listOffenders == [], (
        "Direct `docker exec` subprocess calls must pass -u explicitly "
        "(route through dockerConnection.ftResultExecuteCommand or add "
        "-u/--user). Without -u, exec lands as the container's runtime "
        "user, which is root when --user 0 was used at docker run.\n"
        + "\n".join(
            f"  {pathRel}:{iLine}"
            for pathRel, iLine in listOffenders
        )
    )


_SET_DISPATCHER_METHOD_NAMES = frozenset({
    "ftRunInContainerStreamed",
    "ftRunInContainerStreamedWithChunks",
    "ftResultExecuteCommand",
    "fsExecCreate",
})

_SET_ROOT_USER_LITERALS = frozenset({"root", "0"})


def _fbCallNamesDispatcherMethod(nodeCall):
    """Return True when nodeCall is ``something.<dispatcher>(...)``.

    Only attribute-style calls qualify; bare-name calls cannot reach
    the dispatcher because it lives on a DockerConnection instance.
    """
    if not isinstance(nodeCall.func, ast.Attribute):
        return False
    return nodeCall.func.attr in _SET_DISPATCHER_METHOD_NAMES


def _fsExtractRootLiteralFromKwargs(nodeCall):
    """Return the literal ``"root"``/``"0"`` passed via sUser=, else ``""``.

    Catches the realistic regression shape (``call(..., sUser="root")``).
    Variable-indirection (``s = "root"; call(sUser=s)``) and dict-spread
    forms are intentionally out of scope — neither has ever appeared in
    vaibify source and the resulting false negative is far less likely
    than the literal-kwarg case.
    """
    for nodeKeyword in nodeCall.keywords:
        if nodeKeyword.arg != "sUser":
            continue
        nodeValue = nodeKeyword.value
        if not isinstance(nodeValue, ast.Constant):
            continue
        if not isinstance(nodeValue.value, str):
            continue
        if nodeValue.value in _SET_ROOT_USER_LITERALS:
            return nodeValue.value
    return ""


def testNoRootUserInDispatcherCalls():
    """Docker-exec dispatcher calls must not opt into root via sUser=.

    Container exec defaults to the image's unprivileged ``USER``
    directive (pinned in ``vaibify/containerImage/Dockerfile``); the dispatcher
    methods on ``DockerConnection`` respect that default when ``sUser``
    is ``None``. Passing ``sUser="root"`` (or ``"0"``) re-elevates a
    single call and creates root-owned files in the workspace volume —
    which then block the in-container agent's unprivileged writes
    (e.g. a researcher's ``git push`` cannot append to a
    ``.git/objects/<prefix>`` touched by the elevated call, since
    ``sudo`` was deliberately removed in commit 426f6b7).

    If a future feature genuinely needs root, fix the entrypoint root
    phase or extend ``fnMigrateWorkspaceOwnership`` — do not punch a
    hole at the runtime-exec layer.

    ``dockerConnection.py`` itself is exempt: its docstrings reference
    ``"root"`` as part of the documented opt-in contract.
    """
    pathVaibify = REPO_ROOT / "vaibify"
    listOffenders = []
    for pathFile in pathVaibify.rglob("*.py"):
        if _fbIsExcludedScanPath(pathFile):
            continue
        if pathFile.name == "dockerConnection.py":
            continue
        try:
            _, treeAst = ftParseFile(pathFile)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for nodeCall in ast.walk(treeAst):
            if not isinstance(nodeCall, ast.Call):
                continue
            if not _fbCallNamesDispatcherMethod(nodeCall):
                continue
            sLiteral = _fsExtractRootLiteralFromKwargs(nodeCall)
            if sLiteral:
                listOffenders.append(
                    (pathFile.relative_to(REPO_ROOT),
                     nodeCall.lineno, sLiteral)
                )
    assert listOffenders == [], (
        "Docker-exec dispatcher calls must not pass sUser=\"root\" or "
        "sUser=\"0\". A root-elevated exec creates root-owned files "
        "in the workspace volume that block subsequent unprivileged "
        "writes (e.g. a researcher's git push). If a feature "
        "genuinely needs root, fix the entrypoint root phase, do not "
        "bypass via runtime exec.\n"
        + "\n".join(
            f"  {pathRel}:{iLine}: sUser={sLit!r}"
            for pathRel, iLine, sLit in listOffenders
        )
    )


def testFnWriteFileDefaultsToContainerUserOwnership():
    """Backend file writes are made by the unprivileged container user.

    The single-file write used to hand the daemon a tarball whose entry
    uid/gid became the file's owner; ``tarfile.TarInfo`` natively
    defaults both to 0, so a leaked default landed every backend-written
    file root-owned and the in-container agent (no sudo by design --
    commit 426f6b7) could not edit it. The write now execs a fixed
    program AS the container user, so ownership is that user's by
    construction and no tar entry is stamped at all.

    Pair with ``testContainerUserUidIsOneThousand``, which pins the
    Dockerfile's user UID: the disposable repack still stamps tar
    entries and still defaults to it. The tree writer no longer builds
    an archive the daemon extracts: it streams one to a receiver that
    runs as the container user, so it claims no owner at all.

    SCOPE: the DOCKER leg only. A host-mode connection (``vaibify/host/``)
    writes host files as the invoking user and carries its own guardrails
    (``tests/testHostSubprocessConfinement.py``). The scan below pins
    that no tar-building write path can appear unnoticed: every
    ``tarfile.TarInfo`` construction in the package is listed.
    """
    import inspect

    from vaibify.docker import dockerConnection as dockerConnectionModule
    from vaibify.docker.dockerConnection import DockerConnection
    sBytesEntrySource = inspect.getsource(DockerConnection.fnWriteFileViaTar)
    assert "self.fnWriteFileFromStream(" in sBytesEntrySource, (
        "the bytes entry point must delegate to the one streamed funnel"
    )
    sFunnelSource = inspect.getsource(DockerConnection.fnWriteFileFromStream)
    assert "put_archive" not in sBytesEntrySource + sFunnelSource, (
        "the single-file write went back to handing the daemon an "
        "archive, which extracts as root and follows in-container "
        "symlinks"
    )
    assert "confinedWrite.fsRenderConfinedWriteProgram" in sFunnelSource
    assert "self._ftRunConfinedWriteProgram(" in sFunnelSource
    sRunSource = inspect.getsource(
        DockerConnection._ftRunConfinedWriteProgram
    )
    assert "_ftRunProgramWithStdin" in sRunSource
    assert "sUser" not in sRunSource
    sTransportSource = inspect.getsource(
        DockerConnection._ftRunProgramWithStdin
    )
    assert "sUser" not in sTransportSource, (
        "the confined write must take the exec-creation default, which "
        "is the resolved unprivileged container user, never a chosen one"
    )
    assert "_fsResolveExecUser" in inspect.getsource(
        DockerConnection.fsExecCreate
    )
    assert "_fsResolveContainerUser" in inspect.getsource(
        dockerConnectionModule._fsResolveExecUser
    )
    listTarBuilders = []
    for pathFile in PACKAGE_DIR.rglob("*.py"):
        if "__pycache__" in pathFile.parts:
            continue
        if "TarInfo(" in fsReadSource(pathFile):
            listTarBuilders.append(
                str(pathFile.relative_to(REPO_ROOT))
            )
    # agentCouncilContext builds HOST-side snapshot archives that never
    # reach ``put_archive``, so the uid-1000 contract does not apply to
    # it; its own ownership invariants are
    # ``testSnapshotTarEntriesCarryNeutralOwnership`` and
    # ``testSnapshotModuleNeverWritesIntoTheContainer`` in
    # ``tests/testAgentCouncilContext.py``.
    #
    # agentCouncilRunner builds the credential-delivery tarball
    # (``fbaBuildStampedFileTarball``, section 9.7). It stamps BOTH
    # entries to the unprivileged council user through the same
    # ``_finfoStampCouncilOwnership`` discipline as the snapshot repack,
    # so the tarfile default of 0 never leaks; its own ownership
    # invariant is
    # ``testStampedFileTarballCarriesCouncilUserOwnership`` in
    # ``tests/testAgentCouncilProviders.py``, and the live copy-in path
    # re-stamps every member besides.
    #
    # disposableSpecification repacks a repository archive for the
    # shadow container and IS a host->container write, so it shares the
    # uid-1000 contract; its own default assertion is
    # ``_fnAssertDisposableArchiveStampsTheContainerUser`` below.
    #
    # confinedRead and hostConfinedRead build the archives of a folder
    # DOWNLOAD (container -> host). Nothing they build is ever written
    # into a container, so the uid-1000 contract does not apply; they
    # claim no owner at all (uid 0, gid 0, empty names), pinned by
    # ``testAnArchiveMemberClaimsNoOwner`` in
    # ``tests/testConfinedReadParity.py``.
    assert sorted(listTarBuilders) == [
        "vaibify/docker/confinedRead.py",
        "vaibify/docker/disposableSpecification.py",
        "vaibify/gui/agentCouncilContext.py",
        "vaibify/gui/agentCouncilRunner.py",
        "vaibify/host/hostConfinedRead.py",
    ], (
        f"tar entries are built in {sorted(listTarBuilders)}; this "
        f"invariant pins the uid-1000 default of EVERY builder that can "
        f"write into a container (the council builders are host-side or "
        f"carry their own ownership invariants, named above). A new "
        f"tar-building write path is outside its reach — either route "
        f"the write through an existing builder, or extend this list "
        f"AND add the builder's own default assertion."
    )
    _fnAssertDisposableArchiveStampsTheContainerUser()


def _fnAssertDisposableArchiveStampsTheContainerUser():
    """Pin the SECOND tar-building write path to the same uid-1000 default.

    ``disposableSpecification`` repacks a whole repository archive to
    copy it into a shadow container, and that repack is a host→container
    write with exactly the ownership hazard the dispatcher has. It is a
    separate builder rather than a caller of a shared tar-entry builder
    because it stamps members it did not create — it rewrites the
    ownership of an archive read out of another container — so there is
    no size/mode/content triple to hand the dispatcher's builder.

    The DIRECTORY leg is asserted too, and it is the one that has
    already been wrong: a tarball may name ``repo/data/file`` without
    naming ``repo/data``, and the daemon then creates the gap
    root-owned. A file the container user owns inside a directory it
    does not is unwritable in exactly the way this invariant exists to
    prevent.
    """
    import io
    import tarfile

    from vaibify.docker import disposableSpecification

    bufferSource = io.BytesIO()
    with tarfile.open(fileobj=bufferSource, mode="w") as fileTarSource:
        infoDeep = tarfile.TarInfo(name="repo/nested/deep.txt")
        infoDeep.size = 0
        fileTarSource.addfile(infoDeep, io.BytesIO(b""))
    bufferStamped = disposableSpecification.fbufferRepackArchiveStamped(
        bufferSource.getvalue(), "shadow",
    )
    dictOwners = {}
    with tarfile.open(fileobj=bufferStamped, mode="r") as fileTarStamped:
        for infoMember in fileTarStamped:
            dictOwners[infoMember.name] = (infoMember.uid, infoMember.gid)
    assert dictOwners, "the repack emitted no members at all"
    assert all(tOwner == (1000, 1000) for tOwner in dictOwners.values()), (
        f"every repacked archive member must be stamped to the "
        f"unprivileged container user (1000:1000); got {dictOwners}"
    )
    for sParent in ("shadow", "shadow/repo", "shadow/repo/nested"):
        assert sParent in dictOwners, (
            f"the repack must emit {sParent!r} as its own stamped "
            f"directory member; a parent left to the daemon is created "
            f"root-owned and the container user cannot write in it. "
            f"Emitted: {sorted(dictOwners)}"
        )


def testDockerfileDisablesAptSandboxBeforeFirstUpdate():
    """Dockerfile must disable the _apt sandbox before any apt-get update.

    The unprivileged _apt user (home: /nonexistent) causes gpgv to fail
    signature verification under certain apt 2.x versions inside
    containers, producing a misleading 'invalid signature' error. The
    workaround is to run apt as root via APT::Sandbox::User "root"; this
    test guards against the line being removed or relocated below the
    first apt-get update, which would silently regress the fix.
    """
    sDockerfile = fsReadSource(
        REPO_ROOT / "vaibify" / "containerImage" / "Dockerfile",
    )
    matchSandbox = re.search(
        r'APT::Sandbox::User\s+"root"', sDockerfile
    )
    assert matchSandbox, (
        "Dockerfile must set 'APT::Sandbox::User \"root\"' to work around "
        "the _apt/gpgv signature-verification bug in container builds"
    )
    matchFirstUpdate = re.search(r"apt-get\s+update", sDockerfile)
    assert matchFirstUpdate, (
        "Dockerfile missing any apt-get update — unexpected state"
    )
    assert matchSandbox.start() < matchFirstUpdate.start(), (
        "APT::Sandbox::User directive must appear before the first "
        "apt-get update; otherwise the first update runs under the "
        "broken sandbox and fails with an 'invalid signature' error"
    )


# ---------------------------------------------------------------
# Agent-action catalog invariants
# ---------------------------------------------------------------

_SET_STATE_MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE"})


def _flistCollectAppStateMutatingRoutes(app):
    """Return [(sMethod, sPath, endpoint_fn)] for state-mutating routes."""
    listResult = []
    for route in app.routes:
        if not hasattr(route, "methods") or not hasattr(route, "path"):
            continue
        listMutMethods = sorted(
            _SET_STATE_MUTATING_METHODS & set(route.methods or ())
        )
        for sMethod in listMutMethods:
            listResult.append((sMethod, route.path, route.endpoint))
    return listResult


def _fappBuildApplication():
    """Build the workflow-viewer FastAPI app with docker mocked."""
    from unittest.mock import MagicMock, patch
    from vaibify.gui.pipelineServer import fappCreateApplication
    with patch(
        "vaibify.gui.pipelineServer._fconnectionCreateDocker",
        return_value=MagicMock(),
    ):
        return fappCreateApplication(iExpectedPort=0)


def testAgentActionRegistered():
    """Every state-mutating route must be in the agent catalog or excluded.

    The in-container ``vaibify-do`` CLI reads
    ``vaibify.gui.actionCatalog.LIST_AGENT_ACTIONS`` to translate
    researcher intent into backend calls. A state-mutating HTTP route
    that is neither decorated with ``@ffnAgentAction`` nor declared in
    ``SET_INTENTIONALLY_EXCLUDED_PATHS`` is invisible to the agent —
    and the dashboard silently drifts when the agent improvises.
    """
    from vaibify.gui import actionCatalog
    app = _fappBuildApplication()
    listRoutes = _flistCollectAppStateMutatingRoutes(app)
    dictCatalogByPath = {
        (dictEntry["sMethod"], dictEntry["sPath"]): dictEntry["sName"]
        for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
        if dictEntry["sMethod"] != "WS"
    }
    listViolations = []
    for sMethod, sPath, fnEndpoint in listRoutes:
        tKey = (sMethod, sPath)
        if tKey in actionCatalog.SET_INTENTIONALLY_EXCLUDED_PATHS:
            continue
        sCatalogName = dictCatalogByPath.get(tKey)
        if sCatalogName is None:
            listViolations.append(
                f"{sMethod} {sPath} is not in LIST_AGENT_ACTIONS or "
                f"SET_INTENTIONALLY_EXCLUDED_PATHS"
            )
            continue
        sDecoratorName = getattr(
            fnEndpoint, "_sAgentActionName", None,
        )
        if sDecoratorName != sCatalogName:
            listViolations.append(
                f"{sMethod} {sPath} catalog says sName="
                f"{sCatalogName!r} but handler has "
                f"_sAgentActionName={sDecoratorName!r}"
            )
    assert listViolations == [], (
        "Agent-action registration violations:\n  "
        + "\n  ".join(listViolations)
    )


def testAgentActionCatalogShape():
    """Catalog entries must have the required fields and consistent types."""
    from vaibify.gui import actionCatalog
    setSeenNames = set()
    listViolations = []
    for iIndex, dictEntry in enumerate(
        actionCatalog.LIST_AGENT_ACTIONS
    ):
        for sKey in (
            "sName", "sCategory", "sMethod", "sPath",
            "bAgentSafe", "sDescription",
        ):
            if sKey not in dictEntry:
                listViolations.append(
                    f"entry {iIndex}: missing key {sKey!r}"
                )
        sName = dictEntry.get("sName", "")
        if sName in setSeenNames:
            listViolations.append(
                f"entry {iIndex}: duplicate sName={sName!r}"
            )
        setSeenNames.add(sName)
        sMethod = dictEntry.get("sMethod", "")
        if sMethod not in ("WS", "POST", "PUT", "DELETE", "GET"):
            listViolations.append(
                f"entry {iIndex} ({sName}): bad sMethod={sMethod!r}"
            )
        if not isinstance(dictEntry.get("bAgentSafe"), bool):
            listViolations.append(
                f"entry {iIndex} ({sName}): bAgentSafe must be bool"
            )
    assert listViolations == [], (
        "Catalog shape violations:\n  "
        + "\n  ".join(listViolations)
    )


_T_PIPELINE_SEND_PATTERNS = (
    r'fnSendPipelineAction\(\{\s*sAction:\s*"(\w+)"',
    r'_fnSendPipelineMessage\("(\w+)"\)',
    r'fnSendDirect\(\{\s*sAction:\s*"(\w+)"',
)


def _fsetCollectGuiPipelineActions():
    """Return the pipeline-socket actions the page sends."""
    setActions = set()
    for pathFile in sorted(STATIC_DIR.glob("*.js")):
        sSource = fsReadSource(pathFile)
        for sPattern in _T_PIPELINE_SEND_PATTERNS:
            setActions.update(re.findall(sPattern, sSource))
    return setActions


def _fsetCollectAllStateMutatingRoutes():
    """Return every state-mutating (method, path) on the viewer and hub."""
    from tests.testSecurityBoundaryInvariants import _fappBuildHubApplication
    setRoutes = set()
    for app in (_fappBuildApplication(), _fappBuildHubApplication()):
        for sMethod, sPath, _ in _flistCollectAppStateMutatingRoutes(app):
            setRoutes.add((sMethod, sPath))
    return setRoutes


@pytest.mark.falsification
def testEveryGuiInvokedMutationHasCliEquivalent():
    """Every mutating route has exactly one command-line equivalent.

    Level 3 must be reachable from the command line alone. A route the
    agent catalog does not list is registered in EXACTLY one of
    ``LIST_RESEARCHER_ACTIONS`` (generated into ``vaibify do``),
    ``DICT_ROUTE_TO_HOST_COMMAND`` (a hand-written ``vaibify`` command),
    or ``SET_GUI_ONLY_ROUTES`` (browser plumbing, with a reason). Every
    route is classified, not only those a scan of the page finds: a
    route reached through a built-up string would slip a scan. The
    pipeline-socket actions the page sends are held to the same rule,
    and an entry naming a route, an action or a command that no longer
    exists fails as stale.

    Kills: dropping the credential route from the host-command map.
    """
    from vaibify.cli.main import main
    from vaibify.gui import actionCatalog, researcherActions
    setRoutes = _fsetCollectAllStateMutatingRoutes()
    setAgent = {
        (dictEntry["sMethod"], dictEntry["sPath"])
        for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
        if dictEntry["sMethod"] != "WS"
    }
    dictClasses = {
        "LIST_RESEARCHER_ACTIONS": {
            (dictEntry["sMethod"], dictEntry["sPath"])
            for dictEntry in researcherActions.LIST_RESEARCHER_ACTIONS},
        "DICT_ROUTE_TO_HOST_COMMAND": set(
            researcherActions.DICT_ROUTE_TO_HOST_COMMAND),
        "SET_GUI_ONLY_ROUTES": set(researcherActions.SET_GUI_ONLY_ROUTES),
    }
    listViolations = []
    for tRoute in sorted(setRoutes - setAgent):
        listHomes = [sName for sName, setMembers in dictClasses.items()
                     if tRoute in setMembers]
        if len(listHomes) != 1:
            listViolations.append(
                f"{tRoute[0]} {tRoute[1]} has {len(listHomes)} CLI homes "
                f"{listHomes}; it needs exactly one")
    for sName, setMembers in dictClasses.items():
        for tRoute in sorted(setMembers - (setRoutes - setAgent)):
            listViolations.append(
                f"{sName} names {tRoute[0]} {tRoute[1]}, which is not a "
                f"mutating route outside the agent catalog")
    setCommands = set(main.commands)
    for tRoute, sCommand in researcherActions.DICT_ROUTE_TO_HOST_COMMAND.items():
        if sCommand not in setCommands:
            listViolations.append(
                f"{tRoute} maps to 'vaibify {sCommand}', which is not a "
                f"command")
    setAgentPipeline = {
        dictEntry["sPath"] for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
        if dictEntry["sMethod"] == "WS"}
    setGuiPipeline = _fsetCollectGuiPipelineActions()
    dictWs = researcherActions.DICT_WS_ACTION_TO_HOST_COMMAND
    for sAction in sorted(setGuiPipeline - setAgentPipeline - set(dictWs)):
        listViolations.append(
            f"the page sends pipeline action {sAction!r}, which has no "
            f"CLI equivalent")
    for sAction, sCommand in dictWs.items():
        if sAction not in setGuiPipeline or sCommand not in setCommands:
            listViolations.append(
                f"DICT_WS_ACTION_TO_HOST_COMMAND entry {sAction!r} -> "
                f"{sCommand!r} is stale")
    assert listViolations == [], (
        "Dashboard actions without exactly one command-line equivalent:\n  "
        + "\n  ".join(listViolations))


def testEveryCatalogActionHasCliCommand():
    """Every catalog action must be reachable from the host CLI.

    ``LIST_AGENT_ACTIONS`` is the inventory of what a researcher can do
    from the dashboard, and ``vaibify do`` is generated from it, so a
    researcher can drive the same actions from a script. An entry the
    generator cannot dispatch — an unsupported transport, a path
    placeholder no CLI argument supplies — would otherwise disappear
    from the CLI in silence while the dashboard kept the button. The
    escape hatch is ``SET_ACTIONS_WITHOUT_CLI``, which must name real
    actions and carry a written rationale.

    WHAT THIS DOES AND DOES NOT PROVE. Because ``vaibify do`` is
    *generated* from the catalog, a well-formed entry on a supported
    transport gets a command automatically, and this test passes for it
    by construction. Verified: adding a fake POST action leaves this
    green. So it is a tripwire on the GENERATOR, not evidence that any
    particular action works end to end. What it genuinely catches, both
    confirmed by running:

    * an entry on a transport the generator does not implement (a PATCH
      entry fails here), and
    * an entry whose path carries a placeholder no CLI argument can
      bind (``/api/x/{sTotallyUnknownThing}`` fails here).

    Proof that an action actually reaches the hub and does the right
    thing comes from driving it against a live hub, not from here.
    """
    from vaibify.cli.actionCommands import (
        SET_ACTIONS_WITHOUT_CLI, fnDoCommand, flistArgumentPlaceholders,
    )
    from vaibify.gui import actionCatalog
    listViolations = []
    setCatalogNames = set()
    for dictEntry in actionCatalog.LIST_AGENT_ACTIONS:
        sName = dictEntry["sName"]
        setCatalogNames.add(sName)
        if sName in SET_ACTIONS_WITHOUT_CLI:
            continue
        commandAction = fnDoCommand.commands.get(sName)
        if commandAction is None:
            listViolations.append(
                f"{sName} ({dictEntry['sMethod']} {dictEntry['sPath']}) "
                f"has no 'vaibify do' command and is not in "
                f"SET_ACTIONS_WITHOUT_CLI"
            )
            continue
        setParameterNames = {
            parameter.name for parameter in commandAction.params
        }
        for sPlaceholder in flistArgumentPlaceholders(dictEntry):
            if sPlaceholder.lower() not in setParameterNames:
                listViolations.append(
                    f"{sName}: path placeholder {sPlaceholder} has no "
                    f"CLI argument"
                )
    for sExempt in sorted(SET_ACTIONS_WITHOUT_CLI - setCatalogNames):
        listViolations.append(
            f"SET_ACTIONS_WITHOUT_CLI names {sExempt!r}, which is not a "
            f"catalog action"
        )
    assert listViolations == [], (
        "Catalog actions unreachable from the host CLI:\n  "
        + "\n  ".join(listViolations)
    )


def testGeneratedActionsSendFieldsOnTheTransportTheRouteReads():
    """Every query parameter a catalog route declares is in saQueryFields.

    A generated action used to send all its caller fields as a JSON
    body. FastAPI reads a query parameter from the query string only, so
    a field aimed at one arrived nowhere and the parameter silently took
    its default: ``get-host-log-tail iLines=50`` returned 200 lines
    while the catalog's own description advertised the argument, and
    ``write-file ... sWorkdir=/x`` wrote relative to somewhere else.
    Silently doing something other than what was asked is the worst
    shape of all -- there is nothing to notice.

    The route signature is the authority here, not the catalog: this
    reads each action's endpoint and requires every parameter that is
    neither a path placeholder nor a request/body object to be declared
    in ``saQueryFields``. A route that grows one fails the build.
    """
    import inspect
    from unittest.mock import patch

    from pydantic import BaseModel
    from fastapi.routing import APIRoute

    from vaibify.gui import pipelineServer
    from vaibify.gui.actionCatalog import LIST_AGENT_ACTIONS
    from tests.testAgentLaneEnforcement import MockDockerConnection

    with patch.object(
        pipelineServer, "_fconnectionCreateDocker", MockDockerConnection,
    ):
        app = pipelineServer.fappCreateApplication(
            sWorkspaceRoot="/workspace", sTerminalUserArg="testuser",
        )
    dictRoutesByKey = {}
    for route in app.routes:
        if isinstance(route, APIRoute):
            for sMethod in route.methods:
                dictRoutesByKey[(sMethod, route.path)] = route

    listUndeclared = []
    for dictEntry in LIST_AGENT_ACTIONS:
        if dictEntry["sMethod"] == "WS":
            continue
        route = dictRoutesByKey.get(
            (dictEntry["sMethod"], dictEntry["sPath"]),
        )
        if route is None:
            continue
        setDeclared = set(dictEntry.get("saQueryFields") or ())
        for sName, parameter in inspect.signature(
            route.endpoint,
        ).parameters.items():
            if _fbParameterIsPathPlaceholder(sName, route.path):
                continue
            if _fbParameterIsNotAQueryField(sName, parameter, BaseModel):
                continue
            if sName not in setDeclared:
                listUndeclared.append(
                    f"{dictEntry['sName']} -> {sName}"
                )
    assert listUndeclared == [], (
        f"these catalog actions send a field the route reads from the "
        f"QUERY string as a JSON body, so it is silently ignored; "
        f"declare each in the entry's saQueryFields: {listUndeclared}"
    )


def _fbParameterIsPathPlaceholder(sName, sPath):
    """Return True when the parameter fills a path placeholder."""
    return f"{{{sName}}}" in sPath or f"{{{sName}:" in sPath


def _fbParameterIsNotAQueryField(sName, parameter, typeBaseModel):
    """Return True for parameters FastAPI does not read from the query."""
    from fastapi import Request, Response, WebSocket

    annotation = parameter.annotation
    if annotation in (Request, Response, WebSocket, dict):
        return True
    if sName in ("request", "response", "websocket", "background_tasks"):
        return True
    if isinstance(annotation, type) and issubclass(
        annotation, typeBaseModel,
    ):
        return True
    # Optional[SomeModel] and other typing constructs: a body model
    # wrapped in Optional keeps the model in its arguments.
    return any(
        isinstance(objArgument, type)
        and issubclass(objArgument, typeBaseModel)
        for objArgument in getattr(annotation, "__args__", ())
    )


def testGeneratedActionsNeverShadowTopLevelCommands():
    """Generated action commands must stay nested under ``vaibify do``.

    Several catalog names mean something different from the top-level
    command they resemble — ``vaibify push`` copies host files into the
    container, while the ``push-to-github`` action is the Level-2
    publication flow. Click's ``add_command`` overwrites silently, so a
    generator that registered flat would replace a hand-written command
    with no error at all.
    """
    from vaibify.cli.actionCommands import fnDoCommand
    from vaibify.cli.main import main
    from vaibify.gui import actionCatalog
    setCatalogNames = {
        dictEntry["sName"]
        for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
    }
    setShadowed = setCatalogNames & set(main.commands)
    assert setShadowed == set(), (
        "Catalog actions registered as top-level commands: "
        + ", ".join(sorted(setShadowed))
    )
    assert main.commands.get("do") is fnDoCommand, (
        "The generated action group must be registered as 'vaibify do'"
    )


def testHostHashRouteIsNeverAgentInvokable():
    """The personal-layer hash route must never look agent-safe.

    The route reads an arbitrary host file and returns its SHA-256 +
    byte count; agent-invokable, that is a hash oracle over host
    files (a compromised in-container agent could confirm guesses
    about credentials or dotfiles byte-for-byte). The route must stay
    in ``SET_INTENTIONALLY_EXCLUDED_PATHS``, must never gain a
    ``LIST_AGENT_ACTIONS`` entry, and its live handler must carry no
    ``@ffnAgentAction`` marker.
    """
    from vaibify.gui import actionCatalog
    sHashPath = "/api/workflow/{sContainerId}/personal-layer/hash"
    assert ("POST", sHashPath) in (
        actionCatalog.SET_INTENTIONALLY_EXCLUDED_PATHS
    )
    listCatalogHits = [
        dictEntry["sName"]
        for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
        if dictEntry.get("sPath") == sHashPath
    ]
    assert listCatalogHits == [], (
        "The host-file hash route must never appear in "
        f"LIST_AGENT_ACTIONS (found: {listCatalogHits})"
    )
    app = _fappBuildApplication()
    for sMethod, sPath, fnEndpoint in (
        _flistCollectAppStateMutatingRoutes(app)
    ):
        if sPath == sHashPath:
            assert getattr(
                fnEndpoint, "_sAgentActionName", None,
            ) is None, (
                "The host-file hash handler must not carry an "
                "@ffnAgentAction marker"
            )


_SET_APPROVED_LIST_MODIFIED_WRITERS = frozenset({
    # Only these functions may assign directly to
    # dictVerification['listModifiedFiles']. The first is the
    # invalidator (which normalizes via flistNormalizeModifiedFiles
    # before writing); the second is the one-shot loader migration
    # that rewrites legacy abs paths in place; the third is the
    # step-rename cascade, which moves each entry to the renamed
    # directory and normalizes the result the same way; the fourth
    # drops entries the step's newest test run vouches for by content,
    # and normalizes what it keeps.
    "_fnInvalidateStepFiles",
    "fbMigrateModifiedFilesToRepoRelative",
    "fnMoveVerificationPaths",
    "fbDropContentVouchedModifications",
})


_SET_VERIFICATION_DICT_NAMES = frozenset({
    "dictVerification", "dictVerify", "dictV",
})


def _flistFindListModifiedAssignmentSites(treeAst):
    """Return [(functionName, lineNumber)] for every subscript assignment
    to ``<verificationDict>['listModifiedFiles']`` in the AST, scoped
    to the enclosing function. The receiver must be a bare Name in
    ``_SET_VERIFICATION_DICT_NAMES`` to avoid matching unrelated keys
    like ``dictResult['listModifiedFiles']`` used elsewhere.
    """
    listSites = []
    for node in ast.walk(treeAst):
        if not isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            continue
        for nodeInner in ast.walk(node):
            if not isinstance(nodeInner, ast.Assign):
                continue
            for nodeTarget in nodeInner.targets:
                if not isinstance(nodeTarget, ast.Subscript):
                    continue
                if not isinstance(nodeTarget.value, ast.Name):
                    continue
                if nodeTarget.value.id not in (
                    _SET_VERIFICATION_DICT_NAMES
                ):
                    continue
                sliceNode = nodeTarget.slice
                sKey = None
                if isinstance(sliceNode, ast.Constant):
                    sKey = sliceNode.value
                if sKey == "listModifiedFiles":
                    listSites.append((node.name, nodeInner.lineno))
    return listSites


def _fbCallsHelperOnReturnedKey(treeAst, sFunctionName, sHelperName):
    """Return True if `sFunctionName` returns a dict whose ``dictModTimes``
    value is the result of a ``sHelperName(...)`` call.
    """
    for node in ast.walk(treeAst):
        bMatch = isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef),
        ) and node.name == sFunctionName
        if not bMatch:
            continue
        for nodeReturn in ast.walk(node):
            if not isinstance(nodeReturn, ast.Return):
                continue
            if not isinstance(nodeReturn.value, ast.Dict):
                continue
            for keyNode, valueNode in zip(
                nodeReturn.value.keys,
                nodeReturn.value.values,
            ):
                if not isinstance(keyNode, ast.Constant):
                    continue
                if keyNode.value != "dictModTimes":
                    continue
                if not isinstance(valueNode, ast.Call):
                    continue
                fnNode = valueNode.func
                if isinstance(fnNode, ast.Name):
                    if fnNode.id == sHelperName:
                        return True
                if isinstance(fnNode, ast.Attribute):
                    if fnNode.attr == sHelperName:
                        return True
    return False


def testWireFormatPathsAreRepoRelative():
    """`_fdictFetchOutputStatus` must convert dictModTimes via the contract.

    The path-contract module owns the abs->repo-relative translation
    at every wire boundary. This test asserts that the routes module
    imports the helper *and* uses it on the dictModTimes key of the
    returned status dict. It also asserts fileStatusManager imports
    the contract so the invalidator can normalize listModifiedFiles.
    """
    sRoutesPath = ROUTES_DIR / "pipelineRoutes.py"
    sFileStatusPath = GUI_DIR / "fileStatusManager.py"
    sRoutesSource, treeRoutes = ftParseFile(sRoutesPath)
    sFileStatusSource = fsReadSource(sFileStatusPath)
    assert "from ..pathContract import" in sRoutesSource, (
        "pipelineRoutes.py must import from pathContract for "
        "wire-format conversion"
    )
    assert "from .pathContract import" in sFileStatusSource, (
        "fileStatusManager.py must import from pathContract for "
        "listModifiedFiles normalization"
    )
    bUsesHelper = _fbCallsHelperOnReturnedKey(
        treeRoutes,
        "_fdictFetchOutputStatus",
        "fdictAbsKeysToRepoRelative",
    )
    assert bUsesHelper, (
        "_fdictFetchOutputStatus must wrap dictModTimes with "
        "fdictAbsKeysToRepoRelative before returning it"
    )
    listViolations = []
    for pathModule in sorted(GUI_DIR.rglob("*.py")):
        _, treeModule = ftParseFile(pathModule)
        for sFunction, iLine in _flistFindListModifiedAssignmentSites(
            treeModule,
        ):
            if sFunction in _SET_APPROVED_LIST_MODIFIED_WRITERS:
                continue
            listViolations.append(
                f"{pathModule.relative_to(REPO_ROOT)}:{iLine} "
                f"in {sFunction} assigns dictVerification["
                f"'listModifiedFiles'] outside the approved helpers "
                f"({sorted(_SET_APPROVED_LIST_MODIFIED_WRITERS)}); "
                f"route all writes through flistNormalizeModifiedFiles."
            )
    assert not listViolations, (
        "listModifiedFiles write-contract violated:\n  "
        + "\n  ".join(listViolations)
    )


_SET_STEP_LABEL_HELPERS = frozenset({
    "fdictStepWithLabel",
    "flistStepsWithLabels",
    "fdictWorkflowWithLabels",
})


def testStepPayloadsCarrySLabel():
    """Step payloads on the wire must route through a label decorator.

    User-facing identity for steps is the label (A09, I01); the index
    is a 0-based internal handle. The pipelineUtils module exposes
    three non-mutating decorators that attach ``sLabel`` to a shallow
    copy of the step dict(s) before serialization. Routes that
    emit step data must reach a decorator somewhere in their return
    path — a bare ``return dictWorkflow["listSteps"]`` or
    ``return dictWorkflow`` from a step-emitting route silently drops
    ``sLabel`` and reintroduces the label-translation bug class.
    """
    sStepRoutesSource = fsReadSource(ROUTES_DIR / "stepRoutes.py")
    assert "flistStepsWithLabels" in sStepRoutesSource, (
        "stepRoutes.py must import and use flistStepsWithLabels "
        "for listSteps responses"
    )
    assert "fdictStepWithLabel" in sStepRoutesSource, (
        "stepRoutes.py must import and use fdictStepWithLabel "
        "for single-step responses"
    )
    assert 'return dictWorkflow["listSteps"]' not in sStepRoutesSource, (
        "stepRoutes.py returns a bare listSteps payload without "
        "sLabel; route through flistStepsWithLabels instead"
    )
    sPipelineServerSource = fsReadSource(
        GUI_DIR / "pipelineServer.py",
    )
    assert "fdictWorkflowWithLabels" in sPipelineServerSource, (
        "pipelineServer.py's fdictHandleConnect must decorate the "
        "workflow payload with fdictWorkflowWithLabels so every "
        "step reaching the client carries sLabel"
    )


def testDepsExpandedShowsStepStatusAndUpToDateAxes():
    """Per-dep expansion shows two axes, and the page judges neither.

    Every dependency in the expanded Dependencies row renders two
    sub-axes: Step Status (does the upstream step hold Level 1) and
    Up to date (did this step use the upstream files as they are now).
    Both are the hub's verdicts, shipped on the poll as
    ``dictDependencyEdgesByStep``: the page once computed "Timing"
    itself from file times, the upstream step's test files included, a
    rule the Level 1 gate never had, so the badge and the gate could
    disagree.

    ``ftComputeDepAxisStates`` in ``scriptApplication.js`` reads one
    edge's verdict; ``fsRenderDepAxisRow`` in ``scriptStepRenderer.js``
    owns the rendering. The per-dep breakdown replaces the earlier
    floating ``"Dependencies failing"`` / ``"Upstream step outputs
    changed"`` lines inside the verification block -- those must not
    reappear.
    """
    sAppSource = fsReadSource(STATIC_DIR / "scriptApplication.js")
    assert "function ftComputeDepAxisStates" in sAppSource, (
        "scriptApplication.js must define ftComputeDepAxisStates "
        "with the step-status and up-to-date sub-axes of one edge"
    )
    assert "function fbAnyDepTimingStale" in sAppSource, (
        "scriptApplication.js must derive the staleness signal for "
        "the ⚠ warning badge from the per-dep verdicts, not from the "
        "sticky bUpstreamModified flag on the page's copy of the step"
    )
    assert "dictDependencyEdgesByStep" in sAppSource, (
        "The dependency axes must be read from the hub's edge "
        "verdicts on the poll"
    )
    for sPageSideComparison in (
        "_fsComputeDepLineageTiming", "dictTestSourceMtimeByStep",
        "iMyOutputMtime",
    ):
        assert sPageSideComparison not in sAppSource, (
            "The page must not compare file times to judge a "
            "dependency; found " + sPageSideComparison
        )
    sRendererSource = fsReadSource(
        STATIC_DIR / "scriptStepRenderer.js",
    )
    assert "fsRenderDepAxisRow" in sRendererSource, (
        "scriptStepRenderer.js must render a sub-row per axis "
        "(Step Status and Up to date) inside each dep-item"
    )
    assert "Step Status" in sRendererSource, (
        "Deps expansion must label the step-passing sub-axis "
        "as 'Step Status'"
    )
    assert '"Up to date"' in sRendererSource, (
        "Deps expansion must label the content sub-axis "
        "as 'Up to date'"
    )
    assert "after my output" not in sRendererSource, (
        "The renderer must not compose a sentence about a stale "
        "dependency; the hub's sentence is the one shown"
    )
    assert "Dependencies failing" not in sRendererSource, (
        "The floating 'Dependencies failing' line must not reappear "
        "in the verification block — the per-dep expansion now "
        "explains the aggregate"
    )
    assert "Upstream step outputs changed" not in sRendererSource, (
        "The floating 'Upstream step outputs changed' line must not "
        "reappear in the verification block — see the per-dep axes"
    )


_TUPLE_LIVENESS_FIELDS = (
    "iRunnerPid",
    "sLastHeartbeat",
    "sFailureReason",
)


def testPipelineStateCarriesLivenessFields():
    """``pipeline_state.json`` must carry the runner-liveness contract.

    The dashboard's "running" badge depends on three fields written by
    every fresh state file: ``iRunnerPid`` (diagnostic stamp of the
    runner process), ``sLastHeartbeat`` (the truth signal that the
    poll endpoint uses to detect a vanished runner), and
    ``sFailureReason`` (populated by the poll-side reconciler when it
    flips ``bRunning`` to False on a stale heartbeat). Dropping any of
    them silently reintroduces the "dashboard says running for 2
    hours after the runner died" failure mode.
    """
    sPipelineStateSource = fsReadSource(GUI_DIR / "pipelineState.py")
    for sField in _TUPLE_LIVENESS_FIELDS:
        assert f'"{sField}"' in sPipelineStateSource, (
            f"pipelineState.fdictBuildInitialState must include "
            f"'{sField}' in the schema; the dashboard's runner-liveness "
            f"contract depends on it."
        )
    # The runner side must stamp its PID and the poll side must
    # reconcile on stale heartbeat — both load-bearing modules must
    # at least reference the schema fields and the stale-detection
    # helper.
    sPipelineRunnerSource = fsReadSource(GUI_DIR / "pipelineRunner.py")
    assert "iRunnerPid" in sPipelineRunnerSource, (
        "pipelineRunner must stamp iRunnerPid into the initial state "
        "(use os.getpid() in fdictBuildInitialState)."
    )
    assert "_fnRunHeartbeatLoop" in sPipelineRunnerSource, (
        "pipelineRunner must spawn a heartbeat loop; without it the "
        "poll endpoint cannot detect a vanished runner."
    )
    assert "fbHeartbeatIsStale" in sPipelineStateSource, (
        "pipelineState.fdictReadReconciledState must call "
        "fbHeartbeatIsStale to reconcile a vanished runner; without "
        "this branch the always-on watchdog cannot flip bRunning."
    )
    sPipelineRoutesSource = fsReadSource(
        ROUTES_DIR / "pipelineRoutes.py",
    )
    assert "fdictReadReconciledState" in sPipelineRoutesSource, (
        "pipelineRoutes.fdictGetPipelineState must delegate to "
        "pipelineState.fdictReadReconciledState so the /state endpoint "
        "and every other state reader share one reconciliation path."
    )


def testContainerUserUidIsOneThousand():
    """Dockerfile must pin the container user to UID 1000.

    The credential keyring volume is owned by UID 1000. If a future
    Dockerfile edit changed the container user's UID, the volume's
    keyring files would become unreadable across rebuilds and the
    user would silently lose stored Overleaf and Zenodo tokens.
    Defense-in-depth for audit finding F-R-07.

    SCOPE: the DOCKER leg only, and the scope is pinned rather than
    assumed. The uid-1000 contract binds the container image's user to
    the keyring volume and to the tar-write default
    (``testFnWriteFileDefaultsToContainerUserOwnership``); a host-mode
    connection (``vaibify/host/``) runs as the invoking host user, has
    no image, and must never inherit a hard-coded uid — its guardrails
    live in ``tests/testHostSubprocessConfinement.py``. The scan below
    pins the scope: the ONE ``useradd`` in the package's Dockerfiles is
    the base image's, so an agent-overlay or future host-leg Dockerfile
    minting a differently-numbered user fails here instead of sitting
    silently outside this invariant.
    """
    listUseraddFiles = sorted(
        str(pathFile.relative_to(REPO_ROOT))
        for pathFile in PACKAGE_DIR.rglob("Dockerfile*")
        if "__pycache__" not in pathFile.parts
        and "useradd" in fsReadSource(pathFile)
    )
    assert listUseraddFiles == ["vaibify/containerImage/Dockerfile"], (
        f"user creation happens in {listUseraddFiles}; this invariant "
        f"pins the uid of the ONE useradd in the base image. A second "
        f"Dockerfile creating a user is outside its reach — pin that "
        f"user's uid with its own invariant before extending this list."
    )
    sDockerfile = fsReadSource(
        REPO_ROOT / "vaibify" / "containerImage" / "Dockerfile",
    )
    matchUseradd = re.search(
        r"useradd\s+-m\s+-s\s+/bin/bash\s+-u\s+1000\s+\$\{CONTAINER_USER\}",
        sDockerfile,
    )
    assert matchUseradd, (
        "Dockerfile must create the container user with "
        "'useradd -m -s /bin/bash -u 1000 ${CONTAINER_USER}' so "
        "the credentials volume's UID 1000 ownership stays valid "
        "across rebuilds (audit finding F-R-07)."
    )


def testContainerImageInstallsTheHelperCommandDependencies():
    """The image must pip-install what vaibify's OWN container code imports.

    Since 2026-10-29 no Zenodo call runs in the container. The one
    vaibify-authored program that still imports a third-party module
    there is the keyring typed read (``DockerConnection`` reads a token
    an older container holds, to move it out to the host), and
    ``keyring`` is a vaibify dependency, never the project's: for months
    the Dockerfile installed nothing a project did not happen to
    require itself, and the ``ModuleNotFoundError`` surfaced to the
    researcher as a token problem.

    Both halves are asserted: the source still exerts the force (it
    imports the module), and the Dockerfile still supplies it with an
    explicit install. Either half changing alone fails here.
    """
    sConnectionSource = fsReadSource(
        PACKAGE_DIR / "docker" / "dockerConnection.py",
    )
    assert "import keyring,sys" in sConnectionSource, (
        "the keyring typed read no longer imports keyring; update this "
        "invariant to whatever its transport now is, and check the "
        "Dockerfile installs it"
    )
    sDockerfileSource = fsReadSource(
        PACKAGE_DIR / "containerImage" / "Dockerfile",
    )
    sInstallLines = " ".join(
        sLine for sLine in sDockerfileSource.splitlines()
        if "pip install" in sLine
    )
    assert re.search(r"\bkeyring\b", sInstallLines), (
        "the Dockerfile has no explicit 'pip install keyring' while "
        "vaibify's keyring typed read imports it -- the package is then "
        "present only when the researcher's own requirements pull it "
        "in, and a token an older container holds cannot be moved out"
    )


def testManifestWriterKnowsEverySaPathListInGuiSource():
    """Every ``sa<Word>Files`` literal referenced by gui/repro source code
    must appear in ``manifestWriter._OUTPUT_KEYS``.

    Catches the failure mode the hard-coded sibling test cannot: a
    future contributor extends ``workflow.json`` with a new path-list
    key (e.g. ``saArchiveFiles``), wires it into the workflow loader,
    but forgets to teach the manifest writer about it. Without this
    invariant, third parties run ``sha256sum -c MANIFEST.sha256``,
    every listed entry passes, and they conclude the reproduction is
    bit-perfect — even though the new artefacts were never tracked.
    """
    from vaibify.reproducibility import manifestWriter
    setKnownKeys = set(manifestWriter._OUTPUT_KEYS)
    setReferencedKeys = _fsetCollectSaFilesLiterals()
    setOutputKeys = setReferencedKeys - SET_NON_OUTPUT_SA_FILES_KEYS
    listMissing = sorted(setOutputKeys - setKnownKeys)
    assert listMissing == [], (
        f"manifestWriter._OUTPUT_KEYS is missing path-list keys "
        f"referenced elsewhere in source: {listMissing}. Either add "
        f"them to _OUTPUT_KEYS in vaibify/reproducibility/"
        f"manifestWriter.py, or add them to "
        f"SET_NON_OUTPUT_SA_FILES_KEYS in this test if they are "
        f"inputs / runtime-derived fields."
    )


_REGEX_SA_FILES_LITERAL = re.compile(r'["\'](sa[A-Z][A-Za-z]*Files)["\']')


# sa*Files keys that are NOT workflow-declared outputs and therefore must
# not appear in MANIFEST.sha256. Inputs are consumed not produced; resolved
# fields are runtime-decorated views, not declarations. Each entry is
# annotated with where it lives so a future contributor can audit quickly.
SET_NON_OUTPUT_SA_FILES_KEYS = {
    # Step-level raw-input declaration (Input Data block). Inputs are
    # consumed, not produced, so they never belong in _OUTPUT_KEYS.
    "saInputDataFiles",
    # stepRoutes decorates the response with a resolved view of the
    # step's outputs; this is a runtime projection, not a declaration.
    "saResolvedOutputFiles",
    # Historical key names that survive only inside workflowMigrations
    # (pre-v8 documents used saDataFiles for output data and
    # saOutputFiles as a legacy general-outputs bucket; the v7->v8
    # migrator merges both into saOutputDataFiles). Migration code must
    # keep reading the old names; the manifest never sees them.
    "saDataFiles",
    "saOutputFiles",
}


def _fsetCollectSaFilesLiterals():
    """Scan every Python module under vaibify/ for ``sa<Word>Files`` literals.

    Walking the whole package (not just ``gui/`` and ``reproducibility/``)
    catches a future contributor who introduces a new path-list key in
    ``vaibify/cli/``, ``vaibify/config/``, ``vaibify/docker/``, or
    ``vaibify/testing/`` without teaching the manifest writer about it.
    Build-artifact and vendored directories are excluded via
    ``SET_EXCLUDED_SCAN_DIRECTORY_FRAGMENTS`` (which already covers
    ``tests/``, ``templates/``, ``docs/``, and the usual caches).
    """
    setLiterals = set()
    pathRoot = REPO_ROOT / "vaibify"
    for pathPy in pathRoot.rglob("*.py"):
        sPosix = pathPy.as_posix()
        if any(s in sPosix for s in
               SET_EXCLUDED_SCAN_DIRECTORY_FRAGMENTS):
            continue
        sSource = fsReadSource(pathPy)
        for matchOne in _REGEX_SA_FILES_LITERAL.finditer(sSource):
            setLiterals.add(matchOne.group(1))
    return setLiterals


def testConftestTemplateHasVersionStamp():
    """Every generated conftest source carries a version sentinel.

    The dashboard's connect-time refresh helper compares the embedded
    ``# vaibify-conftest-version:`` line against
    ``S_CONFTEST_VERSION`` to decide whether to rewrite stale copies
    on a researcher's host. Bumping the constant without updating the
    template builder (or vice versa) silently breaks the refresh
    path; this invariant catches that drift.
    """
    from vaibify.gui import conftestManager
    sExpectedStamp = (
        "# vaibify-conftest-version: "
        + conftestManager.S_CONFTEST_VERSION
    )
    sBuilt = conftestManager.fsBuildConftestSource("/x")
    assert sExpectedStamp in sBuilt, (
        "fsBuildConftestSource('/x') must embed "
        f"{sExpectedStamp!r}; otherwise the refresh helper cannot "
        "detect that an installed copy is current."
    )
    sBareTemplate = conftestManager.fsConftestContent()
    assert sExpectedStamp in sBareTemplate, (
        "fsConftestContent() must embed the version stamp too so "
        "the template shipped to /usr/share/vaibify/ stays in sync."
    )


# ---------------------------------------------------------------------
# One derivation of the interactive flag.
#
# ``bInteractive`` decides a step's label, and the label is what the
# researcher speaks and what an agent-issued command resolves. Truthiness
# (``if step.bInteractive``), equality (``=== true``) and the normalizing
# classifier DISAGREE on ``null``, on the string ``"false"`` and on an
# absent key, so a second reader silently answers about a DIFFERENT step
# than the ladder shows. ``pipelineUtils.fbStepIsInteractive`` and its JS
# mirror are the only readers of the raw field; everything else asks them.
# ---------------------------------------------------------------------

# ``pipelineUtils`` holds the classifier itself; ``workflowMigrations``
# is the load-time coercion that normalizes a legacy value exactly once.
SET_RAW_INTERACTIVE_EXEMPT_PYTHON_FILES = {
    "pipelineUtils.py",
    "workflowMigrations.py",
}

# ``scriptUtilities.js`` holds the JS mirror of the classifier.
SET_RAW_INTERACTIVE_EXEMPT_JS_FILES = {
    "scriptUtilities.js",
}

_REGEX_RAW_INTERACTIVE_PYTHON = re.compile(
    r"""\.get\(\s*["']bInteractive["']|\[\s*["']bInteractive["']\s*\]"""
)

_REGEX_RAW_INTERACTIVE_JS = re.compile(r"\.bInteractive\b")


def _flistFindRawInteractiveReads(pathFile, regexRawRead):
    """Return 'name:line: text' for each raw read of the persisted flag."""
    listHits = []
    for iNumber, sLine in enumerate(
        fsReadSource(pathFile).splitlines(), start=1,
    ):
        if regexRawRead.search(sLine):
            listHits.append(f"{pathFile.name}:{iNumber}: {sLine.strip()}")
    return listHits


def testInteractiveFlagHasExactlyOneClassifier():
    """No module reads ``bInteractive`` raw; all ask the classifier.

    Six JavaScript sites classified by truthiness while every other
    reader classified by ``=== true``, and three Python sites read the
    raw field with a ``False`` default. Those rules disagree on values
    the field really takes -- ``null`` is the natural absent value of
    the ``Optional[bool]`` API field, and the in-container agent edits
    ``project.json`` by hand -- so the runner, the CLI, the clean-outputs
    builder and the ladder could each answer about a different step.

    Adding a new raw read is the regression this forbids: call
    ``pipelineUtils.fbStepIsInteractive`` in Python and
    ``VaibifyUtilities.fbStepIsInteractive`` in JavaScript instead.
    """
    listOffenders = []
    for pathFile in sorted((REPO_ROOT / "vaibify").rglob("*.py")):
        if pathFile.name in SET_RAW_INTERACTIVE_EXEMPT_PYTHON_FILES:
            continue
        listOffenders += _flistFindRawInteractiveReads(
            pathFile, _REGEX_RAW_INTERACTIVE_PYTHON,
        )
    for pathFile in sorted(STATIC_DIR.glob("*.js")):
        if pathFile.name in SET_RAW_INTERACTIVE_EXEMPT_JS_FILES:
            continue
        listOffenders += _flistFindRawInteractiveReads(
            pathFile, _REGEX_RAW_INTERACTIVE_JS,
        )
    assert listOffenders == [], (
        "These sites read the persisted bInteractive field directly "
        "instead of asking the single classifier "
        "(pipelineUtils.fbStepIsInteractive / "
        "VaibifyUtilities.fbStepIsInteractive). A raw read classifies "
        "null, \"false\" and a missing key differently from the step "
        "ladder, so it can answer about the wrong step:\n  "
        + "\n  ".join(listOffenders)
    )


def testGeneratedConftestTranscribesTheHostStepLabeller():
    """The container conftest carries a COPY of the host label rule.

    The generated conftest runs inside the container, which has no
    vaibify install to import from, so the rule cannot be called across
    the boundary -- the same constraint that makes
    ``introspectionScript.py`` duplicate ``dataLoaders.py``. Transcribing
    ``pipelineUtils``' own source keeps that copy honest: the container
    and the dashboard must produce IDENTICAL labels for every value the
    flag really takes, or a marker written in the container names a
    different step than the badge the researcher sees.

    Executed, not pattern-matched: the generated source is compiled and
    run, and its labeller is compared against the host's.
    """
    from vaibify.gui import conftestManager, pipelineUtils
    sSource = conftestManager.fsBuildConftestSource("/workspace/repo")
    dictNamespace = {}
    exec(compile(sSource, "<generated-conftest>", "exec"), dictNamespace)
    assert "flistComputeAllStepLabels" in dictNamespace, (
        "the generated conftest must define the transcribed labeller; "
        "without it _fsLabelWithinWorkflow falls back to an inline "
        "derivation, which is what the AGENTS.md label trap forbids"
    )
    listFlagValues = [
        True, False, None, "true", "false", "", 0, 1, "0", "yes",
    ]
    listSteps = [
        {"bInteractive": valueFlag} for valueFlag in listFlagValues
    ] + [{"sName": "no flag at all"}]
    listContainerLabels = dictNamespace["flistComputeAllStepLabels"](
        listSteps,
    )
    listHostLabels = pipelineUtils.flistComputeAllStepLabels(listSteps)
    assert listContainerLabels == listHostLabels, (
        "the container conftest labels steps differently from the "
        f"dashboard: container={listContainerLabels} "
        f"host={listHostLabels}. The transcription in "
        "conftestManager._fsTranscribeStepLabelDerivation has drifted "
        "from pipelineUtils."
    )


# The conftest template body lives as a string literal inside
# ``conftestManager.py`` and is exec'd inside containers; treat it as
# exempt by file name. Documentation references that use angle-bracket
# placeholders (e.g. ``<step>.json``) are not matched by the regex
# below, so no other docstring exemption is needed.
SET_FLAT_MARKER_LITERAL_EXEMPT_FILES = {
    "conftestManager.py",
}

_REGEX_FLAT_MARKER_LITERAL = re.compile(
    r"\.vaibify/test_markers/[A-Za-z0-9_.\-]+\.json"
)


def testNoFlatTestMarkerWritesInSource():
    """No module hardcodes the flat ``.vaibify/test_markers/<step>.json`` layout.

    Markers live under ``.vaibify/test_markers/<workflowSlug>/`` so
    two workflows in the same project repo don't clobber each other.
    A literal like ``.vaibify/test_markers/step1.json`` in module
    source reintroduces the flat layout and strands markers when a
    workflow is renamed or split. ``fnMigrateFlatMarkers`` is the
    one place that intentionally walks the flat layout (to move
    legacy files into a slug subdir); it constructs paths
    dynamically, never as a string literal, so it is not caught.
    """
    pathGui = GUI_DIR
    listViolations = []
    for pathFile in pathGui.rglob("*.py"):
        if pathFile.name in SET_FLAT_MARKER_LITERAL_EXEMPT_FILES:
            continue
        sSource = fsReadSource(pathFile)
        for iLineNo, sLine in enumerate(
            sSource.splitlines(), start=1,
        ):
            if _REGEX_FLAT_MARKER_LITERAL.search(sLine):
                listViolations.append(
                    (pathFile.name, iLineNo, sLine.strip())
                )
    assert listViolations == [], (
        "Modules must not write to the flat "
        "`.vaibify/test_markers/<file>.json` layout — use the "
        "per-slug subdir instead:\n"
        + "\n".join(
            f"  {sFile}:{iLine}: {sText}"
            for sFile, iLine, sText in listViolations
        )
    )


# Truth-claim axis keys whose literal assignments must route through
# ``truthDerivation``. Future L2/L3 truths extend this set with one line
# so a new axis becomes invariant-protected the moment its key is added.
SET_TRUTH_CLAIM_AXIS_KEYS = frozenset({
    "sUnitTest",
    "sIntegrity",
    "sQualitative",
    "sQuantitative",
})

# String literals that constitute a truth claim. ``"untested"`` and
# ``"unnecessary"`` are state-machine values, not truth claims, and are
# intentionally absent.
SET_TRUTH_CLAIM_LITERALS = frozenset({
    "passed",
    "passed-from-marker",
    "failed",
})

# Files exempt from the invariant. Only the canonical writer itself is
# allowed to assign these literals to a truth-claim axis.
SET_TRUTH_DERIVATION_EXEMPT_FILES = frozenset({
    "truthDerivation.py",
})


def _flistFindTruthClaimViolations(pathFile, sSource):
    """Return ``[(iLineNo, sKey, sLiteral), ...]`` for one source file."""
    treeAst = ast.parse(sSource, filename=str(pathFile))
    listViolations = []
    for node in ast.walk(treeAst):
        if not isinstance(node, ast.Assign):
            continue
        if not _fbAssignsLiteral(node, SET_TRUTH_CLAIM_LITERALS):
            continue
        for sKey in _flistAssignedAxisKeys(node):
            listViolations.append(
                (node.lineno, sKey, _fsExtractLiteralValue(node.value)),
            )
    return listViolations


def _fbAssignsLiteral(nodeAssign, setLiterals):
    """Return True iff the assignment's RHS is one of the watched string literals."""
    sValue = _fsExtractLiteralValue(nodeAssign.value)
    return sValue in setLiterals


def _fsExtractLiteralValue(nodeValue):
    """Return the string literal value of ``nodeValue`` or '' for non-literals."""
    if isinstance(nodeValue, ast.Constant) and isinstance(
        nodeValue.value, str,
    ):
        return nodeValue.value
    return ""


def _flistAssignedAxisKeys(nodeAssign):
    """Return the set of truth-claim axis keys this assignment writes to."""
    listKeys = []
    for nodeTarget in nodeAssign.targets:
        sKey = _fsSubscriptKey(nodeTarget)
        if sKey in SET_TRUTH_CLAIM_AXIS_KEYS:
            listKeys.append(sKey)
    return listKeys


def _fsSubscriptKey(nodeTarget):
    """Return the string key for ``dict["key"]`` or '' for any other shape."""
    if not isinstance(nodeTarget, ast.Subscript):
        return ""
    nodeSlice = nodeTarget.slice
    if isinstance(nodeSlice, ast.Constant) and isinstance(
        nodeSlice.value, str,
    ):
        return nodeSlice.value
    return ""


def testNoDirectTruthClaimWrites():
    """Truth-claim axes are written only by the canonical truth-derivation module.

    The dashboard's ground truth — whether a step's tests passed, its
    integrity check held, its qualitative/quantitative criteria
    satisfied — must always be derived from observation, never
    asserted by a producer. Direct literal assignments of
    ``"passed"``, ``"passed-from-marker"``, or ``"failed"`` to a
    truth-claim axis key bypass the canonical derivation and let
    a producer claim a truth it cannot observe. ``"untested"`` and
    ``"unnecessary"`` are state-machine values and remain allowed at
    their original sites.

    A future L2/L3 PR extends ``SET_TRUTH_CLAIM_AXIS_KEYS`` with the
    new key (e.g. ``"sGithubSync"``) and the invariant immediately
    protects it; no further test scaffolding is required.
    """
    pathGui = GUI_DIR
    listViolations = []
    for pathFile in pathGui.rglob("*.py"):
        if pathFile.name in SET_TRUTH_DERIVATION_EXEMPT_FILES:
            continue
        sSource = fsReadSource(pathFile)
        for iLineNo, sKey, sLiteral in _flistFindTruthClaimViolations(
            pathFile, sSource,
        ):
            listViolations.append(
                (pathFile.name, iLineNo, sKey, sLiteral),
            )
    assert listViolations == [], (
        "Truth-claim axis writes must go through "
        "``truthDerivation`` so the dashboard reflects observation "
        "not assertion:\n"
        + "\n".join(
            f"  {sFile}:{iLine}: {sKey!r} = {sLit!r}"
            for sFile, iLine, sKey, sLit in listViolations
        )
    )


def testEmptyCommandCategoryIsUnnecessaryAfterLoad():
    """A category with no saCommands is "unnecessary" after the full load.

    Durable regression guard for the schema bug where plot-only steps
    (or any step whose ``saCommands`` list is empty for a given test
    category) had their verification field initialized to ``untested``
    and stayed there forever, wrongly blocking the all-green gate.

    Drives the *full* load pipeline through
    ``fdictLoadWorkflowFromContainer`` — including
    ``_fnLoadAndMergeState``, the derivation hook, and the
    ``fnAttachStepLabels`` step — to prove the hook is wired into the
    load path, not just callable in isolation. A separate unit test of
    ``fbDeriveUnnecessaryVerification`` lives in ``testWorkflowManager``.
    """
    import json
    from unittest.mock import MagicMock
    from vaibify.gui.workflowManager import (
        fdictLoadWorkflowFromContainer,
    )
    dictWorkflowOnDisk = {
        "iWorkflowSchemaVersion": 3,
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "Plot Only",
            "sDirectory": "plotOnly",
            "saPlotCommands": ["python plot.py"],
            "saPlotFiles": ["fig.pdf"],
            "dictTests": {
                "dictIntegrity": {"saCommands": [], "sFilePath": ""},
                "dictQualitative": {
                    "saCommands": [], "sFilePath": "",
                },
                "dictQuantitative": {
                    "saCommands": [], "sFilePath": "",
                    "sStandardsPath": "",
                },
            },
        }],
    }
    dictPersistedState = {
        "iStateSchemaVersion": 1,
        "bArchiveTrackingMigrated": True,
        "dictStepState": {
            "plotOnly": {
                "dictVerification": {
                    "sUnitTest": "untested",
                    "sIntegrity": "untested",
                    "sQualitative": "untested",
                    "sQuantitative": "untested",
                },
            },
        },
    }
    mockDocker = MagicMock()

    def _fFetch(sContainerId, sPath):
        if sPath.endswith(".vaibify/workflows/w.json"):
            return json.dumps(dictWorkflowOnDisk).encode("utf-8")
        if sPath.endswith(".vaibify/state.json"):
            return json.dumps(dictPersistedState).encode("utf-8")
        if sPath.endswith(".vaibify/.gitignore"):
            return b"state.json\n"
        raise FileNotFoundError(sPath)

    def _fExec(_sContainerId, sCommand):
        # The pre-namespace state document above carries no owner, so
        # the migration asks how many projects share the repo and
        # attributes only to a sole occupant. This is a one-project
        # fixture; answering "none" would quarantine the state and this
        # test would fail for a reason unrelated to what it asserts.
        if sCommand.startswith("find "):
            return (0, "/workspace/Project/.vaibify/workflows/w.json")
        return (0, "")

    mockDocker.fbaFetchFile.side_effect = _fFetch
    mockDocker.fnWriteFile.side_effect = lambda *a, **k: None
    mockDocker.ftResultExecuteCommand.side_effect = _fExec
    dictLoaded = fdictLoadWorkflowFromContainer(
        mockDocker, "cid",
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    dictVerify = dictLoaded["listSteps"][0]["dictVerification"]
    for sKey in (
        "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative",
    ):
        assert dictVerify[sKey] == "unnecessary", (
            f"{sKey} stayed {dictVerify[sKey]} — the load pipeline "
            "must wire fbDeriveUnnecessaryVerification so empty-commands "
            "categories surface as 'unnecessary' (green) instead of "
            "'untested' (blocking)."
        )


def testAtLeastLevel1IffAllFourCriteria():
    """``fbAtLeastLevel1`` is True iff every L1 criterion holds.

    Enumerates the 2^5 truth table over the five orthogonal
    criteria (repo present, user approved, timing clean, tests
    passing, input data declared) and asserts the gate fires exactly
    when all five are True. Catches future regressions where someone
    weakens one predicate or adds a sixth without updating the
    composition.
    """
    from vaibify.reproducibility.levelGates import fbAtLeastLevel1
    listCriteria = (
        "bRepo", "bUser", "bTiming", "bTests", "bDeclared",
    )
    for iMask in range(1 << len(listCriteria)):
        dictFlags = {
            sName: bool(iMask & (1 << iBit))
            for iBit, sName in enumerate(listCriteria)
        }
        dictVerification = {
            "sUser": "passed" if dictFlags["bUser"] else "untested",
        }
        if not dictFlags["bTiming"]:
            dictVerification["bUpstreamModified"] = True
        if not dictFlags["bTests"]:
            dictVerification["sUnitTest"] = "failed"
        dictWorkflow = {"listSteps": [{
            "sName": "A", "sDirectory": "A",
            "bNoInputData": dictFlags["bDeclared"],
            "dictVerification": dictVerification,
        }]}
        sRepo = "/workspace/repo" if dictFlags["bRepo"] else ""
        bExpected = all(dictFlags.values())
        bActual = fbAtLeastLevel1(dictWorkflow, sRepo)
        assert bActual is bExpected, (
            f"flags={dictFlags} expected={bExpected} actual={bActual}"
        )


def _fnSeedHashStaleStep(tmp_path, sUnitTestState):
    """Set up a single-step workflow with matching mtime + drifted content."""
    import os
    from vaibify.gui import mtimeCache
    sStepDir = tmp_path / "step1"
    sStepDir.mkdir()
    sBaselinePath = tmp_path / "baseline.json"
    sBaselinePath.write_text("baseline-bytes")
    sBaselineSha = mtimeCache.fsBlobShaForFile(
        str(tmp_path), "baseline.json", {},
    )
    sLivePath = sStepDir / "out.json"
    sLivePath.write_text("drifted-bytes")
    fSharedMtime = 1_700_000_000.0
    os.utime(str(sLivePath), (fSharedMtime, fSharedMtime))
    os.utime(str(sBaselinePath), (fSharedMtime, fSharedMtime))
    dictWorkflow = {
        "sProjectRepoPath": str(tmp_path),
        "listSteps": [{
            "sLabel": "A01",
            "sDirectory": "step1",
            "saOutputDataFiles": ["out.json"],
            "dictVerification": {
                "sUnitTest": sUnitTestState,
                "sIntegrity": sUnitTestState,
                "sQualitative": sUnitTestState,
                "sQuantitative": sUnitTestState,
            },
        }],
    }
    dictMarker = {
        "sDirectory": "step1",
        "sLabel": "A01",
        "iExitStatus": 0,
        "dictOutputHashes": {"step1/out.json": sBaselineSha},
    }
    return dictWorkflow, dictMarker, str(sLivePath), fSharedMtime


def testHashCheckRunsRegardlessOfMtime(tmp_path):
    """Hash drift must invalidate even when output mtime matches baseline.

    Constructs a step whose ``out.json`` retains a baseline mtime (the
    failure mode created by ``shutil.copy2``) but whose content diverges
    from the marker's recorded blob SHA. After one poll cycle, all four
    test axes must drop to ``untested``.
    """
    from vaibify.gui.fileStatusManager import _fdictDetectAndInvalidate

    class _FakeDocker:
        def ftResultExecuteCommand(self, sId, sCmd, sLane=None):
            return (1, "")

        def fbaFetchFile(self, sId, sPath, iMaxBytes=None, sLane=None):
            # The pipeline-state read is a typed read, and the typed-read
            # adapter spells "absent" as FileNotFoundError rather than a
            # non-zero exit code.
            raise FileNotFoundError(sPath)

    def _fnSave(sId, dictWf):
        return

    dictWorkflow, dictMarker, sLivePath, fMtime = _fnSeedHashStaleStep(
        tmp_path, "passed-from-marker",
    )
    sMtime = str(int(fMtime))
    dictNewModTimes = {sLivePath: sMtime}
    dictCtx = {
        "docker": _FakeDocker(),
        "save": _fnSave,
        "dictPreviousModTimes": {"cid": {sLivePath: sMtime}},
    }
    from tests.snapshotProgramHarness import (
        fdictHashStaleFromRealSnapshot,
    )
    _fdictDetectAndInvalidate(
        dictCtx, "cid", dictWorkflow, dictNewModTimes,
        dictVars={"sRepoRoot": str(tmp_path)},
        dictHashStaleByStep=fdictHashStaleFromRealSnapshot(
            dictWorkflow, {0: dictMarker}, str(tmp_path)),
    )
    dictVerify = dictWorkflow["listSteps"][0]["dictVerification"]
    for sKey in (
        "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative",
    ):
        assert dictVerify[sKey] == "untested", (
            f"axis {sKey} should have been invalidated; "
            f"got {dictVerify[sKey]}"
        )


def _fnSeedPlotCoverageFiles(tmp_path):
    """Lay down step1/Plot/fig.pdf and step1/data/out.csv under ``tmp_path``."""
    sStepDir = tmp_path / "step1"
    (sStepDir / "Plot").mkdir(parents=True)
    (sStepDir / "data").mkdir()
    (sStepDir / "Plot" / "fig.pdf").write_text("fig")
    (sStepDir / "data" / "out.csv").write_text("csv")
    return sStepDir


def _fnWritePlotCoverageWorkflow(tmp_path):
    """Write a workflow.json mixing literal + templated outputs under ``tmp_path``."""
    import json as jsonModule
    sWorkflowsDir = tmp_path / ".vaibify" / "workflows"
    sWorkflowsDir.mkdir(parents=True)
    (sWorkflowsDir / "main.json").write_text(jsonModule.dumps({
        "listSteps": [{
            "sDirectory": "step1",
            "saOutputDataFiles": ["data/out.csv", "data/{iteration}.csv"],
            "saPlotFiles": ["Plot/fig.pdf"],
        }],
    }))


def _fdictComputePlotCoverageHashes(tmp_path, sStepDir):
    """Execute the conftest plugin's hasher against ``sStepDir`` and return its dict."""
    from vaibify.gui import conftestManager
    sSource = conftestManager.fsBuildConftestSource(str(tmp_path))
    dictNs = {}
    exec(compile(sSource, "<template>", "exec"), dictNs)
    return dictNs["_fdictComputeOutputHashes"](str(sStepDir))


def testMarkerCoversAllDeclaredOutputs(tmp_path):
    """Every literal saOutputDataFiles / saPlotFiles entry hashes into the marker."""
    sStepDir = _fnSeedPlotCoverageFiles(tmp_path)
    _fnWritePlotCoverageWorkflow(tmp_path)
    dictHashes = _fdictComputePlotCoverageHashes(tmp_path, sStepDir)
    assert "step1/data/out.csv" in dictHashes
    assert "step1/Plot/fig.pdf" in dictHashes
    for sPath in dictHashes:
        assert "{" not in sPath, (
            f"templated path {sPath} leaked into marker hashes"
        )


_TEMPLATES_DIR = REPO_ROOT / "vaibify" / "templates"

# Extensions that signal a token is a file path argument.
_T_PATH_EXTENSIONS = (
    ".json", ".npy", ".csv", ".txt", ".pdf", ".png", ".npz",
    ".jpg", ".jpeg", ".svg", ".h5", ".hdf5", ".nc",
)


def _fbLooksLikeFilePath(sToken):
    """Return True when a command argument resembles a file path."""
    if not sToken or sToken.startswith("-"):
        return False
    if "/" in sToken:
        return True
    sLower = sToken.lower()
    return any(sLower.endswith(sExt) for sExt in _T_PATH_EXTENSIONS)


def _fbPathIsTokenised(sToken, sStepDirectory):
    """Return True when a path argument is wrapped in a known substitution."""
    if "{Step" in sToken or "{sPlotDirectory" in sToken:
        return True
    if "{sFigureType" in sToken:
        return True
    if sStepDirectory and sToken.split("/", 1)[0] == sStepDirectory:
        return True
    return not ("/" in sToken)


def _flistScanCommandForHardcodedPaths(sCommand, sStepDirectory):
    """Return tokens in sCommand that look like un-tokenised cross-step paths."""
    listOffending = []
    for sToken in sCommand.split():
        if not _fbLooksLikeFilePath(sToken):
            continue
        if _fbPathIsTokenised(sToken, sStepDirectory):
            continue
        listOffending.append(sToken)
    return listOffending


def _flistCollectTemplateWorkflows():
    """Return every Project template file under templates/."""
    return sorted(_TEMPLATES_DIR.rglob("project.json"))


def _flistFindTemplateViolations(pathWorkflow):
    """Return (sStepName, sField, sCommand, sToken) tuples for one template."""
    import json as jsonModule
    listViolations = []
    dictWorkflow = jsonModule.loads(pathWorkflow.read_text())
    for dictStep in dictWorkflow.get("listSteps", []):
        sStepDirectory = dictStep.get("sDirectory", "")
        for sField in ("saDataCommands", "saPlotCommands"):
            for sCommand in dictStep.get(sField, []):
                for sToken in _flistScanCommandForHardcodedPaths(
                    sCommand, sStepDirectory,
                ):
                    listViolations.append(
                        (dictStep.get("sName", ""), sField, sCommand, sToken),
                    )
    return listViolations


def testTemplateCommandsUseStepTokens():
    """Vaibify-shipped templates only reference paths via {StepNN.*} tokens.

    The dashboard's dependency parser only sees `{StepNN.varname}`
    tokens; hardcoded cross-step paths break the AICS Level 1
    contract. Enforce the doctrine on every workflow.json under
    `vaibify/templates/`.
    """
    listAllViolations = []
    for pathWorkflow in _flistCollectTemplateWorkflows():
        for tEntry in _flistFindTemplateViolations(pathWorkflow):
            listAllViolations.append((pathWorkflow, *tEntry))
    assert listAllViolations == [], (
        "Hardcoded cross-step paths found in vaibify templates:\n"
        + "\n".join(
            f"  {pathWorkflow.relative_to(REPO_ROOT)} "
            f"[step={sStepName} field={sField}]: "
            f"command={sCommand!r} offending={sToken!r}"
            for pathWorkflow, sStepName, sField, sCommand, sToken
            in listAllViolations
        )
    )


def testTemplateStepDirectoriesHonorTheSlugContract():
    """A shipped template must satisfy the rule it teaches.

    The ``workflow`` template declared ``GenerateSamples`` in a
    directory named ``Sampler`` and ``PlotHistogram`` in ``Plot``,
    both of which the slug contract forbids. Nothing checked the
    templates against it, so every new project from that template
    opened with red ⚠ directory-mismatch errors on both steps --
    a first-run experience that says the tool is broken.
    """
    import json as jsonModule

    from vaibify.gui.pipelineUtils import (
        fbStepDirectoryConforms, fsSlugFromStepName,
    )

    listViolations = []
    for pathWorkflow in _flistCollectTemplateWorkflows():
        dictWorkflow = jsonModule.loads(pathWorkflow.read_text())
        for dictStep in dictWorkflow.get("listSteps", []):
            if fbStepDirectoryConforms(dictStep):
                continue
            listViolations.append((
                pathWorkflow.relative_to(REPO_ROOT),
                dictStep.get("sName", ""),
                dictStep.get("sDirectory", ""),
                fsSlugFromStepName(dictStep.get("sName") or ""),
            ))
    assert listViolations == [], (
        "Shipped templates violate the step-name/directory contract:\n"
        + "\n".join(
            f"  {pathWorkflow} step '{sName}' lives in '{sDirectory}' "
            f"but the contract requires '{sSlug}'"
            for pathWorkflow, sName, sDirectory, sSlug in listViolations
        )
    )


def testTemplateCommandsNameScriptsThatExist():
    """Every script a template's commands invoke must ship with it.

    The ``workflow`` template invoked ``dataGenerateSamples.py`` and
    ``plotHistogram.py``, neither of which existed anywhere in the
    repository. A new project therefore could not run, and no test
    noticed because nothing ever executed a template.
    """
    import json as jsonModule

    listMissing = []
    for pathWorkflow in _flistCollectTemplateWorkflows():
        dictWorkflow = jsonModule.loads(pathWorkflow.read_text())
        for dictStep in dictWorkflow.get("listSteps", []):
            pathStepDirectory = (
                pathWorkflow.parent / dictStep.get("sDirectory", "")
            )
            for sField in ("saDataCommands", "saPlotCommands",
                           "saTestCommands"):
                for sCommand in dictStep.get(sField, []):
                    for sScript in _flistScriptsInCommand(sCommand):
                        if (pathStepDirectory / sScript).is_file():
                            continue
                        listMissing.append((
                            pathWorkflow.relative_to(REPO_ROOT),
                            dictStep.get("sName", ""), sScript,
                        ))
    assert listMissing == [], (
        "Template commands invoke scripts the template does not "
        "ship:\n" + "\n".join(
            f"  {pathWorkflow} step '{sName}': {sScript}"
            for pathWorkflow, sName, sScript in listMissing
        )
    )


def _flistScriptsInCommand(sCommand):
    """Return the .py arguments a command invokes, ignoring options."""
    return [
        sToken for sToken in sCommand.split()
        if sToken.endswith(".py") and not sToken.startswith("-")
        and "{" not in sToken
    ]


def testTemplateCommandsUseSymbolicNotPositionalTokens():
    """Shipped templates use the canonical ``{step:<id>.stem}`` form.

    Positional ``{StepNN.stem}`` tokens are deprecated (they renumber
    on any insert/reorder — the reorder-drops-a-step hazard). Templates
    are seeds for new workflows, so they must ship in the canonical
    symbolic form. Any step referenced symbolically must also carry the
    ``sStepId`` its token names.
    """
    import json as jsonModule
    import re as reModule
    listViolations = []
    for pathWorkflow in _flistCollectTemplateWorkflows():
        dictWorkflow = jsonModule.loads(pathWorkflow.read_text())
        setDeclaredIds = {
            dictStep.get("sStepId")
            for dictStep in dictWorkflow.get("listSteps", [])
        }
        for dictStep in dictWorkflow.get("listSteps", []):
            for sField in ("saDataCommands", "saPlotCommands",
                           "saTestCommands", "saDependencies"):
                for sCommand in dictStep.get(sField, []):
                    if reModule.search(r"\{Step\d+\.", sCommand):
                        listViolations.append(
                            (pathWorkflow, "positional-token", sCommand),
                        )
                    for sId in reModule.findall(
                        r"\{step:([a-z0-9][a-z0-9-]*)\.", sCommand,
                    ):
                        if sId not in setDeclaredIds:
                            listViolations.append(
                                (pathWorkflow, "unknown-id:" + sId, sCommand),
                            )
    assert listViolations == [], (
        "Deprecated positional or dangling symbolic tokens in "
        "templates:\n" + "\n".join(
            f"  {p.relative_to(REPO_ROOT)} [{sWhy}]: {sCmd!r}"
            for p, sWhy, sCmd in listViolations
        )
    )


# ---------------------------------------------------------------------------
# Reproducibility IO goes through the repo-file adapter, never a raw
# container path string (the host cannot read container files).
# ---------------------------------------------------------------------------

SET_REPRO_FILES_ENTRY_POINTS = frozenset({
    "fiProofLevel", "fbAtLeastLevel1", "fbAtLeastLevel2",
    "fbAtLeastLevel3", "fbL3ReadinessOK", "fdictL3ReadinessGaps",
    "fdictLevel2Gaps", "flistLevel1Blockers", "flistLevel2Blockers",
    "flistLevel3Blockers",
    "fnWriteManifest", "flistVerifyManifest",
    "flistDeclaredButMissingFromManifest", "flistParseManifestLines",
    "fiCountManifestEntries",
    "fnGenerateRequirementsLock", "flistVerifyRequirementsLock",
    "fbDockerfilePresent", "flistLintDockerfile",
    "fdictReadEnvironmentJson", "fnWriteEnvironmentJson",
    "fbEnvironmentDigestPinned", "fdictCaptureSystemTools",
    "fdictCaptureHostBinaryHashes", "fdictCaptureSingleBinary",
    "fdictReadAttestation", "fnWriteAttestation",
    "fnInvalidateAttestation", "flistReadAttestationHistory",
    "fsCurrentManifestDigest", "fbL3AttestationCurrent",
    "fdictReadCachedSyncStatus", "fnWriteSyncStatus",
    "fdictVerifyRemoteService", "fdictLoadManifestExpectedHashes",
    "fdictGenerateReproducibilityEnvelope",
    "fbManifestExists", "fsetStaleOutputsAgainstManifest",
    "fbDeclarationFileExists", "fnWriteDeclarationTemplate",
    "fdictClassifyFalsificationApplicability",
    "fdictBuildFalsificationStatus",
    "fdictReadFalsificationRecord", "fnWriteFalsificationRecord",
    "fbFalsificationRecordCurrent", "fsCurrentFalsificationDigest",
})

SET_RAW_REPO_PATH_NAMES = frozenset({
    "sProjectRepo", "sProjectRepoPath", "sRepo", "sRepoRoot",
    "sRepoPath",
})

# Empty by design. It held only ``director.py``, the withdrawn
# host-side runner, whose raw host-path arguments were correct because
# host paths were its truth. No module under vaibify/gui/ handles host
# paths any more, so an exemption here would be a hole rather than a
# carve-out -- a future file reusing an exempt name would skip the scan
# silently. Adding an entry needs the same justification the deleted
# one had.
SET_REPRO_IO_EXEMPT_FILES = frozenset()


def _fsCalledFunctionName(nodeCall):
    """Return the simple name a Call invokes, or empty string."""
    if isinstance(nodeCall.func, ast.Name):
        return nodeCall.func.id
    if isinstance(nodeCall.func, ast.Attribute):
        return nodeCall.func.attr
    return ""


def _fbArgIsRawRepoPath(nodeArg):
    """Return True iff an argument is a bare raw-repo-path expression."""
    if isinstance(nodeArg, ast.Name):
        return nodeArg.id in SET_RAW_REPO_PATH_NAMES
    if isinstance(nodeArg, ast.Subscript):
        return (
            isinstance(nodeArg.slice, ast.Constant)
            and nodeArg.slice.value == "sProjectRepoPath"
        )
    bIsGetCall = (
        isinstance(nodeArg, ast.Call)
        and isinstance(nodeArg.func, ast.Attribute)
        and nodeArg.func.attr == "get"
        and nodeArg.args
        and isinstance(nodeArg.args[0], ast.Constant)
        and nodeArg.args[0].value == "sProjectRepoPath"
    )
    return bIsGetCall


def _flistRawRepoPathViolations(sPath):
    """Return (function, line) pairs passing raw paths into repro IO."""
    _, treeAst = ftParseFile(sPath)
    listViolations = []
    for node in ast.walk(treeAst):
        if not isinstance(node, ast.Call):
            continue
        sName = _fsCalledFunctionName(node)
        if sName not in SET_REPRO_FILES_ENTRY_POINTS:
            continue
        for nodeArg in list(node.args) + [kw.value for kw in node.keywords]:
            if _fbArgIsRawRepoPath(nodeArg):
                listViolations.append((sName, node.lineno))
    return listViolations


def testGuiNeverPassesRawRepoPathToReproducibilityIO():
    """GUI callers hand reproducibility IO an adapter, not a path string.

    ``sProjectRepoPath`` is a *container* path. A raw string handed to
    a reproducibility entry point wraps into a host adapter that probes
    the host filesystem at a container path — every conjunct then fails
    conservatively forever (the dirty-banner bug class). Production
    callers must pass ``dictCtx.files(sContainerId)``, the poll
    snapshot, or another ``repoFiles`` adapter.
    """
    listAllViolations = []
    for pathModule in sorted(GUI_DIR.rglob("*.py")):
        if pathModule.name in SET_REPRO_IO_EXEMPT_FILES:
            continue
        for tEntry in _flistRawRepoPathViolations(pathModule):
            listAllViolations.append((pathModule, *tEntry))
    assert listAllViolations == [], (
        "Raw repo-path strings passed to reproducibility IO in "
        "vaibify/gui (pass a repoFiles adapter instead):\n"
        + "\n".join(
            f"  {pathModule.relative_to(REPO_ROOT)}:{iLine} {sName}()"
            for pathModule, sName, iLine in listAllViolations
        )
    )


def _fsExtractFunctionBody(sSource, sFunctionName):
    """Return the slice of sSource starting at sFunctionName up to the next def."""
    sMarker = f"async def {sFunctionName}"
    iStart = sSource.find(sMarker)
    if iStart < 0:
        sMarker = f"def {sFunctionName}"
        iStart = sSource.find(sMarker)
    if iStart < 0:
        return ""
    iBodyStart = iStart + len(sMarker)
    iNextAsync = sSource.find("\n    async def ", iBodyStart)
    iNextSync = sSource.find("\n    def ", iBodyStart)
    listEnds = [iEnd for iEnd in (iNextAsync, iNextSync) if iEnd > 0]
    iEnd = min(listEnds) if listEnds else len(sSource)
    return sSource[iBodyStart:iEnd]


def testStepCountCapEnforcedOnAddRoutes():
    """Both fdictHandleCreateStep and fdictInsertStep must reference _I_STEP_COUNT_MAX.

    The 500-step hard cap is server-authoritative: the client UX
    check can be bypassed by a direct API call, so the routes that
    add steps must each enforce the cap. Static substring assertion
    against the source of each function body is sufficient.
    """
    sPath = GUI_DIR / "routes" / "stepRoutes.py"
    sSource = Path(sPath).read_text(encoding="utf-8")
    for sFunctionName in ("fdictHandleCreateStep", "fdictInsertStep"):
        sBody = _fsExtractFunctionBody(sSource, sFunctionName)
        assert sBody, (
            f"{sFunctionName} not found in stepRoutes.py — cannot "
            f"verify the 500-step cap is enforced."
        )
        bDirect = "_I_STEP_COUNT_MAX" in sBody
        bViaHelper = "_fnRaiseIfAtStepCap" in sBody
        assert bDirect or bViaHelper, (
            f"{sFunctionName} in stepRoutes.py does not reference "
            f"_I_STEP_COUNT_MAX or _fnRaiseIfAtStepCap. The 500-step "
            f"hard cap must be enforced server-side in every "
            f"step-adding route."
        )


# ---------------------------------------------------------------------------
# Single-session owner-of-record invariants (Stage 1 access model).
#
# The two old gates -- a name-keyed host flock plus the process-global
# ``setAllowedContainers`` set -- collapse into one authority,
# ``app.state.dictContainerOwners``, keyed by a per-claim, server-minted
# lease. These tests pin the load-bearing behaviour of that model so a
# future refactor cannot silently reintroduce the claim short-circuit,
# the append-only authorization leak, a duplicated WebSocket gate, or a
# recycle-proof payload regression.
# ---------------------------------------------------------------------------

# Source modules that decide container access. None may consult a
# process-global container-id membership set; the lease-keyed owner
# record is the sole authority.
_T_ACCESS_DECISION_MODULES = (
    GUI_DIR / "webSocketAuthorization.py",
    ROUTES_DIR / "pipelineRoutes.py",
    ROUTES_DIR / "terminalRoutes.py",
)

# Every security-critical module that historically read or populated the
# old ``setAllowedContainers`` access set. (The deprecated, never-populated
# ``routeContext.py`` read-accessor has now been removed; the lease-keyed
# ``dictContainerOwners`` map is the sole access authority.)
_T_AUTHORIZATION_SOURCE_MODULES = (
    GUI_DIR / "pipelineServer.py",
    GUI_DIR / "registryRoutes.py",
    GUI_DIR / "webSocketAuthorization.py",
    ROUTES_DIR / "pipelineRoutes.py",
    ROUTES_DIR / "terminalRoutes.py",
    ROUTES_DIR / "workflowRoutes.py",
)


def _frecordSeedOwner(sLeaseId, sStartedIso=""):
    """Return an OwnerRecord whose flock handle is an in-memory payload.

    A ``StringIO`` stands in for the held flock so the ownership helpers
    can read ``sStartedIso`` without opening a real lock file.
    """
    import io
    import json as jsonModule
    from vaibify.gui.containerOwnership import OwnerRecord
    fileHandlePayload = io.StringIO(
        jsonModule.dumps({"sStartedIso": sStartedIso}),
    )
    return OwnerRecord(sLeaseId=sLeaseId, fileHandleLock=fileHandlePayload)


def _fbModuleImportsAuthorizationGuard(pathModule):
    """Return True when pathModule imports from webSocketAuthorization."""
    _, treeAst = ftParseFile(pathModule)
    for sName, _iLine in flistExtractImports(treeAst):
        if sName.endswith("webSocketAuthorization"):
            return True
    return False


def _fbModuleImportsOwnershipAuthority(pathModule):
    """Return True when pathModule imports the container-ownership authority.

    The connect handler is an HTTP route: its lease rides the
    ``X-Vaibify-Lease`` header, so it consults the shared
    ``containerOwnership`` authority (via ``routeScope`` for the header)
    rather than the WebSocket query-param guard. Either import proves it
    reaches for the shared authority instead of an inline membership check.
    """
    _, treeAst = ftParseFile(pathModule)
    for sName, _iLine in flistExtractImports(treeAst):
        if sName.endswith("containerOwnership") or sName.endswith(
            "routeScope"
        ):
            return True
    return False


def testClaimRejectsForeignLease():
    """A foreign-lease claim is arbitrated to 409, never short-circuited.

    The old registry route returned ``{bClaimed: True}`` unconditionally
    once the container was in the in-process lock dict, so a second
    same-hub tab silently succeeded. ``ftClaim`` must instead refuse a
    non-owner with 409 -- without leaking the owner's lease -- while
    keeping a same-lease re-claim idempotent for the reload path.
    """
    from vaibify.gui import containerOwnership
    dictOwners = {
        "Proj": _frecordSeedOwner("LEASE-A", "2026-01-02T03:04:05"),
    }
    iCodeForeign, dictForeign = containerOwnership.ftClaim(
        dictOwners, "Proj", "LEASE-B", iPort=8000,
    )
    assert iCodeForeign == 409, (
        "a claim presenting a foreign lease must be refused with 409, "
        "not short-circuited to success"
    )
    assert dictForeign.get("bClaimed") is False
    assert "sLeaseId" not in dictForeign, (
        "the 409 body must never echo the current owner's lease"
    )
    iCodeSame, dictSame = containerOwnership.ftClaim(
        dictOwners, "Proj", "LEASE-A", iPort=8000,
    )
    assert iCodeSame == 200 and dictSame["sLeaseId"] == "LEASE-A", (
        "a same-lease re-claim (the reload path) must be idempotent success"
    )
    sSource = fsReadSource(GUI_DIR / "registryRoutes.py")
    assert "ftClaim" in sSource and "bClaimed" not in sSource, (
        "the claim route must delegate arbitration to "
        "containerOwnership.ftClaim and hold no inline bClaimed "
        "short-circuit"
    )


def testReleaseRejectsNonOwner():
    """Release verifies the lease, closing the append-only authz leak.

    ``fbReleaseOwnership`` must return False and retain the record when
    the caller does not present the owning lease, so a non-owner can
    never drop another session's authorization. The old model left
    ``setAllowedContainers`` populated for the whole process lifetime;
    the lease check is what makes release honest.
    """
    from vaibify.gui import containerOwnership
    dictOwners = {"Proj": _frecordSeedOwner("LEASE-A")}
    bForeign = containerOwnership.fbReleaseOwnership(
        dictOwners, "Proj", "LEASE-B",
    )
    assert bForeign is False and "Proj" in dictOwners, (
        "a non-owner release must be rejected and must not drop the record"
    )
    bMissing = containerOwnership.fbReleaseOwnership(
        dictOwners, "Absent", "LEASE-A",
    )
    assert bMissing is False
    sSource = fsReadSource(GUI_DIR / "registryRoutes.py")
    # Either face of the authority satisfies this: fbReleaseExplicit
    # answers "did it commit?", ftReleaseExplicit additionally answers
    # "and why not" so the route can 409 a retained refusal (§10).
    assert "ReleaseExplicit" in sSource and "sLeaseId" in sSource, (
        "the release route must commit through the sessionLifecycle "
        "authority (fb/ftReleaseExplicit), never an inline drop"
    )
    assert "fbReleaseOwnership" not in sSource, (
        "no route may call the containerOwnership release primitives "
        "directly; sessionLifecycle is the single transition authority"
    )
    sLifecycleSource = fsReadSource(GUI_DIR / "sessionLifecycle.py")
    assert "fbReleaseOwnership" in sLifecycleSource, (
        "sessionLifecycle.fbReleaseExplicit must delegate the lease "
        "arbitration to containerOwnership.fbReleaseOwnership"
    )


def testWebSocketGatesUseSharedAuthorizationGuard():
    """Every container-session gate consults the one shared guard.

    The three-step gate (loopback origin + shared token + owning lease)
    lives only in ``webSocketAuthorization``. Each WebSocket route module
    must import it rather than inline its own check, and no
    access-decision module may reference a process-global
    ``setAllowedContainers`` membership set.

    The connect handler is the third gate ``architecture.md`` names: it
    had no ownership check at all until 2026-07-25, so a second tab could
    bypass the claim route's 409 while the documentation claimed otherwise.
    Since the HTTP lease moved to the ``X-Vaibify-Lease`` header (Sweep B),
    connect consults the ``containerOwnership`` authority rather than the
    WebSocket query-param guard — still a shared authority, never an inline
    membership check.
    """
    for sFileName in ("pipelineRoutes.py", "terminalRoutes.py"):
        pathModule = ROUTES_DIR / sFileName
        assert _fbModuleImportsAuthorizationGuard(pathModule), (
            f"{sFileName} must import the shared guard from "
            f"webSocketAuthorization instead of inlining the gate"
        )
    pathWorkflow = ROUTES_DIR / "workflowRoutes.py"
    assert _fbModuleImportsOwnershipAuthority(pathWorkflow), (
        "workflowRoutes must consult the shared containerOwnership "
        "authority for the connect gate instead of inlining the check"
    )
    listViolations = [
        pathModule.name for pathModule in _T_ACCESS_DECISION_MODULES
        if "setAllowedContainers" in fsReadSource(pathModule)
    ]
    assert listViolations == [], (
        f"access-decision modules must not consult a container-id "
        f"membership set; setAllowedContainers found in: {listViolations}"
    )
    sGuardSource = fsReadSource(GUI_DIR / "webSocketAuthorization.py")
    assert "def fbAuthorizeContainerSession" in sGuardSource, (
        "webSocketAuthorization must expose fbAuthorizeContainerSession"
    )


def testProductionEntryPointsBindHostCheck():
    """Every CLI launcher passes a real port to the app factories.

    ``iExpectedPort`` of 0 disables the DNS-rebinding Host check; that is
    the in-process test harness's deliberate opt-out, and it must never
    reach production by omission. A launcher that constructs an
    application without naming a port would silently serve every Host
    header, so the argument is required at the call sites that bind a
    socket.
    """
    listOffenders = []
    for pathModule in sorted((REPO_ROOT / "vaibify" / "cli").glob("*.py")):
        _, treeAst = ftParseFile(pathModule)
        for node in ast.walk(treeAst):
            if not isinstance(node, ast.Call):
                continue
            sCallee = getattr(node.func, "id", "") or getattr(
                node.func, "attr", "")
            if sCallee not in (
                "fappCreateApplication", "fappCreateHubApplication",
                "fappCreateSetupWizard",
            ):
                continue
            listKeywords = [kw.arg for kw in node.keywords]
            if "iExpectedPort" not in listKeywords:
                listOffenders.append(
                    f"{pathModule.name}:{node.lineno}: {sCallee} without "
                    f"iExpectedPort"
                )
    assert listOffenders == [], (
        "Production entry points must bind the Host check explicitly:\n  "
        + "\n  ".join(listOffenders)
    )


def testLockPayloadCarriesStartedIso():
    """Every host-registry holder payload keeps the recycle-proof field.

    ``sStartedIso`` records the holder's process start clock so a reaper
    can tell a genuinely dead holder from a recycled PID. Dropping it
    degrades every reaper to a bare ``os.kill`` liveness check. The
    container-lock builder is asserted by construction; the session and
    keep-alive registries are asserted by source so the whole family
    keeps the field.
    """
    import datetime
    from vaibify.config import containerLock
    dictPayload = containerLock._fdictBuildHolderPayload("Proj", 8000)
    for sKey in ("iPid", "iPort", "sStartedIso", "sProjectName"):
        assert sKey in dictPayload, (
            f"container-lock holder payload missing {sKey!r}; the "
            f"recycle-proof staleness contract depends on it"
        )
    datetime.datetime.fromisoformat(dictPayload["sStartedIso"])
    for sModuleName in ("sessionRegistry.py", "keepAliveManager.py"):
        sSource = fsReadSource(
            REPO_ROOT / "vaibify" / "config" / sModuleName,
        )
        assert "sStartedIso" in sSource, (
            f"{sModuleName} must write sStartedIso into its holder "
            f"payload for the recycle-proof reaper"
        )


def testSetAllowedContainersRemoved():
    """The process-global allow set is gone from every access-decision site.

    The old model authorized a WebSocket/REST call by container-id
    membership in ``setAllowedContainers`` -- a process-global set that
    was append-only (never cleared on release or disconnect) and keyed on
    the process, not the browser. The lease-keyed ``dictContainerOwners``
    map replaces it as the SOLE authority. No security-critical module
    may name the old set, and the new authority must be consulted in its
    place.
    """
    listViolations = [
        pathModule.name for pathModule in _T_AUTHORIZATION_SOURCE_MODULES
        if "setAllowedContainers" in fsReadSource(pathModule)
    ]
    assert listViolations == [], (
        f"setAllowedContainers must not appear in any access-decision "
        f"module; the lease-keyed dictContainerOwners is the single "
        f"authority. Found in: {listViolations}"
    )
    sServerSource = fsReadSource(GUI_DIR / "pipelineServer.py")
    sRegistrySource = fsReadSource(GUI_DIR / "registryRoutes.py")
    assert "dictContainerOwners" in sServerSource, (
        "pipelineServer must build and consult dictContainerOwners as "
        "the replacement authority"
    )
    assert "dictContainerOwners" in sRegistrySource, (
        "registryRoutes claim/release must operate on dictContainerOwners"
    )


def testWebSocketRoutesResolveIdToNameBeforeGate():
    """The serving WS route resolves the docker id to the name first.

    The owner-of-record map is keyed by container NAME (the claim
    route's canonical key), but the WebSocket routes receive the docker
    ID in their path. A handler that serves a session must call
    ``fsContainerNameForId`` before handing a name to
    ``fiContainerSessionRejectionCode`` and to the per-container
    live-connection counter; otherwise the name-keyed gate lookup misses
    and every authorized session closes 4403. This pins the resolution
    boundary so an id-keyed regression cannot pass CI silently.

    The terminal route is deliberately absent: it serves no session at
    all while terminals are withdrawn, and resolving the id there would
    reintroduce the container-existence oracle the withdrawal removed.
    :func:`testWithdrawnTerminalRouteTouchesNothing` asserts the
    stronger property in its place.
    """
    for sFileName in ("pipelineRoutes.py",):
        sSource = fsReadSource(ROUTES_DIR / sFileName)
        iResolve = sSource.find("fsContainerNameForId(")
        iGate = sSource.find("fiContainerSessionRejectionCode(")
        assert iResolve != -1, (
            f"{sFileName} must resolve the docker id to the canonical "
            f"name via fsContainerNameForId before gating"
        )
        assert iGate != -1 and iResolve < iGate, (
            f"{sFileName} must call fsContainerNameForId BEFORE "
            f"fiContainerSessionRejectionCode so the name-keyed gate is "
            f"consulted with the resolved name, not the raw docker id"
        )


def testPoisonIsWrittenThroughOneFunctionOnly():
    """Nothing assigns ``OwnerRecord.poison`` outside its two authorities.

    Poison and fencing are one act. A record marked poisoned while its
    pipeline socket keeps dispatching frames refuses new mutations and
    permits the in-flight ones, which is the opposite of fail-closed --
    so the poison write and the connection fencing live in a single
    function, and a second assignment anywhere would be a poison that
    fences nothing.

    ``containerOwnership.py`` is the seam: it holds the one writer
    (``flistPoisonAndFenceConnections``) and the one clearer
    (``fnClearPoison``). Everything else must call them.
    """
    listViolations = []
    for pathModule in _flistProductionPythonModules():
        if pathModule.name == "containerOwnership.py":
            continue
        _, treeAst = ftParseFile(pathModule)
        for nodeAssign in ast.walk(treeAst):
            if not isinstance(nodeAssign, ast.Assign):
                continue
            for nodeTarget in nodeAssign.targets:
                if isinstance(nodeTarget, ast.Attribute) and (
                    nodeTarget.attr == "poison"
                ):
                    listViolations.append(
                        f"{pathModule.relative_to(PACKAGE_DIR)}"
                        f":{nodeAssign.lineno}"
                    )
    assert listViolations == [], (
        f"poison must be set through "
        f"containerOwnership.flistPoisonAndFenceConnections and cleared "
        f"through fnClearPoison, never assigned directly. Found: "
        f"{listViolations}"
    )


def testThePipelineSocketIsFencedByPoison():
    """The pipeline lane refuses a poisoned container, at accept and per frame.

    Poison denies MUTATIONS. The pipeline WebSocket is a mutation
    channel, so it must be refused at the gate with its own code -- the
    caller's standing is fine, the container is not -- and revalidated
    per frame, because the socket that must stop acting is precisely the
    one admitted before the poison landed.
    """
    sRouteSource = fsReadSource(ROUTES_DIR / "pipelineRoutes.py")
    assert "fbContainerIsPoisoned(" in sRouteSource, (
        "the pipeline WebSocket must refuse a poisoned container"
    )
    assert "I_REJECT_POISONED" in sRouteSource, (
        "the poison refusal must carry its own close code, so a client "
        "can tell it from an authorization refusal"
    )
    assert "iAcceptedGeneration=" in sRouteSource, (
        "the per-frame backstop must be given the generation admitted "
        "at accept, or a transfer cannot fence a socket mid-frame"
    )
    sGuardSource = fsReadSource(GUI_DIR / "webSocketAuthorization.py")
    iPerFrame = sGuardSource.find("def ffnBuildPerFrameCredentialCheck")
    assert "fbContainerIsPoisoned(" in sGuardSource[iPerFrame:], (
        "the per-frame backstop must re-read the poison state, not "
        "capture it at accept"
    )


def testTheHostReconciliationLaneIsNotFencedByPoison():
    """Poison must not fence off its own cure.

    ``vaibify reconcile`` reaches a live hub over the host control
    socket, and that lane is what CLEARS a poison. A fence that covered
    every lane would leave a poisoned container unrecoverable without
    killing the hub, so the host control channel must carry no poison
    refusal of its own.
    """
    sSource = fsReadSource(GUI_DIR / "hostControlChannel.py")
    assert "fbContainerIsPoisoned" not in sSource, (
        "the host reconciliation lane must not refuse on poison; it is "
        "the lane that clears it"
    )
    assert "fnClearPoison(" in sSource, (
        "the reconciliation handler must clear the poison through the "
        "single clearer"
    )


# ---------------------------------------------------------------------
# The parked interactive terminal.
#
# The terminal is the one lane whose containment could not be proven: a
# descendant that calls setsid leaves the recorded process group, so
# "the terminal stopped" was never provable and no authority-ending path
# could honestly report the container quiet. It is withdrawn for the
# alpha. A no-callers invariant over terminalContainment CANNOT pass --
# the module keeps production callers for cleanup, drain, and shutdown
# -- so the parking is expressed as four narrower controls instead.
# ---------------------------------------------------------------------

_S_TERMINAL_WS_PATH = "/ws/terminal"

# Creating a terminal execution is what is parked. Draining, probing,
# and registry construction are the cleanup half and must keep working:
# a legacy record written before the upgrade still has to be terminated
# and proven, or quarantined.
_SET_TERMINAL_CREATION_SYMBOLS = frozenset({
    "TerminalSession",
    "TerminalExecutionRecord",
    "fsPrepareTerminalOperation",
    "fnPromoteTerminalOperation",
    "fnRegisterTerminalRecord",
    "fsMintGroupMarkerPath",
    "fsBuildGroupReportingCommand",
    "fiDiscoverTerminalProcessGroup",
    "fnRecordTerminalProcessGroup",
})

# terminalSession.py holds the parked creation seam itself; the control
# on it is that nothing in production CONSTRUCTS a TerminalSession, not
# that the seam's body has been emptied (that is wave 7's deletion).
_SET_TERMINAL_SEAM_MODULES = frozenset({
    "terminalSession.py",
    "terminalContainment.py",
    # The `vaibify connect` / `vaibify verify` lane (2026-10-09): it
    # wraps the CLI's exec in the seam's group-reporting script and
    # discovers the session, so it needs the creation symbols, and it
    # ends every session it opens with the seam's own proof.
    "cliShellContainment.py",
})


def _flistCallNames(treeAst):
    """Return every called name in a module, attribute calls included."""
    listNames = []
    for nodeCall in ast.walk(treeAst):
        if not isinstance(nodeCall, ast.Call):
            continue
        nodeFunc = nodeCall.func
        if isinstance(nodeFunc, ast.Name):
            listNames.append(nodeFunc.id)
        elif isinstance(nodeFunc, ast.Attribute):
            listNames.append(nodeFunc.attr)
    return listNames


def _flistProductionPythonModules():
    """Return every shipped Python module under the package root."""
    return [
        pathModule for pathModule in PACKAGE_DIR.rglob("*.py")
        if "__pycache__" not in pathModule.parts
    ]


# The one module allowed to build a terminal, now that there is one
# again. It is named rather than the check being deleted: the parking
# controls stopped being about a withdrawn feature on 2026-08-11 and
# became about a CONTAINED one — a terminal must be reachable through
# the gated route and nowhere else, so a background task or a
# convenience helper cannot start a shell nobody authorized and nobody
# journals.
_S_TERMINAL_ROUTE_MODULE = "gui/routes/terminalRoutes.py"


def testTheTerminalRouteGatesBeforeItBuildsAnything():
    """Standing is established before a session or a record exists.

    Ordering is the contract, and it survives the feature coming back
    with its emphasis moved. While the terminal was withdrawn the
    ordering rule was "refuse first, touch nothing". Now that the route
    serves, what must hold is that the ownership gate runs BEFORE the
    session is constructed: a TerminalSession built ahead of the gate
    would put a quarantine-bearing operation on a container for a
    caller with no standing in it, and a refused dial-in would leave
    the record behind.

    The host BRANCH (2026-08-15: it serves a PTY now, it no longer
    refuses) is checked in the same order for the same daemon reason:
    it must precede ``require``, because a host-only machine has no
    daemon and answering "install Docker" about a project that never
    wanted one is the ordering bug the container-only HTTP routes
    already fixed — and it must precede the container session build,
    because the mode decides WHICH session class carries the
    quarantine-bearing record.
    """
    sSource = fsReadSource(ROUTES_DIR / _S_TERMINAL_ROUTE_MODULE.split("/")[-1])
    iGate = sSource.index("fiContainerSessionRejectionCode(")
    iHostBranch = sSource.index("fbIsHostProject(")
    iRequire = sSource.index('dictCtx["require"](')
    iSession = sSource.index("TerminalSession(")
    assert iGate < iHostBranch < iRequire < iSession, (
        "the terminal route must gate, then branch on the host mode, "
        "then require the daemon, then build the session; found order "
        f"gate={iGate} host={iHostBranch} require={iRequire} "
        f"session={iSession}"
    )
    assert "fnCloseWithCode(" in sSource, (
        "every refusal must accept then close (fnCloseWithCode) so the "
        "browser observes the real code instead of an opaque 1006"
    )
    assert "HostTerminalSession(" in sSource, (
        "the host branch must build the PTY twin; a host project "
        "reaching the Docker session class would exec into a "
        "container that does not exist"
    )


def testOnlyTheGatedRouteConstructsATerminalSession():
    """Control 1: a shell exists only where the gate put it.

    This was "nothing constructs one" while the terminal was
    withdrawn. The narrower rule that replaces it is the one that was
    always doing the work: a second construction site — a background
    task, a helper, a new route — would be a shell nobody authorized
    and no journal record covers.
    """
    listViolations = []
    for pathModule in _flistProductionPythonModules():
        if pathModule.name in _SET_TERMINAL_SEAM_MODULES:
            continue
        sRelative = str(pathModule.relative_to(PACKAGE_DIR))
        if sRelative == _S_TERMINAL_ROUTE_MODULE:
            continue
        _, treeAst = ftParseFile(pathModule)
        if "TerminalSession" in _flistCallNames(treeAst):
            listViolations.append(sRelative)
    assert listViolations == [], (
        f"only {_S_TERMINAL_ROUTE_MODULE} may construct a "
        f"TerminalSession, so every shell is one the ownership gate "
        f"admitted; found in: {listViolations}"
    )


def testOnlyOneHandlerServesTheTerminalWebSocket():
    """Control 2: exactly one handler answers ``/ws/terminal``."""
    listServing = [
        str(pathModule.relative_to(PACKAGE_DIR))
        for pathModule in _flistProductionPythonModules()
        if _S_TERMINAL_WS_PATH in fsReadSource(pathModule)
    ]
    assert listServing == [_S_TERMINAL_ROUTE_MODULE], (
        f"only the gated handler may answer "
        f"{_S_TERMINAL_WS_PATH}; found in: {listServing}"
    )
    sSource = fsReadSource(ROUTES_DIR / "terminalRoutes.py")
    assert sSource.count("@app.websocket(") == 1, (
        "terminalRoutes must register exactly one WebSocket endpoint, "
        "so no second path can serve a session past the gate"
    )


def testOnlyTheSeamPreparesATerminalExecutionRecord():
    """Control 3: only the seam names the record-creation calls.

    A terminal execution becomes durable through
    ``fsPrepareTerminalOperation`` -> ``fnPromoteTerminalOperation`` ->
    ``fnRegisterTerminalRecord``. That record is what makes the weaker
    quiescence claim honest: a container whose terminal ran reports
    UNPROVEN instead of quiet, and it can only do that if the record
    exists. A module that assembled the pieces itself could start a
    shell with no record at all — invisible rather than unproven,
    which is the failure mode the withdrawal was protecting against.
    The route is exempt for ``TerminalSession`` alone (control 1); it
    names none of the rest.
    """
    listViolations = []
    for pathModule in _flistProductionPythonModules():
        if pathModule.name in _SET_TERMINAL_SEAM_MODULES:
            continue
        _, treeAst = ftParseFile(pathModule)
        setCalled = set(_flistCallNames(treeAst))
        setOffending = setCalled & _SET_TERMINAL_CREATION_SYMBOLS
        if str(pathModule.relative_to(PACKAGE_DIR)) == (
            _S_TERMINAL_ROUTE_MODULE
        ):
            setOffending = setOffending - {"TerminalSession"}
        if setOffending:
            listViolations.append(
                (str(pathModule.relative_to(PACKAGE_DIR)),
                 sorted(setOffending))
            )
    assert listViolations == [], (
        f"terminal-record creation belongs to the seam module alone, "
        f"so no shell can run without the record that makes the "
        f"quiescence claim honest. Found: {listViolations}"
    )


def testRemainingContainmentCallsAreCleanupOnly():
    """Control 4: every containment caller outside the seam is cleanup.

    ``terminalContainment`` has production callers -- appFactory builds
    the registry and drains it at shutdown, sessionLifecycle and
    serverLifespan drain and query it on release, reap, and shutdown --
    which is why a no-callers invariant cannot pass. What must hold is
    narrower: none of those callers CREATES anything.

    The gated route is exempt for ``TerminalSession`` alone, the same
    single exemption control 1 grants. Note it lands here only because
    its module docstring NAMES ``terminalContainment`` while explaining
    the quiescence claim -- the scan selects modules by that word -- so
    without the exemption this control would be enforcing "do not
    mention the module you are describing".
    """
    listViolations = []
    for pathModule in _flistProductionPythonModules():
        if pathModule.name in _SET_TERMINAL_SEAM_MODULES:
            continue
        sSource = fsReadSource(pathModule)
        if "terminalContainment" not in sSource:
            continue
        _, treeAst = ftParseFile(pathModule)
        setOffending = (
            set(_flistCallNames(treeAst)) & _SET_TERMINAL_CREATION_SYMBOLS
        )
        if str(pathModule.relative_to(PACKAGE_DIR)) == (
            _S_TERMINAL_ROUTE_MODULE
        ):
            setOffending = setOffending - {"TerminalSession"}
        if setOffending:
            listViolations.append(
                (str(pathModule.relative_to(PACKAGE_DIR)),
                 sorted(setOffending))
            )
    assert listViolations == [], (
        f"the surviving containment callers must be cleanup and "
        f"reconciliation only; creation calls found in: {listViolations}"
    )


# ---------------------------------------------------------------------
# Documented guarantee => enforcement point.
#
# Nearly every defect the 2026-07 review found was a guarantee stated in
# prose that no code enforced: the catalog's ``bAgentSafe`` flag was
# metadata, the import route's docstring promised unreachability with no
# gate behind it, and architecture.md described an ownership check the
# connect handler did not perform. The suite stayed green throughout,
# because no fixture drove the boundary. The two invariants below make a
# prose promise fail CI when nothing implements it.
# ---------------------------------------------------------------------

# A registrar docstring that says the route touches host FILES is a
# promise about the agent lane; the promise needs a gate. Deliberately
# narrow: "host keyring", "host clock" and "host-log-tail" are not
# arbitrary-file access and must not trip this.
_REGEX_HOST_FILESYSTEM_CLAIM = re.compile(
    r"host file(?:system)?s?\b|home-directory file", re.IGNORECASE,
)

# Either guard is acceptable: one refuses the agent outright, the other
# confines what the agent may reach. Both consult the same lane
# authority the middleware used rather than re-reading raw headers.
_T_AGENT_LANE_GUARD_NAMES = (
    "fnRejectAgentTokenLane",
    "fbRequestRidesAgentLane",
)


def _fbRegistersApplicationRoute(nodeFunction):
    """Return True when a nested function carries an ``@app.<method>``."""
    return any(
        ast.unparse(decorator).startswith("app.")
        for decorator in nodeFunction.decorator_list
    )


def _flistCollectRouteRegistrars(pathModule):
    """Return (node, sSegment, sDocumentation) for each route registrar.

    A registrar is a top-level function that registers at least one
    handler with an ``@app.<method>`` decorator. The documentation is the
    registrar's docstring joined with every nested handler's, because the
    claim about what a route touches is written in either place.
    """
    sSource, treeAst = ftParseFile(pathModule)
    listLines = sSource.splitlines()
    listRegistrars = []
    for node in treeAst.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        listNested = [
            nodeChild for nodeChild in ast.walk(node)
            if isinstance(nodeChild, (ast.FunctionDef, ast.AsyncFunctionDef))
            and nodeChild is not node
        ]
        if not any(_fbRegistersApplicationRoute(n) for n in listNested):
            continue
        sDocumentation = " ".join(
            [ast.get_docstring(node) or ""]
            + [ast.get_docstring(n) or "" for n in listNested]
        )
        listRegistrars.append((
            node,
            "\n".join(listLines[node.lineno - 1:node.end_lineno]),
            # Collapsed to one line: a docstring wraps wherever it fits,
            # so "reads the HOST\nfilesystem" must still match.
            re.sub(r"\s+", " ", sDocumentation),
        ))
    return listRegistrars


def testHostFilesystemRoutesRejectTheAgentLane():
    """A route documented as touching host files must gate the agent lane.

    ``project-context/import`` reads the HOST filesystem and said so in
    its own docstring -- "an agent-invokable host read would let a
    compromised in-container agent pull arbitrary home-directory files
    into a public repository" -- while its only gate was a Docker
    liveness check. The imported bytes land at ``.vaibify/AGENTS.md``,
    which the agent-safe read and push actions then expose.

    Catalog exclusion is metadata, not a gate. This invariant fails when
    a THIRD such route appears without ``fnRejectAgentTokenLane`` (which
    refuses the lane) or ``fbRequestRidesAgentLane`` (which confines it),
    so the promise can never again outrun its enforcement.
    """
    listOffenders = []
    iClaimingRoutes = 0
    for pathModule in sorted(GUI_DIR.rglob("*Routes.py")):
        for node, sSegment, sDocumentation in _flistCollectRouteRegistrars(
            pathModule,
        ):
            matchClaim = _REGEX_HOST_FILESYSTEM_CLAIM.search(sDocumentation)
            if matchClaim is None:
                continue
            iClaimingRoutes += 1
            if any(
                sGuard + "(" in sSegment
                for sGuard in _T_AGENT_LANE_GUARD_NAMES
            ):
                continue
            listOffenders.append(
                f"{pathModule.name}:{node.lineno}: {node.name} documents "
                f"host-filesystem access ({matchClaim.group(0)!r}) but "
                f"calls none of {_T_AGENT_LANE_GUARD_NAMES}"
            )
    assert listOffenders == [], (
        "A route whose documentation promises the agent cannot reach "
        "host files must enforce that promise at the route. Call "
        "fnRejectAgentTokenLane(requestHttp) as the handler's first "
        "statement, or confine the agent with fbRequestRidesAgentLane:"
        "\n  " + "\n  ".join(listOffenders)
    )
    assert iClaimingRoutes >= 2, (
        f"only {iClaimingRoutes} route registrars matched the "
        "host-filesystem trigger; the project-context import and the "
        "personal-layer hash routes must both match, otherwise this "
        "invariant has quietly become a no-op"
    )


_REGEX_EXCLUDED_PATH_TUPLE = re.compile(
    r'^\s*\(\s*"(?P<method>[A-Z]+)"\s*,\s*"(?P<path>[^"]+)"\s*\)'
)


def _flistCollectExcludedPathRationales():
    """Return (sPath, sRationale) for each intentionally-excluded route.

    The rationale is the contiguous comment block written directly above
    the path tuple -- the convention ``AGENTS.md`` requires for an
    exclusion. Read from source rather than from the frozenset because a
    frozenset carries no comments.
    """
    listLines = fsReadSource(
        GUI_DIR / "actionCatalog.py",
    ).splitlines()
    listRationales = []
    listComment = []
    bInsideExclusions = False
    for sLine in listLines:
        if sLine.startswith("SET_INTENTIONALLY_EXCLUDED_PATHS"):
            bInsideExclusions = True
            continue
        if not bInsideExclusions:
            continue
        if sLine.startswith("})"):
            break
        if sLine.strip().startswith("#"):
            listComment.append(sLine.strip().lstrip("# "))
            continue
        matchTuple = _REGEX_EXCLUDED_PATH_TUPLE.match(sLine)
        if matchTuple is not None:
            listRationales.append(
                (matchTuple.group("path"), " ".join(listComment)),
            )
        listComment = []
    return listRationales


def _fsFindRegistrarSegmentForPath(sPath):
    """Return the source of the registrar that registers ``sPath``."""
    for pathModule in sorted(GUI_DIR.rglob("*Routes.py")):
        for _node, sSegment, _sDoc in _flistCollectRouteRegistrars(
            pathModule,
        ):
            if '"' + sPath + '"' in sSegment:
                return sSegment
    return ""


def testCatalogHostFilesystemRationalesHaveAnEnforcementPoint():
    """A catalog exclusion citing host files must be enforced at the route.

    The exclusion set is documentation: ``fbAgentLanePermitsRoute``
    consults it, but the rationale beside each entry is prose an author
    can write without wiring anything. Where that prose says the route
    reaches HOST files, the handler itself must also refuse or confine
    the agent lane -- defence in depth, and the difference between a
    promise and a guarantee. This is the second reading of the same
    claim: the route docstring is checked by
    ``testHostFilesystemRoutesRejectTheAgentLane``; deleting either
    wording alone must not silently drop the requirement.
    """
    listOffenders = []
    iClaimingRoutes = 0
    for sPath, sRationale in _flistCollectExcludedPathRationales():
        if _REGEX_HOST_FILESYSTEM_CLAIM.search(sRationale) is None:
            continue
        iClaimingRoutes += 1
        sSegment = _fsFindRegistrarSegmentForPath(sPath)
        if not sSegment:
            listOffenders.append(
                f"{sPath}: excluded with a host-filesystem rationale "
                f"but no registrar in vaibify/gui registers it"
            )
            continue
        if not any(
            sGuard + "(" in sSegment
            for sGuard in _T_AGENT_LANE_GUARD_NAMES
        ):
            listOffenders.append(
                f"{sPath}: the catalog rationale says it reaches host "
                f"files, but the route calls none of "
                f"{_T_AGENT_LANE_GUARD_NAMES}"
            )
    assert listOffenders == [], (
        "Catalog exclusion is metadata, not a gate. A route excluded "
        "because it touches host files must ALSO reject the agent lane "
        "at the handler:\n  " + "\n  ".join(listOffenders)
    )
    assert iClaimingRoutes >= 2, (
        f"only {iClaimingRoutes} catalog exclusions matched the "
        "host-filesystem trigger; project-context/import and "
        "personal-layer/hash must both match, otherwise this invariant "
        "has quietly become a no-op"
    )


def testConnectHandlerGatesOnTheOwningLease():
    """Connect authorizes through the shared guard, after id->name.

    ``architecture.md`` named the owner-of-record map the sole authority
    that claim, connect and both WebSocket gates consult. Connect
    consulted nothing: it took no lease, so a second tab bypassed the
    claim route's 409 and took the workflow, the project-repo path and
    the container's agent session. ``testWebSocketGates...`` proves the
    module imports the guard; this proves the handler CALLS it, and that
    the docker id is resolved to the name-keyed map's key first.
    """
    sSource, treeAst = ftParseFile(ROUTES_DIR / "workflowRoutes.py")
    dictFunctionByName = {
        node.name: node for node in ast.walk(treeAst)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    nodeConnect = dictFunctionByName.get("fdictHandleConnectRequest")
    assert nodeConnect is not None, (
        "workflowRoutes must still register a connect handler named "
        "fdictHandleConnectRequest"
    )
    sConnectBody = ast.unparse(nodeConnect)
    assert "_fnRequireOwningLeaseForConnect" in sConnectBody, (
        "fdictHandleConnectRequest must call _fnRequireOwningLeaseForConnect; without "
        "it a second browser tab connects to a container another "
        "session owns and the claim route's 409 means nothing"
    )
    assert "requestHttp" in {
        arg.arg for arg in nodeConnect.args.args
    }, (
        "fdictHandleConnectRequest must accept the Request so the presented lease is "
        "visible to the gate"
    )
    nodeGate = dictFunctionByName.get("_fnRequireOwningLeaseForConnect")
    assert nodeGate is not None, (
        "workflowRoutes must define _fnRequireOwningLeaseForConnect"
    )
    sGateBody = ast.unparse(nodeGate)
    iResolve = sGateBody.find("fsContainerNameForId(")
    iLease = sGateBody.find("fbBrowserSessionOwnsLease(")
    assert iResolve != -1 and iLease != -1, (
        "the connect gate must resolve the docker id to the container "
        "name and then consult the session-bound "
        "containerOwnership.fbBrowserSessionOwnsLease on the "
        "X-Vaibify-Lease header -- never the value-only "
        "fbSessionOwnsContainer and never an inlined membership check, so "
        "a second browser session replaying a copied lease is refused"
    )
    assert iResolve < iLease, (
        "the connect gate must call fsContainerNameForId BEFORE "
        "fbBrowserSessionOwnsLease; the owner map is name-keyed, so an "
        "id-keyed lookup silently misses and refuses every real session"
    )


def testPerContainerLiveConnectionCounterHasProductionDriver():
    """The per-container live-connection counter is driven from source.

    The increment/decrement pair on ``containerOwnership`` once had zero
    non-test callers, so ``iLiveConnectionCount`` stayed at zero and the
    idle reaper force-released live, owned sessions while the
    researcher's WebSocket was open. The shared serve wrapper in
    ``webSocketAuthorization`` is the single production driver; this
    test fails if it stops driving the counter.
    """
    sSource = fsReadSource(GUI_DIR / "webSocketAuthorization.py")
    assert "fnIncrementLiveConnection" in sSource, (
        "webSocketAuthorization must drive the per-container "
        "increment so the reaper sees an honest live count"
    )
    assert "fnDecrementLiveConnection" in sSource, (
        "webSocketAuthorization must drive the per-container decrement "
        "in a finally so the grace clock starts on the last disconnect"
    )


def testKeepAliveDirectoryChmod700(tmp_path):
    """The keep-alive registry creates its directory at mode 0o700.

    ``containerLock`` and ``sessionRegistry`` already chmod their dirs
    0o700; ``keepAliveManager`` historically did not (the security
    divergence noted in the refactor diagnosis). Routing its directory
    creation through ``pidFileRegistry.fnEnsureDirectory`` closes the gap
    by construction. This asserts the shared creator enforces 0o700 and
    that keepAliveManager delegates to it rather than calling
    ``os.makedirs`` directly.
    """
    import os
    from vaibify.config import pidFileRegistry
    sNestedDir = tmp_path / "caffeinate"
    pidFileRegistry.fnEnsureDirectory(str(sNestedDir))
    iMode = os.stat(str(sNestedDir)).st_mode & 0o777
    assert iMode == 0o700, (
        f"pidFileRegistry.fnEnsureDirectory must create registry dirs "
        f"at 0o700; got {oct(iMode)}"
    )
    sSource = fsReadSource(
        REPO_ROOT / "vaibify" / "config" / "keepAliveManager.py",
    )
    assert "pidFileRegistry.fnEnsureDirectory" in sSource, (
        "config/keepAliveManager must create its directory through "
        "pidFileRegistry.fnEnsureDirectory so it inherits 0o700"
    )
    assert "os.makedirs" not in sSource, (
        "config/keepAliveManager must not call os.makedirs directly; "
        "that would bypass the shared 0o700 creator"
    )


# ---------------------------------------------------------------------
# Module-size ratchet (smell-to-justify; see AGENTS.md "When to
# modularize"). Prevents a NEW god module from appearing and stops the
# existing large modules from growing, without forcing a split of a
# cohesive-but-large file today. The grandfathered numbers are known
# debt: they may go DOWN (split or trim), never up. Raising one is a
# deliberate act that should be justified, not a reflex.
#
# RULING 2026-08-05, for the carrier migration only. Five route modules
# reached their entries within a few lines of each other, and between
# them held 32 of the 57 routes still to migrate: syncRoutes (15),
# reproducibilityRoutes (8), gitRoutes (6), pipelineRoutes (3). Each
# migration adds a handful of lines to a module it does not otherwise
# change, so the ratchet had begun rising by accretion -- a few lines at
# a time, each individually justified, which is how a size limit stops
# meaning anything.
#
# The researcher's decision was to raise the affected entries ONCE,
# deliberately, rather than split. The reasoning is the one AGENTS.md
# already gives: these modules are cohesive, and splitting a file to
# satisfy a NUMBER is the premature-abstraction failure the guidance
# warns about -- the work here is many small tasks across a few
# concepts, not a new responsibility arriving. A split may still be
# right later; it should be triggered by a real seam, not by this.
#
# What this ruling does NOT license: a NEW module written over the cap,
# a rise for any reason other than adding carrier plumbing to an
# existing route, or letting these entries drift upward again
# afterwards. When the migration stops, these numbers are debt like
# every other entry here and may only fall.
#
# Clarified 2026-08-06, because an agent read the line above as
# ambiguous and was right to ask. "A new module over the cap" means a
# newly WRITTEN module, not an existing module taking its first entry
# here. An existing module that crosses 800 for the first time while
# gaining carrier plumbing takes an entry like any other — testRoutes.py
# did, at 802. The agent that hit it first trimmed to exactly 800 and
# then reverted, because reaching the number required deleting the blank
# line after each docstring summary. That reversal was correct and is
# the point of the whole ruling: deforming source to satisfy a count is
# the outcome this exists to prevent, and a two-line overshoot is not
# evidence of a god module.
# ---------------------------------------------------------------------

I_MODULE_LINE_CAP = 800

DICT_GRANDFATHERED_MODULE_LINES = {
    # NEW at 818 (2026-10-17): the v13 -> v14 migrator, which writes
    # nothing on purpose (design D7: the one determinism question
    # starts unanswered) and says why at the length that needs. One
    # cohesive responsibility -- every schema step in one ordered
    # chain -- so the module is not split around it.
    "workflowMigrations.py": 818,
    # NEW at 801 (2026-10-14): the interrupted-download classifier joins
    # the remnant scanner. The module's stated purpose is one classifier
    # per kind of leftover, each worded with its evidence and tier, and
    # a partial download on the host is a fourth kind, not a second
    # responsibility. The seam a split would cut -- "classifiers that
    # read the daemon" from "classifiers that read the host" -- already
    # runs through the keep-alive classifier, which is host-side too.
    "remnantScanner.py": 801,
    # NEW at 852 (2026-09-21): a fourth background loop — the
    # ten-minute reclaim of disposable containers a crashed process
    # stranded. It belongs with the other three: this module's stated
    # purpose is lifespan registration and the loops that hang off it,
    # and the loop's Docker half was deliberately pushed down into
    # disposableContainer so only the schedule lives here. The real
    # seam in this file is the idle-shutdown watchdog — its busy
    # predicates are close to half the module and change for entirely
    # different reasons from lifespan plumbing — and splitting THAT is
    # the conversation this entry is deferring, not avoiding.
    # 852 -> 885 (2026-10-01): the watchdog tick runs its daemon probes on
    # worker threads, and the reaper reads the probe's snapshot.
    # 885 -> 892 (2026-10-14): a live containerization vetoes the idle
    # self-exit beside the council's and the reproduction's vetoes, for
    # the same reason as both.
    # NEW at 802 (2026-10-28): the hub registers the environment
    # rename's startup recovery beside the conversion's.
    # 802 -> 803 (2026-10-29): the X11 authorization lifecycle is
    # registered beside the rename recovery.
    # 803 -> 804 (2026-10-29): the project egress lifecycle is registered beside the X11 one.
    # 804 -> 805 (2026-11-04): the reach-approval routes are mounted beside the image-trust ones.
    # 805 -> 807 (2026-12-03): the environment-name route module is mounted beside the reach-approval one.
    # 807 -> 809 (2026-12-04): FastAPI's native request telemetry is switched off (nativeTelemetry.py).
    # 809 -> 810 (2026-12-08): the build-config patch routes are mounted on the hub control plane (merged with main, re-measured).
    "appFactory.py": 810,
    # 892 -> 897 (2026-10-28): a live environment rename vetoes the idle
    # watchdog, on the conversion's terms.
    # 897 -> 929 (2026-10-28): the idle watchdog's work vetoes become
    # flistHubBusyReasons, the one predicate Quit asks too, naming every
    # in-flight carrier mutation; both end the hub through one signal.
    "serverLifespan.py": 929,
    # NEW at 823 (2026-10-09): the orphan terminator, which rebuilds a
    # dead hub's terminal records from the journal and ends them, and
    # the record-free group terminate-and-prove the CLI-shell lane
    # shares. Both are the one exit every terminal session has, so
    # they belong beside it; the CLI lane itself was split out into
    # cliShellContainment.py for exactly that reason.
    # 823 -> 834 (2026-10-09): the remnant scanner asks whether a drain
    # is in progress before attributing a container's sessions.
    "terminalContainment.py": 834,
    # NEW at 819 (2026-10-01): the credential test publishes only
    # sanitized sentences (fsSanitizeJobDetail) and records an
    # unexpected fault by type; one cohesive job module.
    "agentCouncilCredentialTest.py": 819,
    # NEW at 873 (2026-09-16): the manifest-body hydration helpers
    # moved here from pipelineRoutes when the readiness snapshot seam
    # became their second caller -- an unhydrated readiness snapshot
    # had the pre-flight reporting a complete manifest as incomplete.
    # Cross-route request helpers are this module's stated purpose.
    # RAISED to 893 (2026-09-21): one more refusal of exactly that
    # kind -- fnRefuseUnusableContainerFields, which grades a create
    # request's container-identity fields with the build preflight's
    # own check. It landed here rather than in registryRoutes
    # precisely BECAUSE that module is the one this ratchet exists to
    # contain, and registryRoutes falls to 2328 in the same commit.
    # RAISED to 934 (2026-09-24): fnRefuseSaveIntoAnotherProject, the
    # refusal a workflow save meets when the container has switched to
    # another project since the workflow was read. It sits beside the
    # carried save it guards, which must refuse before its carrier
    # opens a journal record.
    # 934 -> 936 (2026-10-02): the save-time refusal also grades the x11Forwarding conflict.
    # 936 -> 940 (2026-10-24): a committed workflow save announces an
    # in-container agent's change to the open tab (researcherNotices
    # holds the logic).
    # 940 -> 946 (2026-10-27): the post-push verify asks the resolver
    # whether the project has the remote, never a dictRemotes key.
    # 946 -> 956 (2026-10-27, review): a refusal the verify's own
    # configuration raised is relayed in the push's warning.
    # 956 -> 978 (2026-10-28): the shared 409 for a lifecycle lock that
    # another operation holds, used by every route module that takes it.
    # 978 -> 991 (2026-11-07): the post-push verify carries its failure
    # back, as the manual verify route does; raised in the worker, it
    # quarantined the container over a verify that wrote nothing.
    # 991 -> 1009 (2026-12-27): the fingerprints a saving route hands the page moved here from testRoutes, because a second route module answers with them.
    # 1009 -> 1035 (2026-12-27): the workflow-fingerprint check moved here from stepRoutes, because the test-answer routes need it too: they name a step by position.
    "routeContext.py": 1035,
    # NEW at 808 (2026-09-03): conftestManager.py sat at exactly the
    # cap and crossed it when the generated conftest gained the walk
    # that locates the project repo from its own file. The stamped
    # path is where the repo lived when the file was GENERATED --
    # inside a container -- so every clone of a published project
    # carried a literal naming a directory that exists nowhere on the
    # reader's machine, and running the project's own tests died
    # creating it. Five of the eight lines are the walk itself; it
    # belongs in the prologue because the container has no vaibify to
    # import from. Not a second responsibility: this module's one job
    # is composing that file.
    # RAISED to 908 (2026-09-04): the walk added the day before was
    # correct and unreachable. A researcher's clone carried conftests
    # generated at the PREVIOUS version, the refresh that replaces
    # them is memoised per hub process and runs only at connect, so a
    # pull reinstated the old copy and reopening the project re-probed
    # nothing -- every test tier of every step reported exit 1 over a
    # run that had printed "1 passed". Three additions, all one
    # responsibility: the marker write is split out and its hook
    # guarded so bookkeeping can never fail a session,
    # flistRefreshConftestsForRun re-probes at the moment the file's
    # content matters, and _fsDescribeRefreshFailure gives a refresh
    # the hub could not perform a sentence on screen instead of a
    # swallowed log line.
    # 908 -> 1221 (2026-10-07): the generated conftest records each
    # test's own outcome instead of one verdict per run -- outcome
    # hooks for call, setup and teardown, collection reports, the
    # normalizing of node ids to the step directory, the locked
    # read-modify-write of the marker -- and the writer half of the
    # marker contract and the shared unique-temporary-path derivation
    # are transcribed into it from their host modules, and a session
    # keeps every file it ran, not only the dashboard's test_*.py.
    # Still one job: composing that file. The seam this module could be
    # split along is the template text against the deploy and refresh
    # logic, which change for different reasons; no force has made that
    # split necessary yet, so it is recorded here, not taken.
    # 1235 (2026-10-11): the refresh's version probe learned to report a
    # step with no tests/ directory, so a refresh stops creating one --
    # the deploy-and-refresh half, the same job.
    # 1235 -> 1458 (2026-10-12): the committed conftest became a fixed
    # LOADER (its text is a constant here, ~60 lines, pinned by hash)
    # and the generated plugin moved into the self-ignoring
    # .vaibify/pytestPlugin/, so a vaibify release never again rewrites
    # a file a published project committed. The deploy-and-refresh half
    # grew by the plugin's paths, its confined write, and the shared
    # probe-migrate-refresh core. Still one job -- composing and
    # deploying the test-marker plugin. The seam recorded above is now
    # three texts (loader, plugin template, transcriptions) against the
    # deploy logic; still no force to split it.
    # 1458 -> 1487 (2026-10-15): the plugin fills {sPlotDirectory} and
    # {sFigureType} as the host does, so a templated plot is hashed;
    # the plugin cannot import the host resolver, so its mirror lives
    # in the template it belongs to.
    # 1487 -> 1488 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    "conftestManager.py": 1488,
    # NEW at 854 (2026-08-02): containerOwnership.py crossed the cap
    # when the ownership IDENTITY joined it — the recorded
    # (prior-owner, lease, generation, session) tuple an in-flight
    # operation runs under, and the comparison that says whether the
    # live record is still it. It is deliberately here and not in a new
    # module: it is a statement ABOUT an OwnerRecord, read in the same
    # breath as the record's own fields, and a separate module would
    # invite a second, drifting notion of what "the same ownership"
    # means — which is the bug class it exists to close.
    # +43 (2026-08-02): the single poison-and-fence writer and the
    # single clearer. Poison and fencing are one act, and the fence
    # needs the lane on ConnectionRecord, so both live beside the
    # record they act on.
    # +9 (2026-08-08): the agent-token mint is mode-aware (host-mode
    # decision 6) — a host project's credential is UNMINTED, not
    # undelivered, and the branch lives inside the mint so no caller
    # can forget it.
    # 907 -> 952 (2026-08-27): every ownership transition announces
    # itself in the log. A live hub lost a session's lease with zero
    # operator-visible trace; the lines live at the commit points they
    # describe (tests/testLifecycleLogging.py pins them).
    # 952 -> 956 (2026-10-01): type-only imports name the annotations.
    # 956 -> 958 (2026-10-09): a refusal body says whether the lock was
    # held or the journal was busy, so the claim path can word a retry.
    "containerOwnership.py": 958,
    # NEW at 822 (2026-08-20, remediation R6): councilRoutes crossed the
    # default cap when the three exhausted-round exit routes and the
    # credential-gate refusal joined it. One cohesive responsibility —
    # every route is a campaign-lifecycle action over the same
    # principal/identity guards; splitting the exits into a second
    # module would scatter the guard ordering the module docstring
    # states, which is the drift the R2/R3 fixes exist to prevent.
    # +96 (2026-08-20, remediation R10/R12/R1): the credential-gate
    # refusal helper, the real stale-baseline producer (a typed read —
    # a declared lane may make no general exec), and the mode-(b)
    # carrier admission around the snapshot capture, which the live
    # controller lane demanded (an unadmitted capture exec refused at
    # the funnel, exactly as designed). All read at the same
    # principal/identity guard points as every other campaign action.
    # +58 (2026-08-20, review fixes): start resolves the project image
    # BEFORE the credential gate so the evidence record's image pin is
    # always compared; the credential-stager closure the production
    # factory stages the runner login through (route-built, because
    # the controller must not import the route context); and the
    # staleness producer gained its content axis (the per-path
    # identity digest the porcelain digest cannot see).
    # +28 (2026-08-20, second-review fixes): the resolver returns the
    # IMMUTABLE image id (a repointable tag cannot pin the CLI the
    # evidence record vouched for), capabilities resolves and compares
    # that same id instead of evaluating the gate image-blind, and
    # delete disposes the controller runtime before removing durable
    # storage.
    # +28 (2026-08-21): R10's launch-time login-presence probe — the
    # gate says the maintainer's evidence permits paid work in this
    # image, this says the project actually HAS a login to copy, and it
    # refuses before the campaign registers or any runner exists.
    # +16 (2026-08-21): capabilities carries the adapter's model
    # discovery (design 8.2 amendment — labelled un-verified aliases
    # for the subscription backend, live enumeration for the API one)
    # so the picker stops being free text and the discovery code stops
    # being unreachable.
    # +7 (2026-08-22): capabilities marks a SHUT GATE distinctly from a
    # wrong project type, so the toolbar can offer instructions for the
    # one case that has any. The marker is a route-shaped fact — what
    # this payload means to a client — so it belongs with the payload
    # rather than in a new module.
    # +38 (2026-08-22): the capabilities pre-flight — one call and the
    # helper that downgrades the capability through the SAME
    # bAvailable/sReason pair every other refusal uses, rather than
    # growing a second unavailable-shaped concept for the toolbar to
    # learn.
    # +67 (2026-08-22): _fsResolveDominantRepositoryPath and the
    # principal branch that uses it, so a Blank Project — no steps
    # defined yet, arguably the state a planning council helps most —
    # can convene against its tracked directory. Resolving WHICH repo
    # a campaign is about belongs beside the principal that carries
    # it; a separate module would put the identity and its resolution
    # a call hop apart for one caller.
    # +38 (2026-08-22): the directory CHOICE — the request field, its
    # server-side validation against the tracked set, and publishing
    # the candidates for the convene form. The first cut demanded
    # exactly one tracked directory, which told a researcher whose
    # toolkit container legitimately tracks nine to untrack eight.
    # Asking belongs with the principal it resolves.
    # 1198 -> 1267 (2026-08-22): the snapshot pre-flight became a
    # decision rather than a verdict. A repository whose only problem
    # is named oversized files now stays convenable, the offending
    # files travel to the form, and a per-candidate feasibility route
    # answers one directory at a time — because weighing all nine of a
    # toolkit container's repositories on every capabilities poll would
    # spend a metadata walk each on a question nobody asked. All three
    # are the same responsibility this module already owns: resolving
    # WHICH repository a council is about and what it may carry.
    # 1267 -> 1278 (2026-08-24): the READ routes accept the chosen
    # directory too, not only start. A toolkit container tracks several
    # repositories, so a bare read could not resolve which one it meant
    # and answered 409 on every poll — freezing a live panel for an
    # entire deliberation.
    # 1278 -> 1305 (2026-08-25): the per-decision answer body, and the
    # gate grouping derived on READ. Derived here rather than stored on
    # the gate so it applies to a campaign already waiting at one.
    # +2 (2026-08-25): questions held for a gate that never opened are
    # derived on read too, so an interrupted campaign can show them.
    # 1307 -> 1312: and the phase in flight is re-checked on read, so
    # the raw record never reaches a screen unguarded.
    # 1312 -> 1481 (2026-08-25): the ask-the-chairbot lane — read,
    # open, ask, close. Initially NOT split out, because a separate
    # module would have had to import five of this one's private
    # helpers.
    # 1481 -> 1505 (2026-08-25): every campaign-scoped route can now
    # be TOLD which tracked directory it means, not only the reads.
    # On a project tracking several, a researcher could watch a
    # council and not answer it.
    # 1530 -> 1074 (2026-08-26): the ratchet forced the conversation
    # the 2026-08-25 note deferred, and the continuation plan's answer
    # dissolved its objection: the shared guards were hoisted to
    # ``councilRouteGuards.py`` (a non-route module both skins may
    # import), so the chat lane moved to ``councilChatRoutes.py``
    # without importing anybody's privates. The conversation lane
    # registers its own commands, owns its own session lifecycle and
    # changes for its own reasons — a real fault line once the guards
    # stopped being this module's privates. (+3 the same day: the
    # campaign-name field's comment stopped promising uniqueness the
    # store does not enforce.)
    # +62 (2026-08-26): the plan.md deliverable — GET
    # /{sCampaignId}/plan.md renders the candidate through the ONE
    # composer acceptance uses (a council that dies at a gate still
    # yields its plan), with the staleness sentence composed here
    # because only the route may read the live repository. A
    # campaign-lifecycle read at the same guard points as every other
    # campaign route.
    # +110 (2026-08-26): the resume route, the shared rebuild-materials
    # builder the three gate-answer routes thread to the controller
    # (paid work relaunching passes the same gates start passes), the
    # stop-clear request body, and the GET response's liveness +
    # stopping-point pair the panel renders resume from.
    # +47 (2026-08-27, review fix R2): the retry route, through
    # the same paid-work gates as start and resume.
    # +19 (2026-08-27, review round 2): the retry request body
    # (the explicit stop-clear choice) and the detail route adopting
    # the store-aware stopping point.
    # +implementation councils (2026-08-28, researcher direction):
    # the kind-aware walk, the patch schema, the seeded convene and
    # the patch artifact. One cohesive protocol addition across the
    # modules that already own each seam — no module gained a
    # second responsibility.
    # 1372 -> 1394 (2026-08-28): every login pre-flight is handed
    # the campaign's OWN turn budget, so the refusal names the real
    # number rather than a default the researcher may have changed.
    # 1394 -> 1447 (2026-08-29), two changes landing together and
    # MEASURED on the merged file, never summed from the two branch
    # numbers (1441 and 1400): a ceiling ratchet reconciled by addition
    # passes green while describing a file that does not exist.
    # The pause route — the deliberate stand-down that stops after the
    # CURRENT PHASE and stays resumable, distinct from the stop that
    # archives — plus the campaign read that serves charter 1.7.0's
    # notes channel beside the decision grouping it already derived.
    # Both ride existing paths; the module gained no second concern.
    # +1 (2026-08-29): the pause route binds its campaign id like every
    # other campaign-scoped route. The merge is what exposed it — pause
    # was written before that contract existed and the repo-binding
    # branch had no pause route to catch, so neither branch's suite
    # could fail on it and both were green.
    # 1448 -> 1458 (2026-08-30): the accepted-plan seed accepts a
    # source that has ALREADY been handed to an implementation council,
    # not only one in planAccepted. Requiring planAccepted alone made
    # the first implementation council a one-way door — a researcher
    # whose implementation failed was told to "accept the plan first"
    # about a plan they had accepted. Ten lines, on the guard that was
    # already there.
    # 1458 -> 1494 (2026-08-30): retry accepts a raised output
    # budget and applies it to the campaign, so retry can change
    # the condition that caused the failure rather than repeat
    # it.
    # 1525 -> 1528 (2026-09-29): each credential stager is built for the campaign's
    # pinned image, so every turn's admission checks consent for it.
    # 1528 -> 1571 (2026-09-29): the snapshot scope travels from the start
    # request into the campaign, the capture and the staleness poll, and
    # capabilities reports readiness (contract C).
    # 1571 -> 1574 (2026-10-01): a sealed plan that is only the redaction
    # marker is never the implementation council's seed.
    # 1574 -> 1580 (2026-10-01): the participant model id is validated
    # against the shared plain-id pattern.
    # 1580 -> 1581 (2026-10-06): the capabilities answer carries each
    # provider's own reason it has no copyable login.
    # 1581 -> 1585 (2026-10-26): the snapshot capture is bounded by the
    # council kind's own ceiling, so a read-only council keeps the whole
    # working tree and a full-sandbox one keeps half of it free.
    # 1585 -> 1616 (2026-11-07): the Agent tabs page back through the durable event log.
    # 1616 -> 1628 (2026-12-07): the capabilities and per-directory
    # feasibility reads run their container walks in a worker thread,
    # and capabilities weighs the git-tracked scope only when a click
    # asks; opening a large project used to stall the whole hub.
    "routes/councilRoutes.py": 1628,
    # NEW at 845 (2026-08-20, remediation R5): agentCouncilContext
    # crossed the cap when the coherence check became a real algorithm —
    # two independent pre/post per-path observations plus archive-member
    # matching by git blob identity. Capture and coherence are ONE
    # responsibility: the coherence refusal is what makes a sealed
    # snapshot a snapshot, and a separate "coherence module" would split
    # the refusal from the stream it judges, inviting the drift the
    # check exists to catch.
    # +16 (2026-08-20, remediation R11): the recorded
    # agent-instruction-file policy decision in the module docstring —
    # a decision that must live beside the exclusion table it governs.
    # +47 (2026-08-20, review fix): the observation widened to EVERY
    # present path and the archive match became total (an unobserved
    # file or symlink member refuses), closing the clean-file
    # change-then-revert hole; plus the per-path identity digest the
    # staleness comparison rides. Same one responsibility: what makes
    # a sealed snapshot a snapshot.
    # +49 (2026-08-22): fdictAssessSnapshotFeasibility — the same
    # bounds this module already enforces mid-capture, answered from
    # metadata so a council can be refused BEFORE a researcher writes
    # a question. It belongs here precisely because the bounds do: a
    # pre-flight living anywhere else is a second opinion about what
    # a snapshot accepts, and the two would drift.
    # 965 -> 1124 (2026-08-22): the snapshot bounds became per-capture
    # and machine-scaled, and the researcher gained a reviewed way to
    # omit a file the bounds would refuse. Both belong here: the module
    # that ENFORCES a bound is the one that must state it, and an
    # exclusion honoured anywhere else would be a second authority on
    # what a snapshot contains. The arithmetic of what this machine
    # allows is split out to agentCouncilCapacity, which is a genuinely
    # different question with a different reason to change.
    # 1132 -> 1164 (2026-08-24): a .gitignore'd path is omitted and
    # recorded rather than refusing the whole capture. It belongs to
    # this module's existing responsibility — what a snapshot contains
    # and why — and the reason it is here rather than in the exclusion
    # POLICY table is that the answer comes from git per repository,
    # not from a fixed component list.
    # 1191 -> 1219 (2026-08-25): the sealed-snapshot READER moves in
    # beside the writer. Three call sites were composing
    # <store>/<campaign>/snapshot/... by hand, which is a layout
    # spelled in several places and checked in none.
    # 1219 -> 1358 (2026-09-29): the per-path git-tracked capture. It must live
    # here: testGetArchiveKeepsExactlyItsTwoHomes pins get_archive to this
    # module; the scope's definition, observation and inventory live in
    # agentCouncilSnapshotScope.
    # 1358 -> 1404 (2026-10-02): the credential-exclusion policy grew
    # nine entries plus prefix and component-sequence matching; it is
    # the same responsibility (what a snapshot contains and why).
    # 1404 -> 1429 (2026-10-26): the pre-flight says whether the
    # full-sandbox ceiling also fits, and a size refusal the reserve
    # caused names the ways to narrow the snapshot.
    # 1429 -> 1437 (2026-10-26): the manifest records the runner sizes
    # the capture was bounded by, for the member's execution note.
    # 1437 -> 1471 (2026-10-30, approved by Rory): both archive reads
    # refuse by name when a deleted managed secret explains a NotFound,
    # rather than raise the SDK error inside the carrier worker.
    "agentCouncilContext.py": 1471,
    # NEW at 837 (2026-08-26): the store crossed the default cap when
    # the durable provenance sidecar landed — the evidence ledger's
    # recorded state and the turn counter now survive a hub restart
    # (design 7.5 lists the ledger as part of the durable record; the
    # reload used to rebuild it EMPTY). One cohesive responsibility:
    # the sidecar is written and read by the same checkpoint class,
    # beside the same campaign record, with the same private-file
    # discipline as everything else the store persists.
    # +80 (2026-08-27, review fixes R2/R3): lost provenance is
    # MARKED on reload and refused by the mint and the evidence
    # funnel (an absent sidecar under recorded activity is not an
    # empty history), and retirement marks a retired attempt's ledger
    # entries — preserved, never deleted.
    # +17 (2026-08-27, review round 2): the store-aware stopping
    # point gains its detail-lane entry point, so the list and the
    # open panel derive one answer about lost provenance.
    # +implementation councils (2026-08-28, researcher direction):
    # the kind-aware walk, the patch schema, the seeded convene and
    # the patch artifact. One cohesive protocol addition across the
    # modules that already own each seam — no module gained a
    # second responsibility.
    # +pause (2026-08-29, researcher request): the deliberate
    # stand-down — stop after the CURRENT PHASE, resumable, and
    # distinct from the stop that archives. One flag on the record,
    # one boundary check in the walk, one command, one route, and
    # the surfaces that must never confuse the two. It rides the
    # existing crash-resume machinery rather than adding a second,
    # so no module gained a second responsibility.
    # 982 -> 999 (2026-08-30): two listing fields and their reader.
    # sCampaignKind, because a planning and an implementation council
    # read alike in a list; and sAcceptedPlanPath, probed from disk so
    # the listing can say where a plan landed instead of a researcher
    # having to catch a five-second toast. Both belong to the summary
    # this module already composes — same responsibility, more of it.
    # 999 -> 1017 (2026-10-01): credential redaction by span
    # (fsRedactCredentialSpans) instead of replacing the whole text.
    # 1017 -> 1071 (2026-10-01): retention deletes only settled campaigns,
    # oldest checkpoint first, instead of the first one alphabetically.
    # 1071 -> 1141 (2026-11-07): every council event is also appended to the campaign's durable log, a reload refills the ring from it, and retention spares campaigns holding a conversation.
    "agentCouncilStore.py": 1141,
    # NEW at 803 (2026-08-25): crossed the default cap by four lines,
    # all of them one more entry in DICT_EMPTY_TURN_EXPLANATIONS — the
    # out-of-memory case, which the gateway only started reporting the
    # same day. The table is this module's own vocabulary for "the turn
    # came back empty and here is why", so there is no seam to split
    # along: the alternative homes an explanation away from the state
    # machine that consults it. Still one responsibility.
    # 803 -> 815 (2026-08-25): a question raised before synthesis is now
    # HELD rather than gated on, so the researcher reads it against a
    # plan instead of against an empty Plan tab. The twelve lines are
    # the branch that parks them plus the round key that holds them —
    # both in the phase-settle path that already decides what a settled
    # phase means. Same responsibility, one ordering later.
    # 815 -> 826 (2026-08-25): a recorded answer captures the questions
    # it answered, because the gate holding them is discarded on the
    # very next line and the next round would otherwise be handed bare
    # prose. It belongs at the point of record — anywhere else and the
    # questions are already gone.
    # 826 -> 836 (2026-08-25): per-decision answers. The server composes
    # the prose FROM them so the readable and machine-readable records
    # cannot disagree, and that composition has to happen where the gate
    # is still in hand — one line later it is cleared.
    # 836 -> 881 (2026-08-25): the engine records the phase it is
    # running and who is running it. It belongs in the engine because
    # the engine is the only thing that knows — a turn record appears
    # only once its turn has settled, so no reader can derive an
    # in-flight phase from the campaign, and a council mid-cross-review
    # read as hung for its whole duration.
    # +205 (2026-08-26): the durable phase-attempt record — opened
    # before the first launch with its eligible set and completion
    # rule, turns-settled only when that rule is met, outcome settled
    # atomically with the transition that decides it, plus the
    # deterministic settlement replay recovery reads. The record and
    # the loop that writes it are one lifecycle; a separate module
    # would put every settlement call a hop away from the transition
    # it must precede (continuation plan section 2).
    # +94 (2026-08-27, review fix R2): retirement — the attempt
    # binding evidence is written under, and the transaction that
    # restores the pre-phase state, moves the attempt and its turns
    # into the retired record, and re-enters planning in one
    # checkpoint. Retirement inverts what the attempt captured, so it
    # lives beside the capture.
    # 1180 -> 1193 (2026-08-27): a failed turn logs a WARNING naming
    # the campaign, participant, model, and reason — the dashboard
    # showed a model failure the hub log knew nothing about
    # (tests/testLifecycleLogging.py pins the line).
    # 1193 -> 1209 (2026-08-27): the limit/auth/cli-error empty-turn
    # explanations, carrying the CLI's own message so the researcher
    # reads the reset time.
    # 1209 -> 1214 (2026-08-27): the network-unreachable
    # explanation.
    # +implementation councils (2026-08-28, researcher direction):
    # the kind-aware walk, the patch schema, the seeded convene and
    # the patch artifact. One cohesive protocol addition across the
    # modules that already own each seam — no module gained a
    # second responsibility.
    # 1271 -> 1318 (2026-08-28): a SIGKILLed runner says so, names the
    # exit code, and ACQUITS the council's own bounds — the record held
    # all of it while the card said only "the cause is outside what the
    # turn can see".
    # 1324 -> 1512 (2026-08-29), MEASURED on the merged file rather
    # than taken from either branch (1377 pause, 1459 charter): two
    # endings landed together. The deliberate PAUSE — stand down after
    # the current phase, resumable, distinct from the stop that
    # archives — and the deliberation summary of a council that never
    # converged. Both ride the round/phase/attempt machinery this
    # module already owns, and the pause rides the existing
    # crash-resume path rather than adding a second continuation. The
    # engine gained two more endings, not a second responsibility.
    # 1512 -> 1521 (2026-08-30): the stall explanation, which is a
    # new way for a turn to end and belongs beside the other four.
    # 1549 -> 1550 (2026-09-29): a raised turn may name its own failure
    # class, so a refused credential admission is not filed as a
    # transient transport fault.
    "agentCouncil.py": 1550,
    # 931 -> 1110 (2026-08-29): charter 1.7.0 — clause 6's notes field
    # and the deliberation-summary phase instruction plus its schema
    # extension. This module IS the instruction contract and the turn
    # schema; growing the contract is what growing it looks like.
    # 1213 -> 1275 (2026-09-29): the approved git-tracked scope paragraph
    # participants are told (ruling 4); this module IS the instruction
    # contract, so its wording lives here.
    # 1275 -> 1281 (2026-10-01): the version-history entry for charter
    # 1.8.0, which records the missed bump of clauses 6 and 7.
    # 1281 -> 1178 (2026-10-26): the evidence claim contract moved to
    # agentCouncilEvidenceContract.py, which changes with evidence policy
    # rather than with the protocol text.
    # 1178 -> 1269 (2026-10-26): charter 1.9.0's clauses for using the
    # copy, and the per-kind execution notes a member and the chat read.
    # 1269 -> 1271 (2026-10-26): the note says the working tree is
    # noexec, measured in a runner, so scripts run through interpreters.
    # 1271 -> 1273 (2026-10-27): a full-sandbox working tree is
    # executable, so that sentence goes; the validator reads a verdict
    # only when it is text and applies the non-blank pattern the schema
    # states.
    "agentCouncilCharter.py": 1273,
    # NEW at 810 (2026-08-29): the notes derivation joins the decision
    # grouping and the held-question descriptor. All three are the same
    # responsibility — reading a settled record into what a researcher
    # is entitled to be shown at a gate — so it lands beside them
    # rather than in a fourth module nobody would look in.
    "agentCouncilResolution.py": 826,
    # NEW at 849 (2026-08-20, second-review fixes): the gateway crossed
    # the default cap when the egress backstop joined it —
    # fdictSweepCouncilEgressLeftovers (which deliberately enumerates
    # from the durable store and reuses the two existing removal
    # probes, adding no new SDK blind spots) and the council label on
    # the proxy create so the labeled reconcile can settle a proxy
    # whose campaign record is gone. One responsibility: the sole
    # council SDK authority, and the sweep is its crash-recovery leg.
    # +13 (2026-08-21): the gateway carries the project container its
    # council work belongs to, and stamps it onto every runner and
    # proxy it creates. It lives on the gateway rather than on each
    # create call precisely so there is ONE place the owner can be
    # forgotten — the alternative threaded a new argument through four
    # signatures and four call sites, which is more surface for the
    # same fact. Still one responsibility.
    # 862 -> 889 (2026-08-25): the bounded turn returns the observed
    # stream size and the container's own OOMKilled state. Both were
    # read by the diagnosis before anything produced them — one
    # reported a constant zero, the other was never asked. Seven of
    # those lines are the comment explaining why the two inspect
    # results are bound before they are read; re-chaining them spends
    # blind-spot budget per link, which is not visible at the call.
    # 889 -> 897 (2026-08-25): the egress sweep's docstring stated the
    # premise that WHICH campaigns are sweepable is obvious ("no drive
    # survives a restart"). It is not — a second hub's live campaigns
    # sit in the same machine-wide store — so the correction is recorded
    # where the next reader of this function will find it.
    # 897 -> 914 (2026-08-25): the egress proxy's memory ceiling
    # rose to 1 GiB, and the reason it rose — seven observed OOM
    # kills, and why headroom is not the real fix — is recorded
    # beside the constant rather than in a commit message.
    # 914 -> 927 (2026-08-27): the proxy-image resolver probes local
    # presence by the digest pin before pulling — pull-always refused
    # a retry over broken registry DNS while the reviewed bytes sat on
    # disk.
    # 927 -> 943 (2026-08-27): the presence probe became
    # create-then-pull-on-miss so the blind-spot ratchet could keep
    # falling; the create moved into a named closure the retry helper
    # drives.
    # 943 -> 951 (2026-08-30): the stall window threaded to the
    # pump, and a stall joining the two breaches that already kill
    # the container. Detecting silence and leaving the runner alive
    # would be worse than the failure it replaces.
    # +46 (2026-09-02): OOM attribution grew its cgroup-counter half
    # after the daemon's State flag missed an exec-level kill twice in
    # one CI day -- the counter read reuses the existing exec-stream
    # helpers, and the combiner is shared pure code in
    # disposableSpecification, so the growth is the two thin adapters
    # and their docstrings.
    # +30 (2026-09-02): the breach path stops laundering a daemon
    # race into an exit code, and the kill helper verifies the kill
    # against the daemon's own answer with bounded retries -- the
    # wedged daemon it defends against absorbs the first kill while
    # reporting success (measured live).
    # +2 (2026-10-27): runner creation passes on whether the writable
    # mounts are executable; the runner module composes the options.
    # 1029 -> 1057 (2026-10-29): the proxy launch reads the internal
    # network's subnet so the proxy binds only its internal address.
    "agentCouncilDockerGateway.py": 1057,
    # NEW at 817 (2026-08-21): the launch-time credential PRESENCE
    # probe and the credential-specific read cap join the adapter that
    # already owns every other credential-lane rule. One cohesive
    # responsibility: what the runner backend may read, copy, and
    # claim about a login.
    # +7 (2026-08-21): the credential read moved to the BOUNDED
    # adapter and maps an over-ceiling answer to RunnerCredentialError,
    # so the launch probe answers 409 instead of letting a ValueError
    # surface as a 500.
    # +36 (2026-08-22): the staged login carries the token's SCOPES, and
    # the two docstrings explain why at length. The prose is most of the
    # growth and it is the point: the previous docstring asserted the
    # access token alone was the narrowest document the CLI can read,
    # which was never measured and was false — the CLI answers "Not
    # logged in" without scopes. A measured field table beats a
    # confident sentence, and it belongs where the next reader will
    # otherwise re-derive it from a failed paid turn.
    # 860 -> 926 (2026-08-24): the credential lane learned to refuse an
    # EXPIRED login before a runner is built, and to say why in prose
    # rather than a boolean. Both belong to the responsibility this
    # module already owns — turning the project's persisted login into a
    # runner credential — and the expiry check must live beside the
    # extraction it guards, or a second caller would extract without it.
    # 926 -> 957 (2026-08-24): an empty structured result now says
    # WHICH empty it is — a stream that ended with no result event, or
    # a result event carrying no text. The diagnosis belongs beside the
    # extraction that produces it; anywhere else it would be a second
    # reading of the same event list.
    # 957 -> 971 (2026-08-24): an empty result caused by a RATE LIMIT
    # is named as one. The signal is a distinct stream event type, and
    # a rate limit can truncate a turn before any result event exists —
    # so fsClassifyTurnFailure, which reads only the result event,
    # could never have seen it.
    # 971 -> 988 (2026-08-24): the empty-result diagnosis reads the
    # EXECUTION record (wall-clock kill, elapsed time, exit code), not
    # just the event stream. A turn killed at its time budget looks
    # identical to a model that stopped, from the events alone.
    # 988 -> 1002 (2026-08-25): the empty-result diagnosis records the
    # OUTPUT-CAP kill as well as the wall-clock one. The gateway kills
    # on either, only one was recorded, and two wrong causes were
    # argued from the resulting record.
    # 1002 -> 1008 (2026-08-25): the OOM verdict joins the empty-result
    # diagnosis, so exit 137 no longer means "somebody killed this".
    # 1008 -> 1063 (2026-08-25): the PROSE half of a result — the
    # verbatim text and a researcher-facing explanation of an empty
    # stream — for the ask-the-chairbot lane, composed from the same
    # diagnosis the structured lane records so the two cannot
    # disagree about which bound a turn hit.
    # 1063 -> 1096 (2026-08-25): the result parser stopped requiring
    # a code fence to be the FIRST thing in the text. A live council
    # discarded a complete, schema-valid cross-review because one
    # sentence of preamble preceded the block.
    # 1096 -> 1138 (2026-08-27): an is_error result routes to a
    # classified diagnosis instead of the schema validator — a live
    # usage-limit refusal was filed as fifteen schema violations and
    # the retry gate refused a failure that resets on its own.
    # 1138 -> 1149 (2026-08-27): the network-unreachable class —
    # a live retry died "Connection refused" over a mid-restart VM and
    # the gate refused a failure that heals on its own.
    # 1149 -> 1185 (2026-08-28): durations read in the largest
    # informative unit ("0.0 hours ago" read as a broken clock), and a
    # login that cannot outlive one turn is refused before a runner is
    # built — a runner is given no refresh token and cannot renew.
    # 1185 -> 1199 (2026-08-30): the stall failure class, its
    # sentence, and the two execution facts it reports. The module
    # already owns "what happened to a turn".
    # 1302 -> 1349 (2026-10-01): a turn the gateway killed, failed or left
    # empty names the real reason for every provider, from one extractor.
    # 1349 -> 1371 (2026-10-26): the Claude permission flags per council
    # kind, so a full-sandbox member edits and runs its copy (section 8.6)
    # and a read-only one has no shell.
    # 1371 -> 1404 (2026-10-26): the evidence executor applies a
    # modified-state claim's manifest in its fresh sandbox before the
    # command runs; it extends that one seam rather than forking it.
    # 1404 -> 1408 (2026-10-27): a full-sandbox turn and the replay
    # sandbox ask for executable writable mounts, so `./script` and a
    # program a member builds run there and replay the same way.
    "agentCouncilProviders.py": 1408,
    # +2 (2026-07-04): the pipeline WS route claims the exclusive
    # pipeline lane and closes refusals after accept (fnCloseWithCode).
    # +18 (2026-07-07): three exec-free envelope status booleans
    # (bAiDeclarationAttested / bRebuildAttestationCurrent /
    # bOverleafBound) for the Project-block requirement rows — a
    # cohesive extension of the poll-assembly responsibility.
    # +7 (2026-07-08): degenerate-envelope guard — a failed poll
    # snapshot ships null instead of an empty envelope so the client
    # never overwrites good state with "no binaries".
    # +3 (2026-07-09): the bArxivConfigured envelope boolean — the
    # arXiv L2 criteria are opt-in, keyed on the recorded connection.
    # main +3 (2026-07-09): dictMaxMtimeByStep threaded into the level
    # projection so inactive steps with outputs read "unassessed".
    # main +38 (2026-07-10): workflow-epoch reconciliation
    # (_fnReconcileWorkflowEpoch) replacing one-shot reload delivery.
    # +8 (2026-07-12): the poll now hashes declared-binary absolute
    # paths (flistWorkflowBinaryPaths threaded through the snapshot
    # fetch and the collected-mtimes union) so L3 binary-drift is
    # detected out-of-repo. Cohesive with the poll assembly it extends.
    # +7 (2026-07-12): the non-gating L1 binary-staleness warning —
    # fdictBinaryStaleByStep (binary mtime vs step-output mtime)
    # threaded through the level-state payload into the warning
    # projection. Cohesive with the poll assembly it extends.
    # −50 (2026-07-13): removed the container-activity sample /
    # toolbar busy indicator (f07685a) — its load-average threshold
    # false-positived over an idle container, misrepresenting state.
    # +4 (2026-07-14): poll payload exposes sWorkflowFingerprint (the
    # compare-and-swap baseline the frontend sends back on edits).
    # +13 (2026-07-14): poll payload surfaces dictRunState (reconciled
    # bRunning + iActiveStep) so the continuously-polled dashboard
    # reflects any dispatched run — including an in-container agent's —
    # without a separate pipeline-state poll. Cohesive with poll assembly.
    # +11 (2026-07-14): dictRunState now also carries the live
    # wall-clock-budget status (over-budget flag + elapsed/budget) so a
    # hung-but-heartbeating step is distinguishable from a legitimately
    # long one. Computed live, non-gating. Cohesive with poll assembly.
    # +11 (2026-07-16): input-data files join the poll — their paths in
    # the stat batch and dictMaxInputMtimeByStep on the wire. Cohesive
    # with the mtime groupings already assembled here.
    # +87 (2026-07-18): the Replay-axis lane — three exec-free envelope
    # keys (dictAiProvenance / bAiModelsDeclared /
    # bProjectContextFileExists) and the ai_provenance.json stamp
    # maintenance (_fnMaintainAiProvenanceStamp: snapshot-based
    # staleness check, rewrite only on drift) so the stamp stays
    # machine-written. Cohesive with the poll side-effects it extends.
    # +9 (2026-07-18): the create-project one-shot handoff — the
    # agent's request popped from dictProjectCreationRequests into the
    # discovery poll response so the browser opens the wizard once.
    # +19 (2026-07-18): repo-root context-file detection
    # (_fbRootContextCandidateDetected + the two poll booleans) for
    # the project-context adopt affordance (concurrent lane).
    # +52 (2026-07-18): the Prompt Record envelope summary
    # (_fdictEnvelopePromptRecord + sReplayAxisState) riding the poll
    # snapshot (concurrent Replay lane).
    # +195 (2026-07-19): the Supervised-mode watchdog lane —
    # exec-free judgment from this poll's stat batch and snapshot
    # (_flistUnattributedRecentPaths, _fbSnapshotHasRecentEvent,
    # digest ratchet), the rare flag write, and the supervision
    # envelope summary. Cohesive with the poll side-effects it
    # extends; the pure chain/flag logic lives in attributionLog.
    # +3 (2026-07-19): the bPersonalLayerDeclared envelope boolean —
    # exec-free, read from the workflow dict like bAiModelsDeclared.
    # +99 (2026-07-25): dashboard-honesty repairs to the poll's two
    # existing side-effect lanes, not a new concern. The ETag stamp is
    # derived from the whole payload instead of a hand-maintained
    # signal list (dictRunState and the Replay envelope had both
    # fallen outside it); the supervision watchdog moves its judgment
    # inside the try that already guarded its write, judges each
    # change against its own mtime, latches a broken event chain into
    # a permanent flag, and reports container-vs-host clock skew.
    # _flistRecentWatchedChanges and _flistRepoRelativePaths are
    # extractions from functions this lane grew, not additions.
    # +1 (2026-07-26): a top-level import of the single interactive-flag
    # classifier. The clean-outputs builder read ``bInteractive`` raw,
    # so a string or null flag made it skip — or wipe — a different set
    # of steps than the ladder shows.
    # +32 (2026-07-26): _fbReconcileUserVerificationByHash, which runs
    # the pass above after the poll snapshot (the side-effect block
    # has no hashes to consult). Cohesive with the poll assembly.
    # +44 (2026-07-29): host-log-tail agent-lane sanitization —
    # _flistSanitizedIncidents and the lane branch that gives the agent
    # an allowlisted per-container view. Cohesive with the existing
    # host-log endpoint; no new responsibility, no seam to split.
    # +2 (2026-07-31): the pipeline WebSocket threads the session-socket
    # index and browser-session store into the shared serve wrapper
    # (ORPHANED_SESSION slice 1). Two keyword arguments, no new logic.
    # +8 (2026-08-01): the pipeline WebSocket builds the §5 per-frame
    # credential check (ORPHANED_SESSION slice 6) and threads it into
    # the handler. One builder call, no new logic here.
    # +18 (2026-08-02): the pipeline WebSocket refuses a poisoned
    # container at the gate and hands the per-frame backstop the
    # generation admitted at accept, so a transfer fences a live socket.
    # +58 (2026-08-04): _fdictDeleteOutputsUnderTheDrain, the mode-(b)
    # carrier call that closes the migration plan's named live exploit —
    # the clean route's `rm` used to run on a bare asyncio.to_thread,
    # holding no lock, so a transfer arriving mid-delete saw an idle
    # container and committed over it. Justified rather than split: the
    # helper is a single-call extraction from fnCleanOutputs that
    # carries on its parent's one purpose, so splitting would create the
    # artificial seam AGENTS.md warns against, and most of the growth is
    # the docstring recording WHY the drain is held for the worker's
    # life rather than the request's. NOTE FOR THE NEXT MIGRATION GROUP:
    # this module has ten workflow saves and several more routes still
    # awaiting a carrier, so it will keep pressing this ratchet. The
    # next bump should be a conversation about splitting the file, not
    # another line here.
    # +42 (2026-08-06): the conversation happened, and the 2026-08-05
    # ruling atop this table is its outcome — raise once for carrier
    # plumbing, do not split to satisfy a number. This bump is
    # acknowledge-step's mode-(b) helper, whose docstring is most of it:
    # `_fdictGetModTimes` LOOKS like a read and WRITES a scratch path
    # file into the container before it stats, so a route that carried
    # only its workflow save would have been refused at the probe, and
    # that is the trap worth recording where the next reader will meet
    # it.
    # +94 (2026-08-06): the Kill route's three carriers. Two of them are
    # the sweep and the stopped-state write; the third is the one worth
    # recording here, because the cheap migration would not have had it.
    # Kill reads through the RECONCILING reader, so a Kill issued over a
    # runner that already died must still persist that runner's real
    # exit code and sFailureCauseHost — and that write needs its own
    # carrier, injected into the reader rather than performed by the
    # route. Dropping the reconciling reader would have been smaller and
    # would have made the dashboard say "killed (130)" over a crash.
    # +50 (2026-08-06): the manifest verify, the last awaiting route in
    # this module. It reads like a read and is not one at the boundary
    # that decides — flistVerifyManifest re-hashes every pinned file
    # through the GENERAL exec primitive — so it needed a real mode-(b)
    # worker rather than a typed-read declaration, and the two to_thread
    # hops it used to make became direct calls inside that worker.
    # **No route in this module is awaiting any longer.**
    # +3 (2026-08-08): the test-marker fetch stopped naming Docker SDK
    # exception types and asks the connection-level predicate
    # fbErrorMeansContainerUnreachable instead — the re-raise branch
    # for non-substrate errors is the pinned behaviour, not padding
    # (host-mode connections raise plain OSErrors that the old except
    # clause misclassified).
    # +16 (2026-08-08): the pipeline-state read joins the enforced
    # branch (host-mode wave 3). The persister it now passes already
    # existed for the kill route, so the added lines are the
    # declaration, the request parameter, and the comment recording
    # why a route polled every ten seconds may declare mode (b)
    # without holding a drain on a timer — its carrier opens only on
    # the reconcile branch.
    # +5 (2026-08-08): the poll threads the project's MODE into the
    # level gates, because Level 3 is defined by a pinned image and a
    # host project must be told that once rather than handed seven
    # container criteria it can never satisfy.
    # +60 (2026-08-10): Cancel grows a host lane (host-mode wave 5).
    # The container sweep pattern-matches a process table, which is
    # safe only where the whole table is vaibify's; on the host the
    # only thing that may be signalled is a journaled process group,
    # so the two are separate lanes rather than one parameterized
    # one. Not a split seam: both lanes are the kill route's single
    # responsibility, and moving one out would leave the route
    # choosing between two modules by mode — the branch, relocated.
    # +14: the kill route requires the cached workflow inside the
    # container branch, which is the only branch that reads it. The
    # added lines are the reason, not new behaviour: requiring it up
    # front made the stop button depend on the hub's session
    # bookkeeping, so a restarted hub left a researcher's processes
    # running with no way to stop them from the dashboard.
    # +7 (2026-08-13, slice 3): the poll payload carries the
    # exact-source fingerprint beside the canonical one, explicitly
    # distinct -- the exact-source value is the dispatch freshness
    # authority, the canonical serves the edit CAS, and they differ
    # for any hand-edited or migrated project.
    # +19 (2026-08-14, stopped light): the stop marker records the
    # interrupted step as "stopped" in the state it persists and the
    # kill response names it, so a deliberately stopped step no longer
    # displays as never-run (researcher ruling: stopped is its own
    # purple state, never conflated with failed).
    # +23 (2026-08-15, Phase D examinations): two docstring
    # dispositions, no code — the state route's no-workflow 200 is
    # recorded as deliberate (pipeline state is container-scoped),
    # and the file-status route's six ambient-admission save sites
    # are enumerated with their migration shape so the future
    # carrier migration starts from the examination, not from zero.
    # +12 (2026-08-26): the file-status response now stamps
    # iSyncEpoch onto its body. The epoch rode only
    # /pipeline/{id}/state, whose poll runs solely while a run is
    # live, so the dashboard's one poll-free invalidation signal was
    # unobservable on an idle project — a researcher clicking Verify
    # now got a correct server answer and a permanently stale screen.
    # Most of the addition is the comment explaining why the stamp
    # lands AFTER the ETag rather than before it.
    # +8 (2026-08-26): bEnvelopeInGithubMirror on the requirements
    # detail payload. The Level 3 half of the published-copy question
    # needs a field of its own precisely because it must NOT ride the
    # Level 2 sync rows -- that separation is the whole point of the
    # scope split, and sharing a field would undo it in the UI after
    # the gates had been carefully kept apart.
    # +18 (2026-08-26): the scope split reaching the screen —
    # listLevel3EnvelopePaths on the same payload, and
    # _fdictProjectSyncSummary reporting the LEVEL 2 counts rather
    # than the aggregate. The row beside the scope-aware gate was
    # still reporting an envelope divergence as a reason the
    # researcher's data was unpublished; most of the addition is the
    # docstring saying so, because the aggregate version is the one
    # that looks right.
    # +7 (2026-08-26): bScopeStale on the sync summary, and the
    # envelope path list the Level 2 rows subtract. Both exist so the
    # SCREEN can say what the gate says — the row was reporting a
    # complete match off counts that were complete for a question no
    # longer being asked.
    # +6 (2026-08-26): bEnvelopeInZenodoArchive joins the poll
    # envelope beside its GitHub twin — the permanent-archive half
    # of the published-envelope pair. Cohesive with poll assembly.
    # +22 (2026-08-27): the custom-test detector matches template
    # hashes by category prefix, so step-suffixed generated names
    # keep their edit detection.
    # +8 (2026-08-27): bNoStandaloneBinaries joins the envelope
    # detail, so the Software row can tell "not answered yet" from
    # "answered: none" instead of showing an unanswered "?" forever.
    # +11 (2026-08-30): the poll REPORTS which remote checks are in
    # flight (dictRemoteChecks), so a configured badge can pulse until
    # its own answer arrives instead of going orange on age alone. The
    # checks themselves run in remoteRefreshRoutes; most of the
    # addition is the comment saying why they cannot run here.
    # +12 (2026-08-30): the envelope payload carries the determinism
    # VERDICT and its reasons, so the row renders one authority's
    # answer. It used to re-derive "declared" from the raw block and
    # painted green over a declaration that pinned nothing, while the
    # gate refusing the L3 verify said otherwise.
    # +52 (2026-08-30): the envelope ships one entry per
    # determinism QUESTION — label, question text, answer and
    # pinned value — so each gets its own row and marker. The
    # words travel from the gate module rather than being
    # restated in JavaScript, which is the drift that produced
    # the defect this replaces.
    # +8 (2026-08-30): dictMathsLibrary on the envelope — which
    # maths library the dependency lock names. The MKL question
    # is the one a researcher cannot answer by reading their own
    # code, and asking it without this was asking them to guess.
    # +29 (2026-08-31): the poll reports whether an L3 verification
    # is running, so the Rebuild-attestation row can pulse instead of
    # sitting red and still for the hours a rerun takes. The flag is
    # keyword-only and undefaulted at each of the three hops it
    # travels, which is most of the added lines and the reason the
    # threading cannot be silently cut.
    # +37 (2026-09-01): the poll ships the last attestation's own
    # words, so the row can tell "never run" from "ran and failed".
    # A boolean could not, and the row told a researcher whose rerun
    # had just reported a failing step to go and run it.
    # +18 (2026-09-01): the poll threads the image-currency verdict
    # to the envelope detail, keyword-only like bVerificationRunning.
    # 3465 -> 3480 (2026-09-03): MEASURED. The clean builder resolves
    # templated figure declarations through the manifest layer's own
    # resolvers instead of skipping them, and records why: it dropped
    # every `{sPlotDirectory}/...` figure, so a clean deleted the data
    # and left the plots standing. Two lines are the import of the
    # shared resolvers; the rest is the account of the bug, kept beside
    # the builder because the same defect already shipped once in
    # manifestPaths.py and a reader who finds no reason here will
    # reintroduce the skip as a simplification.
    # 3480 -> 3490 (2026-09-03): MEASURED. The poll ships the
    # attestation's per-remote publication state, tri-state, so the
    # Rebuild-attestation row can encourage the GitHub copy without a
    # second authority re-deriving it from divergence lists. Ten
    # lines, nine of which are the note explaining that no criterion
    # reads it -- an encouragement wired through the same channel as
    # the gates is one edit away from becoming one.
    # RAISED to 3511 (2026-09-05): the poll now carries the
    # environment-archive row payload. Twenty-one lines, and
    # they are threading rather than logic — the payload is
    # BUILT in pipelineServer, beside the image-currency
    # assessment it sits next to on the wire, because both are
    # read by two route modules and a route module may not
    # import a sibling.
    # 2026-09-08: +5 for the attestation's repo path, so its row
    # can render an actionable badge instead of an icon. One key
    # on an existing payload; no new concern to split on.
    # +9 (2026-09-13): the manifest check answers WHICH manifest it
    # read (ownership, and whether it differs from HEAD), two keys on
    # the same payload; the question is answered by
    # reproductionRecord.
    # +25 (2026-09-14): the envelope payload gains the archive-
    # permanence state (the gate's verdict plus the two per-archive
    # verdicts the attestation row names), and the per-remote sync
    # summary gains the DOI and endpoint the verify actually compared
    # against. Keys on payloads this module already builds.
    # +25 (2026-09-14, second batch): the envelope payload carries the
    # in-flight promotion list and the cross-instance refusal sentence
    # the remedy button renders. Two keys on a payload this module
    # already builds.
    # +10 (2026-09-14, third): the reproduce-script row now answers the
    # conjunction of both criteria naming that file, plus the docstring
    # stating the rule a criterion must be registered here. No new
    # concern; the alternative was a row contradicting its own gate.
    # +13 (2026-09-14, fourth): the envelope payload carries the one
    # blocked requirement that must be fixed first. One key on a
    # payload this module already builds; the ORDERING itself lives in
    # reproducibility/levelOrdering.py, which is the new concern.
    # +18 (2026-09-15): the no-verdict record, threaded as a VALUE
    # through the three poll layers the way dictImageCurrency already
    # is, so the payload builder needs no container id. One key; the
    # rest is the threading those layers already do.
    # +26 (2026-09-15, second): the lock-satisfaction verdict, threaded
    # as a value like the two above it, feeding the Dependency-lock row
    # and the ordering arrow. The judging lives in
    # reproducibility/lockSatisfaction.py; this is the wiring.
    # +17 (2026-09-15): the L3-path work. The image currency is
    # computed once and threaded rather than inlined, the lock
    # verdict is read with the fingerprint that invalidates it, the
    # archived-attestation tri-state joins the envelope payload, and
    # the Dependency-lock row loses its lock conjunct with the
    # docstring that says why. Every line is the poll payload's one
    # responsibility: assemble what the dashboard renders, from
    # verdicts it never re-derives.
    # +25 the same day: the Dependency-lock row takes the lock
    # conjunct back after the researcher reversed the amber-note
    # ruling on sight. The lines are the conjunct, the two threaded
    # parameters, and the paragraph recording why the row resolves to
    # partial rather than to red -- the file is present and hashed;
    # what disagrees is the image.
    # NEW at 3685 (2026-09-16): the poll's manifest row asks the
    # SECOND manifest question -- are the hashes it pins the files'
    # current bytes -- beside the coverage question it already asked.
    # One conjunct on an existing row, not a new concern.
    # RAISED to 3703 (2026-09-16, same day): the envelope payload
    # carries the blocked-row map beside the arrow (one ordered-
    # endgame call instead of the arrow-only one) and names the
    # compared-not-required paths for the copies rows. Payload
    # fields on the existing envelope builder, not a new concern.
    # +81 (2026-09-24): a container hosts several projects. Stop reads
    # the RUNNING project's workflow for its sweep and names the file
    # its step number counts in; the poll describes the workflow it
    # holds, names that file, and reports another project's live run.
    # Each is a field or a lookup on a route this module already owns.
    # +131 (2026-09-24, same day): Stop ends the OPEN project's run by
    # its process marker and, with no run to name, sweeps command names
    # sparing other projects' runs; the poll reports how many other
    # projects run; the checksum cache, remote checks and lock verdict
    # are read per project. The sweep scripts stay beside the Stop
    # route they serve, with the name sweep they extend.
    # +22 (2026-09-24, same day): an agent reads ITS project's run
    # state through the hub's own record of that project's last run.
    # +68 (2026-09-25): the poll's AI rows render the gate's verdict in
    # words -- listAiModelDeclarationIssues, from the same per-model gap
    # check fbWorkflowDeclaresAiModels applies -- and the Prompt Record
    # summary counts redactions per session (a whole recapture used to
    # be counted twice) and carries the index's chain check and
    # left-out count, so the Project block never re-derives either;
    # the supervision summary carries fbSupervisionClean's own verdict.
    # +49 (2026-09-30): the supervision watchdog records a flag before
    # the judged-once watermark moves, restores the watermark when the
    # write fails, and skips a flag a retry already wrote.
    # 4054 -> 4057 (2026-09-30): the poll's attestation summary carries
    # the pinned-input counts.
    # 4057 -> 4066 (2026-09-30): the poll maps markers by the step dict
    # the fetch returns, and names its namespace from the loaded file.
    # 4066 -> 4094 (2026-10-07): the poll judges each test marker
    # against the snapshot the container hashed instead of opening the
    # files on the host, so the side-effect block moves after the
    # snapshot and the unchecked-freshness verdict travels to the level
    # gates. The host-side mtime-cache helpers it replaces are deleted.
    # 4094 -> 4125 (2026-10-07): the poll's sha cache remembers a digest
    # only once its file has settled for a second (git's racy-clean
    # rule), with the rule and what it cannot see written beside it.
    # 4125 -> 4134 (2026-10-07): the test half of the poll reads every
    # marker through testMarkerContract, so each step answers with the
    # category states the contract derived and the per-run verdicts
    # travel to it on a private key popped before the answer leaves.
    # 4134 -> 4175 (2026-10-08): the poll hashes the files an AI
    # Declaration sign-off covers, latches a stale one, and ships the
    # verdict; poll wiring, so it stays beside the poll.
    # 4175 -> 4188 (2026-10-13): the poll says WHICH record the live
    # verification writes, threaded keyword-only beside the running
    # flag, so a reader's run no longer pulses the author's
    # attestation row; poll wiring again.
    # +3 (2026-10-13): the poll's hash drift passes through the
    # missing-file filter, and acknowledge-step merges its baseline.
    # 4191 -> 4215 (2026-10-14): the clean route answers with the
    # verification blocks it wrote, so the client applies them instead
    # of mirroring the reset by a rule of its own (tracker row 59). The
    # describer sits beside the builder whose writes it reports.
    # 4215 -> 4247 (2026-10-15): the poll hands the marker contract
    # per-path output mtimes and matched digests instead of one
    # maximum, logs every axis it changes with its reason, and samples
    # each declared plot under its resolved key.
    # 4247 -> 4296 the same day (review): every poll ships each step's
    # stored sign-off, the page's staleness flag reads the run's hash
    # verdict, and the content-vouched sets reach the invalidation and
    # the pencil. -> 4301: and the per-edge upstream evidence.
    # 4301 -> 4313 (2026-10-17): the attestation summary carries the
    # assessed rerun's verdict, its tally, its comparison policy and
    # whether the record is historical, so the row can say which.
    # -> 4316: and the tally line, which always rides with the verdict.
    # 4316 -> 4325 (2026-10-17): the attestation summary names a
    # changed execution profile in the server's words (F8), and the
    # currency check and the label are handed the workflow.
    # 4325 -> 4326 (2026-10-17): the determinism question ships its
    # choices, its reason and its consequence in the gate's words.
    # 4326 -> 4339 (2026-10-17): the poll names steps whose outputs
    # another context produced, and the manifest verify says which
    # mismatches a recorded context difference explains (F5).
    # 4339 -> 4343 (2026-10-20): the poll merges a finished run's own
    # output mtimes into its baseline before comparing, and the state
    # route does not ship that map (runOutputBaseline holds the logic).
    # 4343 -> 4345 (2026-10-24): the pipeline-socket route asks whether
    # an agent's vaibify-do predates this hub; a transport question,
    # so it is answered where the real socket is (agentClientFreshness
    # holds the logic).
    # 4345 -> 4353 (2026-10-24): the file-status poll carries the
    # researcher notices the tab has not acknowledged and what last
    # advanced the workflow epoch (researcherNotices holds the logic).
    # 4353 -> 4355 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    # 4355 -> 4357 (2026-10-28): the integrity-read lane on the test-marker
    # read.
    # 4357 -> 4384 (2026-10-30): the poll carries the Level 2 reader-access
    # and published-copy states and the withheld-comparison flag
    # (levelGates holds the authorities).
    # 4384 -> 4386 (2026-10-31): the poll carries the Zenodo row's PROOF receipt verdict (proof-receipt plan, A11).
    # 4386 -> 4388 (2026-11-30): the reproduce row carries the server's note when a reproduction file is an accepted earlier version (levelGates holds the reading).
    # 4388 -> 4439 (2026-12-14): the poll finishes a rename that left a marker's digests behind, after the snapshot and before the verdicts (renameRepair holds the inference), drops modified-file entries the newest test run vouches for, ships each step's stored list (dictModifiedFilesByStep) beside the sign-off, and hashes the files each sign-off covers.
    # 4439 -> 4443 (2026-12-18): the poll hands its Level 1 blockers to the dependency rescan and reports whether a scan is in flight (stepDependencyScan holds the launch, the flights and the spacing).
    # 4443 -> 4451 (2026-12-18): the poll hashes the scripts recorded sign-offs need and ships the gate's sentence for a stale sign-off beside it.
    # 4451 -> 4452 (2026-12-20): the poll hashes every script the dependency scans on record read, the list the gate asks for (dependencyFindings holds it).
    # 4452 -> 4453 (2026-12-20): the script status goes on the wire with the gate's script-stale sentence (levelGates words it).
    # 4453 -> 4456 (2026-12-21): the poll says of each step's newest test run whether this hub started it (hubStartedTestRuns holds the memory).
    # 4456 -> 4463 (2026-12-27): the poll ships each step's test answers and Unit Tests verdict, and its Dependencies verdict, so the page judges neither (testCategoryAnswers and dependencyEdges hold the logic).
    "routes/pipelineRoutes.py": 4463,
    # NEW at 820 (2026-10-28): systemRoutes.py crossed the cap with the
    # bind-mount mode drift finding beside the X11 and limit findings it
    # already renders; one more comparison of the running container
    # with vaibify.yml, in the module that owns that comparison.
    # 820 -> 826 (2026-10-29): the readiness lines carry the container's
    # own X11 authorization sentences (a copied cookie, a failed setup).
    # 826 -> 857 (2026-10-29): the readiness payload carries the Network row (mode, proxy state, refused destinations).
    # 857 -> 858 (2026-10-29): the Network row reads the mode defensively.
    # 858 -> 859 (2026-11-02): the Network row covers both sealed modes, web and allowlist (web network mode plan, A5).
    # 859 -> 874 (2026-11-03): GET /api/system/about, the version both hubs' help shows (follow-up-after-210 plan, A2, A8).
    # 874 -> 913 (2026-11-04): the Network row reports a file that names no mode as unstated, never open, and carries the container's assessed network state and whether the file agrees (ruling D1 revised; merged with main, re-measured).
    # 913 -> 915 (2026-11-30): the readiness payload reads an old image's resolver failure as the seal for a sealed container (startupObservations holds the reading).
    # 915 -> 919 (2026-12-08): the readiness payload carries listParsedWarnings from startupObservations.
    "routes/systemRoutes.py": 919,
    # NEW at 870 (2026-09-14): the environment archive gains its
    # PROMOTION lane beside its deposit lane. Not a second concern:
    # both produce and publish this project's image archive and record
    # it in the envelope, and they share the envelope writer, the
    # manifest re-pin, the progress record, the deposit metadata and
    # the scratch discipline. Splitting would mean exporting five
    # helpers to a sibling a route module may not import anyway --
    # the artificial seam AGENTS.md warns about. The promotion's
    # POLICY (byte-source choice, the sandbox refusal, the
    # crash-recovery record) is already out, in
    # reproducibility/archivePromotion.py; what is here is the HTTP
    # shell, the preflight order and the durable launch.
    # +9 (2026-09-24): each deposit record names the project it
    # deposits for, so another project's row neither pulses nor erases it.
    # +4 (2026-09-27): the deposit names the record the environment was
    # archived under before, so a changed image is its next version.
    # +29 (2026-09-28): the deposit refuses, before saving, an
    # environment the coding agents are part of or reach, and names the
    # agents it leaves out; the check and the sentence live in
    # reproducibility/agentLayerSeparation.py, the call sites here.
    # +40 (2026-09-28): the deposit goes where the researcher CHOSE --
    # the request's choice is resolved (reproducibility/
    # archiveDepositPlan.py holds the policy), the chosen Zenodo's token
    # is read, and a missing one is a 409 naming its instance; a
    # referenced DOI is looked up on the Zenodo it names.
    # +12 (2026-09-29): the deposit and the promotion put the upload's
    # bytes and attempt on the row, through one callback factory.
    # +16 (2026-09-29): every byte-less step of a deposit (the agent
    # check, the draft preparation) names itself on the row.
    # +13 (2026-09-29): each upload attempt that ends without Zenodo's
    # answer is kept on the row, through one callback factory.
    # +61 (2026-09-29): a running deposit can be stopped -- the stop
    # route, and the checkpoint every progress report now passes
    # through. Still one lane (this project's image archive); the stop
    # state and its lock live in gui/archiveProgress.py.
    # 1019 -> 1041 (2026-10-27): a settled deposit or promotion is
    # logged by its version DOI, as its failure already was.
    # 1041 -> 1048 (2026-10-29): the deposit requires the confirmed Zenodo instance.
    # 1048 -> 1056 (2026-11-02): the promotion requires the environment-archive authorization on zenodo.org before it reads the token (binding-and-rotation plan, A12, A5).
    "routes/environmentArchiveRoutes.py": 1056,
    # NEW at 802 (2026-08-06): testRoutes.py crossed the cap on the
    # generate-test migration, under the 2026-08-05 ruling above — an
    # existing route module, carrier plumbing, raised once rather than
    # split. It is +2 over the cap and the two lines are the reason the
    # migration is not the cheap one: a PRE-FLIGHT that rejects an
    # out-of-range step index before any carrier opens, so a typo in
    # the URL answers 404 instead of quarantining an untouched
    # container, and the docstring recording WHY that is the only
    # failure the pre-flight can take (every other one the generator
    # raises happens at or after a write). Reaching 800 exactly was
    # possible only by deleting the blank line after each docstring's
    # summary, which is deforming the source to satisfy a number.
    # +6 (2026-08-08): the save-and-run-test write path threads the
    # resource's own root instead of the module constant, so a host
    # project's repo-relative test file resolves under its own
    # directory (host-mode wave 4).
    # +9 (2026-08-15, slice 4e): the two test-outcome writers stamp
    # the definition producer (R8) — the stamp lives at the
    # producer's own seam, never at save time.
    # +61 (2026-08-19, agent-council phase 0): the sApiKey raw-key lane
    # is retired. The generate-test route resolves the stored provider
    # key through secretManager BEFORE any carrier opens (a missing key
    # must refuse an untouched container, so the pre-flight belongs
    # beside the other pre-carrier refusals in this module), and the
    # browser-only /api/provider-key/{sProvider} capability route
    # reports bConfigured for the same consumer — the test-generation
    # modal. Both sit at this module's existing seam: routes serving
    # test generation.
    # +115 (2026-08-24): the agent-safe deterministic generator --
    # its route, its forced-flag request type, and its category
    # validator. Cohesive with the module (test routes), but this is
    # the largest single growth here and testRoutes.py is now the
    # module to watch: generation (writes files, declares categories)
    # and execution (runs them, records verification) are a real fault
    # line, and the next addition on either side should split along it
    # rather than raise this number again. Not split now because the
    # falsification registry keys entries to this path and a move is
    # its own reviewed change, not a side effect of adding a route.
    # 2026-08-27 (on merge): the merged file's REAL line count, per
    # the standing merge rule — never the sum of the two sides.
    # +2 (2026-09-15): Level 3 is denied to a host project BY
    # CONSTRUCTION, so fiProofLevel takes the fact and every caller
    # has to answer it. Two lines, one of them the import.
    # 995 -> 998 (2026-09-30): namespace from the loaded-from helper.
    # 998 -> 1011 (2026-10-01): the saved test file is written through the
    # confined write, so the route hands it its root and the denylist.
    # 1011 -> 1043 (2026-10-07): a category's command exports its own
    # category, looked up from a closed table so only one of three
    # words ever reaches the shell, and the run-all lane signals each
    # group it runs.
    # 1043 -> 1071 (2026-10-12): every direct test route refreshes the
    # git-ignored marker plugin uncached, inside the worker that runs
    # the tests, and leads its output with a refresh that failed --
    # without it a removed plugin left the last pass as the newest
    # marker over a failing run. Same responsibility, one more step.
    # -> 1078 the same day: a refresh that cannot land REFUSES the run
    # (a 409 carried out of the worker, so nothing quarantines), since
    # a run nobody can record would show its failure once and the
    # previous pass on every poll after it.
    # 1078 -> 1099 (2026-10-17): "Run tests" runs under the Stage A
    # decision a pipeline run gets (design I10), and refuses a profile
    # this vaibify lacks before the drain is taken.
    # 1099 -> 1325 (2026-10-24): test generation refuses, before any
    # carrier, when a step's outputs are missing (and tells the
    # researcher when an agent asked); removes the unedited files of a
    # tier that became N/A under a helper commit; records each tier's
    # N/A or error axis; returns the step as saved; and a run reads a
    # tier's standards file first, reporting a malformed one by name.
    # One concern -- what the test routes may do -- so not split.
    # 1325 -> 1328 (2026-10-27): a saved test is registered against
    # the project repo, so a category's file is not run twice.
    # 1328 -> 1355 (2026-12-18): the three run handlers answer with the
    # marker's verdict on their own runs rather than the exit status,
    # and a generation plans and removes the pair it supersedes. Only
    # the wiring is here: the rules live in testCategoryVerdict and
    # supersededTests.
    # 1355 -> 1370 (2026-12-21): every test-run answer carries the
    # fingerprints of the workflow as the route saved it, from one
    # helper the generate answer now shares, so the page's next edit
    # is compared with what the hub holds and is not refused as stale.
    # 1370 -> 1432 (2026-12-23): a route deletes, at the researcher's
    # word, test files no command names, each with its unclaimed
    # standards file; the confined delete it runs is now one helper the
    # regeneration's retirement shares; and a generation answers with
    # the names of the files it kept, so the page can offer to delete
    # them. The rules live in unusedTestFiles; only the wiring is here.
    # 1432 -> 1422 (2026-12-27): lowered: the saved-fingerprints helper moved to routeContext; a generation keeps a researcher's reason unless it writes tests.
    # 1422 -> 1426 (2026-12-27): a run answer and the generation answer carry the hub's verdict on the step's tests beside the axes (testCategoryAnswers folds it), so the page folds nothing.
    # 1426 -> 1424 (2026-12-27): lowered: deleting generated tests keeps the researcher's stated reasons through testCategoryAnswers.
    "routes/testRoutes.py": 1424,
    # +21 (2026-07-09): removing the arXiv connection also clears its
    # cached verify result (_fsClearArxivSyncCache) so the dashboard
    # cannot render a ghost divergence count — cohesive with the
    # configure route it extends.
    # +53 (2026-07-09): Overleaf push provenance
    # (_fnRecordPushProvenance) — the push manifest + sLastPushCommit
    # write that the figure-freeze/arXiv/verify machinery reads;
    # previously never recorded in production. Cohesive with the
    # push finalize it extends.
    # +65 (2026-07-10): stage-validate-commit for the connect flow
    # (_fsFetchPreviousHostCredential + _fnRollBackFailedCredential) —
    # a failed token validation restores the previously working
    # credential instead of deleting it, and the response says which
    # happened. Cohesive with the setup flow it hardens.
    # +88 (2026-07-10): the same rollback extended to container-side
    # Zenodo tokens via an in-container snapshot slot (the value
    # never crosses the docker-exec boundary).
    # +9 (2026-07-10): the Overleaf push now calls the shared
    # fsRefreshVerifyCacheAfterPush hop ("shared by every push
    # route" — this was the missed call site), so the requirement
    # row updates without a manual re-verify.
    # +108 (2026-07-12): the pull-manuscript agent action — mirrors
    # the manuscript sources into the project repo's .vaibify/
    # manuscript/ so the read-manuscript skill reads the real paper
    # instead of hallucinating it. Cohesive with the Overleaf route
    # family it sits in.
    # +21 (2026-07-25): the hub-startup sweep of stale host credential
    # files, plus the switch of the push route onto githubMirror's
    # hardened token resolver. Both belong to the credential-bearing
    # sync family this module already owns.
    # +27 (2026-07-26): verify-remote now bumps the sync epoch (the
    # one reconcile action that left the screen un-repainted), and
    # the read-only reverify-schedule endpoint makes "the background
    # loop never ran" visible instead of implied.
    # +28 (2026-07-26): _fsetMountedHostPaths and the sweep hook's
    # docker-mount enumeration. The sweep deleted a secret an
    # existing container had bind-mounted, leaving it unstartable;
    # reachability, not age, decides now. Cohesive with the other
    # credential-lifecycle wiring this module already registers.
    # +11 (2026-07-29): the sweep fails closed on daemon-enumeration
    # failure (None vs empty protected set). Same credential-sweep
    # responsibility; no seam to split.
    # +36 (2026-07-31): ORPHANED_SESSION slice 3b — the Overleaf push
    # runs as a carrier mode-(b) lock-held mutation (design §8): the
    # lane-tuple binding and the shielded-supervisor call wrap the
    # existing blocking dispatcher. Extends the push flow this module
    # already owns; the carrier machinery itself lives in
    # commitCarrier.py.
    # +4 (2026-08-05): has-credential rejects the in-container agent
    # lane. The route reads the researcher's HOST keyring and is a GET,
    # so the catalog's agent-lane gate never sees it. Four lines: the
    # shared guard's import, the Request parameter, the call. NOTE this
    # is the fourth route module to reach its cap; whether to split
    # syncRoutes along the credential/DAG seam is the researcher's
    # decision, not a line this bump settles.
    # +208 (2026-08-05): carrier plumbing for five of this module's
    # routes, under the 2026-08-05 ruling at the head of this record.
    # Each is one ``requestHttp`` parameter, one declaration, and one
    # under-the-drain wrapper naming why its worker carries refusals
    # back instead of raising them; ``add-file``'s chain also gained a
    # synchronous twin, because a mode-(b) worker runs in a thread and
    # cannot await the three ``to_thread`` hops it used to make. The
    # remaining ten routes in this module have NOT been migrated, so
    # this entry will need raising again before it may start falling.
    # +257 (2026-08-06): carrier plumbing for eight more of this
    # module's routes — the two Overleaf mirror routes (declaration
    # and rationale only, both act on the HOST mirror), the diff, the
    # manuscript pull, the credential setup, and the three Zenodo
    # routes. The bulk is not the declarations: it is the synchronous
    # twins a mode-(b) worker needs, because that worker runs in a
    # thread and cannot await the ``to_thread`` hops these chains used
    # to make. Two routes remain awaiting here — the GitHub and
    # Overleaf pushes — after which this entry may start falling.
    # +90 (2026-08-06): the GitHub and Overleaf pushes, the last two
    # awaiting routes in this module. The GitHub push's whole sequence
    # — dedupe probe, token-owner binding, push, commit-state reads —
    # collapsed into one synchronous worker under one drain, and its
    # bookkeeping save became a mode-(a) commit; the Overleaf push's
    # digest and provenance halves joined one drain and its save the
    # same mode-(a) commit. The now-dead ``_fdictHandlePushExecFailure``
    # coroutine was removed, which is why the rise is smaller than the
    # additions. **No route in this module is awaiting any longer, so
    # this entry may only fall from here.**
    # +5 (2026-08-12): the two path validators measure against the
    # resource's own root, and their shared refusals are named
    # rather than written out twice.
    # +9 (2026-08-12): the isolation gate returns for a host project
    # instead of asking Docker about a container that does not exist.
    # +14 (2026-08-17, host GitHub check): the connectivity check
    # threads the workflow's project repo path at all three call
    # sites plus the small helper that reads it, replacing the
    # hardcoded /workspace scan that refused every host push.
    # +82 (2026-08-17, push diagnostics): the existence pre-flight
    # that names missing selected files before any git subprocess,
    # and the bounded, userinfo-redacted output snippet on the
    # failed-push log line — both answers to walkthrough failures
    # that were diagnosable only from a dismissed browser modal.
    # +111 (2026-08-26): the declared-record endpoints for the
    # Zenodo archive (declare / remove / list). Zenodo's GitHub
    # integration archives code releases as separate records, so
    # the archive criteria consult a declared SET; these routes
    # are how a researcher names its members. One route group,
    # same registration pattern as the metadata endpoints beside
    # it.
    # +20 (2026-08-26, same change): the primary-record annotation on
    # the record responses and the typed-read declaration on the
    # listing route, both demanded by the accounting ratchets.
    # +9 (2026-08-27): the Zenodo validation detail threads to the
    # response (comment + remediation docstring) instead of being
    # dropped into "check deposit scopes".
    # +10 (2026-08-27): the archive reuses the GitHub push's
    # existence pre-flight, naming missing selected files before any
    # upload starts.
    # +16 (2026-08-27): the archive runs the shared post-push verify
    # hop, so the Zenodo cells stop reading "?" about a deposit the
    # researcher just published.
    # +38 (2026-08-27): the archive refuses basename collisions in
    # the selection (a flat deposit silently overwrites the second of
    # a pair; approved ruling).
    # +34 (2026-08-27): a publish advances dictRemotes.zenodo (the
    # record every verify consults), and the Zenodo file list serves
    # the full publication union.
    # +32 (2026-08-27): the archive route resolves repo-relative
    # selections before the pre-flight and the upload script — the
    # per-file badge action posts the badge-dictionary key, and the
    # raw string passed the resolving pre-flight then died in the
    # container as LOCAL-FILE-ERROR.
    # +176 (2026-09-14): the project deposit's PROMOTION to production
    # Zenodo, and the start-new-concept transition its cross-instance
    # refusal names. Not a second concern: both are the Zenodo publish
    # flow this module already owns, reusing its upload, its existence
    # pre-flight, its basename-collision refusal and its publish
    # record with a service and parent passed as overrides. Splitting
    # would mean exporting five helpers to a sibling a route module
    # may not import anyway. What could move out already has: the
    # publish record now lives in syncBookkeeping, beside the contract
    # that says it is bookkeeping.
    # RAISED to 3631 (2026-09-16): the promote route logs
    # every refused publish -- the refusal used to return
    # as a silent 200 while the toast claimed success.
    # +14 (2026-09-24): the push dedupe key carries the project and is
    # skipped when HEAD is unreadable; the DAG reads its own workflow's
    # dependency scan.
    # 3645 -> 3696 (2026-10-01): the push reads and records, in the
    # hub's registry, the remote it reached, which is what a later
    # verify is bound to.
    # +43 (2026-09-29): publish-where-the-record-is, the cross-instance
    # refusal's OTHER remedy, beside the start-new-concept route that
    # is its twin -- same flow, same bookkeeping, same module.
    # 3688 -> 3743 (2026-10-27): Zenodo and Overleaf publishes are
    # logged, requested and outcome, by public identifiers only.
    # 3743 -> 3755 (2026-10-27, review): a logged Zenodo site is
    # one the client's table knows, so it cannot forge log lines.
    # 3755 -> 3774 (2026-10-29): token-bearing Overleaf and Zenodo actions read their target from the confirmed host binding, and a deposit moves it.
    # 3774 -> 3860 (2026-10-31): every project deposit carries a checkpoint PROOF receipt built from the staged bytes and written into the repository only after publication (proof-receipt plan, A13).
    # 3860 -> 4157 (2026-10-31): the journaled completion version -- automatic after a checkpoint, the user-only retry route, and the archive's refusal while one is in flight (proof-receipt plan, A13).
    # 4157 -> 4187 (2026-10-31): the automatic completion returns a control-plane refusal as its reason, and its capture worker carries one back rather than quarantining the container (proof-receipt plan, A13).
    # 4187 -> 4189 (2026-11-02): project deposits name the project-record kind, and a promotion asks for the mint authorization (binding-and-rotation plan, A12, A5).
    # 4189 -> 4185 (2026-11-24): the token box checks a token before storing it, so the stage-validate-restore chain and its cleanup helpers left the module (token-remedies plan).
    "routes/syncRoutes.py": 4185,
    # main +59 (2026-07-10): content-fingerprint piggyback in the
    # polling stat batch (_ftStatAndFingerprintViaPathfile) — same
    # exec, one sha256 line — feeding the reload detector.
    # +97 (2026-07-16): the input-data staleness lane — resolution and
    # collection of saInputDataFiles, full-path input invalidation,
    # the inputFile pencil bucket, and dictInputHashes drift folded
    # into the marker-hash pass. Mirrors the output lane this module
    # owns; splitting it out would smear one behavior across modules.
    # +8 (2026-07-16): inputs join _flistStepOutputsRepoRelative so
    # the fresh-clone manifest short-circuit requires manifest-clean
    # inputs too (landed with manifestWriter input coverage).
    # +89 (2026-07-26): the cross-machine content-hash pass for
    # researcher attestations (fbReconcileUserVerificationByContentHash
    # and its two path helpers). A git checkout resets every mtime, so
    # the mtime comparison alone discarded every attestation on a
    # machine hop; content decides now. Cohesive with the verification
    # state machine this module already owns.
    # +1 (2026-08-08): the vanished-mid-poll net migrated from naming
    # Docker SDK exception types to the connection-level predicate
    # fbErrorMeansContainerUnreachable, keeping its re-raise branch for
    # non-substrate errors explicit.
    # +3 (2026-08-08): the poll's repo-file builder asks
    # fbDockerReachable instead of `is None`, so a leg-less
    # connection router reads as daemon-down (host-mode wave 2).
    # +12 (2026-08-14): the container sweep exempts registered HOST
    # projects. The running list is Docker's answer and a host project
    # is never in it, so the sweep evicted every host session's caches
    # ~60 s after it opened. The exemption lives inside the sweep
    # coordinator so every caller is covered.
    # +10 (2026-08-14): the sweep logs every eviction by name — a
    # silent eviction of an open project surfaces later as an
    # unexplained no-project-open refusal, and cost an afternoon of
    # remote diagnosis.
    # +29 (2026-08-27): per-category test paths read the RECORDED
    # dictTests sFilePath first (ground truth for legacy and
    # agent-chosen names), falling back to the generator's
    # step-suffixed derivation.
    # +15 (2026-09-13): the Level 1 envelope refresh asks whose
    # manifest HEAD tracks before writing, and skips a manifest that
    # is not the researcher's own. One guard on an existing hook; the
    # question lives in reproductionRecord.
    # +12 (2026-09-14): the auto-archive path refuses a publish whose
    # recorded deposit lives on the other Zenodo instance, the same
    # local refusal the manual archive raises. One guard and its
    # reason; the predicate itself lives in syncBookkeeping.
    # +4 (2026-09-15): the same host-mode fact threaded into this
    # module's fiProofLevel call, for the same reason.
    # +9 (2026-09-23): the per-project run check reads the OPEN
    # project's state file, and its docstring says why the container-
    # wide question is asked elsewhere.
    # +29 (2026-09-24): the file-change baseline records which
    # project's files it measured, because a baseline measured for one
    # project made every file of another read as changed.
    # +1 (2026-09-24): the per-project last-run record joins the
    # container-keyed caches the sweep evicts.
    # +5 (2026-10-13): an acknowledged step MERGES its outputs into
    # the poll baseline (replacing it made every input read as
    # changed), and marker drift that is only a missing file
    # invalidates a step only when the step claims results (a cleaned
    # step was told its outputs "changed after you verified").
    # 2326 -> 2429 (2026-10-15): one resolver for a declared output
    # (fsStepFileRepoRelative), the all-or-nothing plot capture, the
    # per-path mtimes and matched digests the content rule reads, and
    # the reconciliation table. All of it is the verification state
    # machine this module owns; the docstring grew with it.
    # 2429 -> 2517 the same day (review): the modified-file report and
    # the Level 1 pencil judge a file by the digest the newest test run
    # or the sign-off recorded, the same rule as the tests. -> 2646: the
    # upstream flag judges the files a step names by token, by the
    # digests the step recorded consuming; its state-machine docstring
    # says so (2648). -> 2654: a sign-off with recorded plot bytes is
    # left to the content check, not re-judged by timestamp each poll.
    # 2654 -> 2658 (2026-10-24): the researcher-notice maps and the
    # workflow-epoch origins join the container-keyed sweep list.
    # 2658 -> 2692 (2026-10-29): the unattended auto-archive takes its
    # Overleaf and Zenodo targets from the host-side binding record.
    # 2692 -> 2694 (2026-11-02): it names the project-record kind and logs a coded refusal's sentence (binding-and-rotation plan, A3, A5).
    # 2694 -> 2773 (2026-12-14): a modified-file entry leaves when the step's newest test run vouches for its bytes, and the timestamp check no longer clears entries without that evidence; a plot-less step's sign-off holds its data files, and only evidence of change (different bytes, a reported deletion, a change in what is covered) voids a sign-off.
    # 2773 -> 2774 (2026-12-18): the dependency-scan flights join the container-keyed sweep list.
    # 2774 -> 2790 (2026-12-18): a script the sign-off recorded is judged by its bytes: the status entry joins the content verdict, the timestamp rule skips those scripts, and the manifest shortcut never clears them (scriptChangeEvidence holds the rule).
    # 2790 -> 2799 (2026-12-20): one function judges a single dependency edge and the upstream flag folds it; the edge evidence carries each file's own mtime for the stale sentence (dependencyEdges holds the sentence and the poll payload). The test-source time helper, read only by the page rule this retires, is gone.
    # 2799 -> 2806 (2026-12-20): the timestamp rule skips a script only when the content rule judged that script, so one it cannot hash keeps the rule it always had.
    # 2806 -> 2812 (2026-12-27): the module docstring says what "unnecessary" now means: nothing to run and an answer for it (a stated reason, or a step that need not answer). No logic changed.
    "fileStatusManager.py": 2812,
    # main +35 (2026-07-10): single serialization authority
    # (_ftSplitAndSerializeWorkflow + fsComputeWorkflowFingerprint)
    # and the loader's _sSourceFingerprint stamp for byte-exact,
    # race-free self-write baselines.
    # +2 (2026-07-14): fnEnsureStepIds on the load and save paths —
    # stable sStepId identity (the primitive behind symbolic
    # cross-step references); the helper itself lives in
    # workflowMigrations.py.
    # +84 (2026-07-14): symbolic cross-step references
    # ({step:<id>.stem}) alongside the deprecated positional form —
    # fdictStepIdToIndex, symbolic resolution in the resolver /
    # registry / dependency scan / validation (with a deprecation
    # warning), all cohesive with the token machinery already here.
    # +64 (2026-07-14): the workflow dry-run (fdictResolveWorkflowCommands
    # + flistResidualStepTokens) — the graph's `make -n`, substituting
    # every command without running; cohesive with the resolver.
    # +30 (2026-07-14): ffResolveStepWallClockBudget (+ coercion helper)
    # — the step > workflow-default > none budget resolution the run
    # loop stamps onto each step start. Cohesive with the step-config
    # resolvers already here.
    # +20 (2026-07-15): Project-directory rename contract —
    # VAIBIFY_PROJECTS_DIR/S_VAIBIFY_PROJECTS_SUFFIX canonical with the
    # legacy .vaibify/workflows suffix as a dual-read fallback, so
    # discovery and repo-path derivation accept a Project file in either
    # directory. Cohesive with the on-disk contract already here.
    # +84 (2026-07-16): the input-data declaration contract —
    # saInputDataFiles/listRemoteData boundary validation
    # (_flistValidateInputDataFilePaths, _fsCheckInputPathBoundary)
    # alongside the sibling boundary checks it mirrors, plus the
    # flistStepRemoteDataPaths accessor every remote-data reader
    # shares. Cohesive with the schema this module owns.
    # +8 (2026-07-16): control-character rejection in the input-path
    # boundary check (closes a heredoc-split vector for the new fields).
    # +30 (2026-07-18): flistDirectoryContractWarnings — the slug
    # contract's backend warnings channel beside the other workflow
    # validators, so a manual project.json edit is never GUI-only.
    # +45 (2026-07-28): fdictResolveTestCommandGroups plus the group
    # table it iterates — the single answer to "what would running this
    # step's tests execute", which both execution lanes now resolve
    # through. The two lanes had each written their own answer and
    # disagreed: the HTTP route's gate admitted a legacy step its
    # runner then skipped, so nothing ran and a pass was recorded. This
    # is the step-test schema, which is what the sibling
    # flistBuildTestCommands / flistResolveTestCommands already are.
    # +10 (2026-07-28): the same resolver, corrected — extra
    # saTestCommands entries now run *alongside* the structured
    # categories instead of only when none exist, deduplicated against
    # them because generating tests rewrites that list as a flat mirror.
    # The dashboard's "add test command" and save-and-run-test both
    # write there, so the fallback reading dropped hand-added tests from
    # green runs. Still one function answering one question.
    # +6 (2026-08-08): the discovery search root is quoted into the
    # find command, with the paragraph explaining why a constant that
    # never needed quoting does now — a host project's root is the
    # directory the researcher registered, and it reaches ``bash -c``.
    # +18 (2026-08-10): fsLogsDirectoryFor, extracted on the third
    # instance. The runner, the test runner and the logs routes each
    # built <root>/.vaibify/logs from the container constant, and each
    # was wrong for a host project the same way -- the path guard
    # refuses the write, so the final log flush failed and the pipeline
    # reported exit 1 for a step whose command had succeeded.
    # +60 (2026-08-13): the state workflow-namespace. The loader
    # threads the project file's repo-relative path as the state key,
    # the pre-namespace document is migrated once (attributed only to
    # a provable sole occupant, otherwise quarantined), and the repo
    # scan that answers "sole occupant?" lives here because it is a
    # general exec that must run ONLY for a legacy document. Same
    # cohesive responsibility: loading and saving a workflow, which is
    # what this module is.
    # +11 (2026-08-13, round 21): the comment recording why the
    # migrated document is NOT persisted at load. Doing so made LOAD a
    # writer of a document with no lock and no CAS, and the browser
    # lane caught it at once -- a finished step reverted to "running"
    # because a load-time write installed a document derived from
    # pre-run state. The reason is longer than the code it replaces
    # because the next reader will otherwise re-add the write.
    # +18 (2026-08-13, slice 1): the duplicate-step-id fail-closed
    # checks on the load and save paths. sStepId became the merge
    # authority for run-produced state; fnEnsureStepIds preserves an
    # existing duplicate, so validation refuses one before ids are
    # trusted -- at load (before the state merge reads them) and at
    # save (before either file is written).
    # +52 (2026-08-15, slice 4): remote-data record identity enforced
    # at validation and save (unique sPath per step), plus the
    # SEMANTIC workflow fingerprint — the attestation identity that
    # names the definition and is blind to the run's own digest
    # updates. Both are workflow-definition authority, which is this
    # module's one responsibility.
    # +34 (2026-08-15, slice 4e/4f): fnStampFieldProducer (the R8
    # producer stamp, called at each producer's own seam), the load
    # path passing the current semantic fingerprint into the
    # revalidating merge, and the computed unresolved-marker list the
    # level gate reads.
    # +56 (2026-08-20): legacy root-level project.json support in
    # discovery — the name-match fallback in the find, the
    # declares-steps content gate, the repo-name display fallback, and
    # the deriver's root-file branch. All of it is the discovery/load
    # responsibility this module already owns; a repo whose Project
    # file predates .vaibify/ rendered as "no workflows" with no error
    # anywhere.
    # +11 (2026-08-20): the legacy-shape predicate promoted to the
    # public fbWorkflowPathIsLegacyRootFile, single-sourcing the shape
    # for discovery, the repo-path deriver, and the connect guard in
    # pipelineServer — the third consumer is what forced the extraction.
    # +5 (2026-08-20): the display-name fallback now maps a scaffold
    # "project.json" to its repo's name in EVERY location, not only
    # the legacy root — after the canonical relocation, a card reading
    # "project.json" beside "Blank Project" named nothing.
    # +24 (2026-08-21): fsDeriveRepoRootFromDirectory, which is the
    # SECOND consumer folded back in — pipelineServer held a verbatim
    # copy of the truncation, and the two copies were how the
    # first-vs-last ``.vaibify`` bug could be fixed in one and left
    # standing in the other. Both derivers stay in this module on
    # purpose: a repo root derived in two places is the defect.
    # +72 (2026-08-26): the declared-Zenodo-record mutators
    # (fbDeclareZenodoRecord / fbRemoveZenodoRecord) and the DOI
    # record-id extractor shared with the legacy migration. They
    # live beside the dictRemotes derivation they extend; parsing
    # stays with scheduledReverify.flistZenodoDeclaredRecords so
    # the routes and the verify cannot disagree about "declared".
    # +85 (2026-08-27): the sidecar-bookkeeping seams of the
    # project.json split (_fnMergeSidecarBookkeeping on load,
    # _fnWriteSidecarBookkeeping on save). The extraction and the
    # sidecar file live in reproducibility/syncBookkeeping.py; only
    # the glue that knows the connection, the repo path, and the
    # workflow key stays here, because load/save orchestration is
    # this module's one responsibility and a fourth home for it
    # would smear the split across another hop.
    # +45 (2026-08-27): fdictBuildGlobalVariablesForRoot and
    # flistResidualWorkflowTokens. Both belong to this module's one
    # responsibility -- it is the authority on what a workflow's
    # template vocabulary IS -- and both exist so reproduce.sh
    # resolves paths through the same builders as the live run
    # instead of a second, drifting copy in reproducibility/.
    # +5 (2026-09-15): the host-mode fact reaches _fnDeriveProofLevel,
    # which both the load and the save paths call.
    # +6 (2026-09-23): the logs directory takes the project it belongs
    # to, because a container may host several.
    # +23 (2026-09-24): a loaded workflow records the file it came
    # from, and the save strips it -- the load/save authority owns
    # the one transient field that says which file a workflow is.
    # 2878 -> 2909 (2026-09-30): fsWorkflowLoadedFromPath, the one
    # reader of the loaded-from key; the loader's refusal of command
    # lists no run executes.
    # 2909 -> 2918 (2026-10-01): the loader calls the typed-field check
    # (workflowFieldTypes) before and after the state merge.
    # 2918 -> 2946 (2026-10-01): the loader attaches the hub-held record
    # of the GitHub remote a push reached (and the save strips it).
    # 2946 -> 2947 (2026-10-01): the dependency-graph cache key carries sStepId.
    # 2947 -> 2952 (2026-10-15): T_STEP_REFERENCE_FIELDS, the one list of
    # fields a step token may sit in, read by the graph and the upstream
    # freshness check alike.
    # 2952 -> 2953 (2026-10-24): a tier the generator could not derive
    # is never derived to the green "unnecessary".
    # 2953 -> 2954 (2026-10-24, re-measured on the consolidated branch):
    # the create-step builder also takes bNoInputData from the request.
    # 2954 -> 2967 (2026-10-27): one helper attaches the host push
    # record, so a push can refresh the open workflow's copy too.
    # 2967 -> 2994 (2026-10-28): the save's in-memory preparation is
    # its own function, so the project rename's dry run previews the
    # exact bytes a save writes; the save gains a write-keyword pass-through.
    # 2967 -> 2968 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    # 2994 + 2968 -> 2995 (2026-10-29): the two
    # lines of work above, merged.
    # 2995 -> 3000 (2026-12-20): the one function every client step update passes through keeps the stored run script record, so a client can neither plant nor clobber it.
    # 3000 -> 3009 (2026-12-27): the stored word "unnecessary" follows the step's test answers and is withdrawn where a category has tests or no answer, and the aggregate counts a command outside the categories (stepPredicates holds the rule).
    # 3009 -> 3014 (2026-12-27): the one function every client step update passes through keeps the stored reasons a test category states, so a client can neither plant nor erase one (testCategoryAnswers holds the rule).
    # 3014 -> 3013 (2026-12-27): lowered: the two command aggregators read a category through stepPredicates, which tolerates one that is not a dictionary.
    "workflowManager.py": 3013,
    # NEW at 802 (2026-08-13): stateManager.py crossed the default cap
    # adding the schema-v3 workflow namespace. state.json is
    # repo-scoped and a repo may hold several projects, but v2 kept one
    # flat dictStepState at the document root and every save rebuilt
    # the document from the ONE workflow being saved -- so saving
    # project A discarded project B's verification and run statistics,
    # with no run involved and no directory overlap needed. The added
    # surface is the namespace itself: key derivation, section
    # read/install, the migration with its attribution rule, and the
    # read-modify-write save. All of it is this module's single
    # responsibility -- it IS the state file's schema and access -- so
    # there is no seam here to split along.
    # +21 (2026-08-13, round 21): the writer now QUARANTINES legacy
    # roots instead of dropping them. Dropping looked safe because the
    # load path migrates first -- but migration transformed only the
    # in-memory dict, so the next ordinary save re-read the v2 document
    # and deleted the very data the ambiguous-attribution branch exists
    # to preserve. The writer has to be safe without a loader having
    # run.
    # +32 (2026-08-13, round 22): quarantine became a LIST of stamped
    # records with its own append helper. A single slot could not be
    # made correct -- keyed on a non-empty step map it dropped
    # workflow-level fields, and refusing to overwrite an existing
    # rescue discarded the new payload it had already popped. Merging
    # instead would silently pick a winner between two directory-keyed
    # bodies of state nobody can attribute.
    # +103 (2026-08-13, slice 1): the completion merge
    # (fdictMergeRunResultsIntoState) and the shared persist tail it
    # required. Completion is now state-only (spec D2): the run's
    # per-step delta is applied entry-by-entry into a freshly loaded
    # document, by stable step id, migrating pre-id directory keys.
    # This is the state file's own read-modify-write discipline -- the
    # module's single responsibility -- and putting it anywhere else
    # would give the document a second author with its own notion of
    # how sections merge.
    # +10 (2026-08-13, slice 2): both writers hold the cross-process
    # write lock (stateWriteLock) from the read through the rename, so
    # a concurrent cooperative writer cannot have its section dropped
    # by a stale read. The lock itself lives in its own module; these
    # lines are only the two holds.
    # +149 (2026-08-15, slice 4): the durable pre-execution pull
    # marker (§4.5 condition 1) — publish with read-back
    # acknowledgment, conditional clear, and the accessors the level
    # gate and dashboard read. Document-level protocol, so it lives
    # with the document's one owner.
    # +67 (2026-08-15, slice 4e): the attestation producer roundtrip
    # (dictDefinitionProducers in the stateful fields), the run's
    # producer stamp at the completion merge, and the per-load
    # revalidation that marks superseded/unattested results.
    # +24 (2026-08-20): _fnEnsureStateDirectoryExists — mkdir -p on
    # state.json's directory in the persist tail, so a legacy
    # root-layout repo (no .vaibify/ yet) bootstraps its first state
    # save instead of crashing the load. One helper beside the
    # checkpoint and install steps it precedes.
    # +13 (2026-09-15): two entries in the auto-managed .gitignore
    # body, with the comments recording why each is machine-local.
    # No new concern; both are the same produced-bookkeeping rule the
    # file already states for state.json.
    # +19 (2026-09-15, second): the auto-managed .gitignore now
    # REFRESHES a stale copy instead of only creating a missing one --
    # write-when-missing left every established project on the old
    # list, which is where the blocked verifications were.
    # +7 (2026-09-23): the project gitignore covers the run state and
    # logs, which moved into the project from the container root.
    # 1247 -> 1248 (2026-09-30): namespace from the loaded-from helper.
    # 1248 -> 1302 (2026-10-07): the marker writer's lock and per-writer
    # temporary join the auto-managed .gitignore body, and a marker over
    # the batched read's ceiling is read alone, so one large marker
    # makes its own step unknown instead of failing the poll for all.
    # 1302 -> 1316 (2026-10-28): a marker the read-only user cannot
    # open is reported unknown, never missing (the UnreadableSmallFile
    # sentinel).
    # 1316 -> 1318 (2026-10-31): in-flight completion receipts join the
    # auto-managed .gitignore body (proof-receipt plan, approval A1).
    "stateManager.py": 1318,
    # +44 (2026-07-04): the one-live-pipeline-action dispatch guard
    # (_fbRefuseWhilePipelineTaskLive + the runRefused event) — run
    # exclusivity enforced at dispatch for every lane, cohesive with
    # the message loop it guards.
    # +1 (2026-07-11): one registration line for falsificationRoutes
    # in _fnRegisterAllRoutes.
    # main +8 (2026-07-09): fnDispatchAction threads the active
    # workflow + cached path into every runner call and logs dispatch.
    # main +17 (2026-07-10): fingerprint-based self-write baselines at
    # connect and save, plus iWorkflowEpoch in the connect response.
    # +4 (2026-07-14): sBaseFingerprint on StepUpdateRequest — the
    # optional compare-and-swap guard for update-step (409 on a stale
    # concurrent edit).
    # +3 (2026-07-14): connect response exposes sWorkflowFingerprint so
    # the frontend has a compare-and-swap baseline to send back.
    # +11 (2026-07-14): the wall-clock-budget fields —
    # fWallClockBudgetSeconds on StepUpdateRequest,
    # fDefaultWallClockBudgetSeconds on WorkflowSettingsRequest, and the
    # settings-subset default — making the opt-in budget settable.
    # +3 (2026-07-15): connect path-validation accepts a Project file
    # under either .vaibify/projects (canonical) or .vaibify/workflows
    # (legacy) via T_VAIBIFY_PROJECT_SUFFIXES.
    # +17 (2026-07-16): input-data declaration fields on the step
    # request models (saInputDataFiles, bNoInputData, listRemoteData),
    # threading into fdictStepFromRequest, the
    # fdictCollectInputPathsByStep re-export shim line, and the
    # InputDataAddRequest model for the add-input-data-file action.
    # +167 (2026-07-16): the remote-data overwrite gate at the
    # dispatch choke point — step-set resolution per run action, one
    # existence exec, and the runRefused remoteDataOverwrite event.
    # Cohesive with the message loop and busy-refusal it sits beside;
    # every lane (browser, agent CLI) must meet the same gate here.
    # +9 (2026-07-16): the gate step-selection mirrors the runner
    # exactly (bRunEnabled + runFrom start bound), diverged from a
    # range() that over-included disabled steps.
    # +9 (2026-07-17): StepRenameRequest — the rename action's request
    # model beside the other step request schemas; the cascade logic
    # itself lives in the new stepRename.py module.
    # +3 (2026-07-18): sDescription on StepUpdateRequest — the Step
    # Viewer's optional Description block field.
    # +26 (2026-07-18): fsDeriveStepDirectory — the slug contract's
    # enforcement at step creation (directory basename derived from
    # the name), beside fdictStepFromRequest which it serves.
    # +1 (2026-07-18): replayRoutes registration line in
    # _fnRegisterAllRoutes (Replay-axis AI-model declarations).
    # +6 (2026-07-18): RequestProjectCreationRequest beside the other
    # request models, plus the dictProjectCreationRequests context
    # seed — the researcher-only create-project handoff state.
    # +87 (2026-07-19): Supervised-mode attribution at the two seams
    # this module owns — the dispatch recorder (thread-hopped ONLY
    # when supervised so unsupervised dispatch timing is untouched)
    # and the reconnect interval check (manifest-digest compare →
    # unsupervised-gap flag) inside the connect flow.
    # +61 (2026-07-25): three path-safety guards hoisted to sit beside
    # fsValidatePathWithinRoot — the control-character rejection behind
    # the heredoc-injection fix, the write denylist (moved out of
    # fileRoutes so testRoutes can share it without a route-to-route
    # import), and the parsed loopback-origin predicate replacing a
    # prefix compare. All three are the module's existing
    # request-validation responsibility.
    # +33 (2026-07-30): the capability-bootstrap exchange endpoint
    # (/api/bootstrap, A1) and the viewer first-connect session-binding
    # (P0). Both extend this module's existing session-establishment
    # responsibility; no new seam.
    # +6 (2026-07-31): ORPHANED_SESSION slice 1 — the pipeline task's
    # mutable iOwnerGeneration field (retagged in place, read at
    # completion, design §2.3) and the viewer served-record's
    # dictSessionOwner index sync. Both extend task registration and
    # ownership recording this module already owns.
    # +14 (2026-07-31): ORPHANED_SESSION slice 4 — the cardinality
    # refusal on the viewer first-connect creation path (design §9): a
    # session already holding a different container is refused before a
    # second owner record is minted. Extends the ownership recording
    # this module already owns.
    # +81 (2026-07-31): ORPHANED_SESSION slice 3b — pipeline dispatch
    # launches through carrier mode (c) (_ftLaunchDispatchTask) and the
    # WebSocket handler binds the durable dispatch context
    # (_fdictBuildDurableDispatchContext). Extends the dispatch/task
    # registration this module already owns; the carrier machinery
    # lives in commitCarrier.py.
    # +11 (2026-07-31): ORPHANED_SESSION slice 3d — the terminal run
    # loop's close path drains the containment record (terminate the
    # recorded process group and prove it empty) before the socket
    # close, per design §7: a socket closing is not a terminal dying.
    # The machinery lives in terminalContainment.py; this is one call
    # plus its rationale.
    # +50 (2026-08-01): ORPHANED_SESSION slice 5 — the /api/transfer
    # redemption endpoint beside its sibling /api/bootstrap, plus the
    # outcome→status map. The transaction itself lives in
    # sessionLifecycle.py; this is the HTTP skin over it, which is this
    # module's existing session-establishment responsibility.
    # +30 (2026-08-01): ORPHANED_SESSION slice 6 — the §5 per-frame
    # re-auth backstop on both receive loops (pipeline and terminal):
    # a frame in flight when its session is revoked is refused with
    # 4401, never dispatched. The check itself is built in
    # webSocketAuthorization; these are the two refusal sites on the
    # loops this module already owns.
    # +2 (2026-08-01): the session-lifecycle evaluator joins the
    # serverLifespan re-export block (its registration and its loop),
    # like the sweep and the idle watchdog beside it.
    # +52 (2026-08-05): the run-dispatch gate over the carrier's
    # live-work registry. Not a second responsibility: this module
    # already owns two dispatch refusals for the same socket —
    # _fbRefuseWhilePipelineTaskLive and the remote-overwrite gate —
    # and this is the third source of the SAME refusal, emitting the
    # same runRefused event through the same builder. It exists
    # because the first of those sees only pipeline actions dispatched
    # over this socket, so an HTTP route holding the container's
    # mutation lock left a Run Step blocking on the lock instead of
    # being refused. Splitting the three apart would put one refusal's
    # reasons a call hop away from its siblings while they still share
    # the event, the loop and the ordering between them.
    # +1 (2026-08-08): registration line for the preferencesRoutes
    # module in _fnRegisterAllRoutes, like every other route module.
    # +19 (2026-08-08): the routed-connection factory
    # (fconnectionBuildRouted), the require closure's resource-id
    # pass-through, and the name resolver's designed host branch
    # (host-mode wave 2) -- context plumbing, the module's own
    # responsibility.
    # +11 (2026-08-08): the connect authorization's host branch (wave
    # 2 chunk B) — the host user is resolved in-process and no agent
    # session is pushed, because no host container exists to receive
    # one; the viewer's token mint names its resource for the same
    # mode-aware mint the claim path uses.
    # +13 (2026-08-08): the connect path guard and the workflow-
    # directory fallback ask which root this resource's files live
    # under instead of naming the container volume (host-mode wave 4).
    # The answering is a new module; what lands here is the question
    # and the paragraph saying why measuring a host path against
    # ``/workspace`` refuses every legitimate one.
    # +16 (2026-08-09): the connect handshake answers which MODE the
    # resource is, so the uncontained badge is the server's claim on
    # every entry path rather than something the dashboard infers.
    # +25 (2026-08-10): the same handshake answers WHERE the resource's
    # files live. The frontend wrote ``/workspace`` as a constant in
    # twenty-five places, which is true of a container and false of a
    # host project; the root is now the server's answer for the same
    # reason the mode is, and sits beside it because they are learned
    # on the same entry paths and would drift if split.
    # +23 (2026-08-12): the figure/log/download path resolver restores
    # a URL-stripped leading slash against the project's OWN root
    # rather than the one container spelling it knew, which is why
    # every host run's log answered 404. The growth is the paragraph
    # explaining why the new parameter has no default — defaulting it
    # would give a host project the container's answer silently, which
    # is the defect itself.
    # +37 (2026-08-12): the "not connected" refusal became one that
    # states which of two things is missing. It sits here because both
    # require-helpers raise it and they live here; the growth is the
    # paragraph recording that the old sentence was false twice over —
    # the caller IS connected, and a host project has no container to
    # be connected to.
    # +153 (2026-08-13, slice 3): the dispatch freshness gate. Every
    # run action proves three-way agreement -- caller-acknowledged
    # exact-source fingerprint, session record, fresh disk bytes --
    # before dispatch; a mismatch reloads and republishes in the same
    # operation and refuses typed. The gate lives beside the message
    # loop it guards, with the loop now consulting the LIVE cache per
    # frame (the captured-object defect, spec D1). The self-write
    # atomicity note in fnSave is part of the same contract.
    # +11 (2026-08-14): the no-project-open refusal logs what the
    # cache DID hold at that instant, for the same diagnosis reason.
    # +17 (2026-08-14, round 2): the cache's POPULATION at connect and
    # the pipeline socket's not-connected refusal log too — a project
    # that was never cached is indistinguishable from one torn down
    # unless both ends of the cache's life are on the record.
    # +21 (2026-08-15, slice 4): the WS loop builds the record-unit
    # provenance committer (provenanceCommitter) per session and
    # threads it through dispatch to the runner — the committer needs
    # the live cache, the reload detector, and the save seam, all of
    # which live only here.
    # RAISED to 2846 (2026-08-15, vaibify-do ack clean break): the
    # ack-less grandfather branch became a typed refusal that names
    # the rebuild as the fix, plus the docstring recording the ruling.
    # Same freshness-gate purpose, not a new responsibility.
    # RAISED to 2855 (2026-08-15, host terminal, measured after the
    # chain rebase onto the ack change): the relay gained the
    # per-session introduction banner — the host lane's reminder that
    # the shell runs on the researcher's own machine — sent as the
    # session's first output bytes. Same relay purpose, not a new
    # responsibility.
    # +10 (2026-08-17): the connect payload publishes the session's
    # reconnect window on both its branches. Not a second
    # responsibility -- it is one more field of the handshake this
    # function exists to build -- and the alternative was the client
    # shipping its own copy of the number, which is precisely the
    # arrangement whose drift misreported an expired session as a
    # restarted server.
    # +20 (2026-08-18): the handshake gained the fields a client needs
    # to know WHERE it is -- execution topology, hostname, and whether
    # it arrived over a tunnel. The three functions that answer those
    # moved OUT, to gui/executionTopology.py: they answer "where am I",
    # which none of this module's other 2800 lines ask, and the domain
    # had been naming the concept with no home for it. What is left
    # here is the payload itself, which is this function's whole job.
    # +5 (2026-08-20): the connect-path guard's legacy-root admission —
    # accept a repo-root project.json through the shared workflowManager
    # predicate, in researcher language. Discovery began listing that
    # shape; the guard bouncing the very card the researcher was shown
    # was the live incident.
    # +1 (2026-08-19): the Agent Council route module joined the route
    # loader — one line, the unavoidable registration of a new route
    # group through the existing path.
    # 2026-08-21 (on merge): the figure is the merged file's REAL line
    # count, not the sum of the two sides' recorded numbers. Both sides
    # had already recorded a line or two of slack, and adding them
    # together would have compounded it into a ceiling nothing reaches
    # — a ratchet with slack is green for growth nobody justified.
    # +26 (2026-08-24): the plot-standard format split. pdftoppm and gs
    # read PDF/PostScript only, so a project whose figures were already
    # PNG had no path through the converter at all -- both commands
    # failed, `|| true` swallowed both, and the route blamed a
    # ghostscript that was installed and working. The format table and
    # its predicate live beside the command they select, because a
    # reader asking "what can be standardized" and "what command runs"
    # is asking one question, and the two answers drifting apart is the
    # bug being fixed.
    # +11 (2026-08-24): TestGenerateCategoryRequest. One optional
    # field; every flag that could select the LLM branch or force an
    # overwrite is ABSENT rather than defaulted, so no request can
    # carry one and no later edit can loosen a default into a bypass.
    # +61 (2026-08-25): _fnDrainAndCloseTerminalSession, extracted
    # from fnRunTerminalSession's finally so the containment drain
    # survives the cancellation uvicorn issues at shutdown. Mostly
    # docstring: the async semantics are subtle enough that the
    # natural reading of the code is wrong (one cancel does NOT skip
    # an await in a finally; a cancel landing mid-drain does), and a
    # reader who re-derives that from scratch will "simplify" the
    # shield away. It sits beside its single caller rather than in a
    # new module because it is that caller's teardown, not a
    # reusable one.
    # +5 (2026-08-26): ZenodoRecordRequest — the declare-record
    # body model, beside the other Zenodo request models.
    # +1 (2026-08-26): the councilChatRoutes registration line — the
    # chat lane split out of councilRoutes registers through the same
    # canonical _fnRegisterAllRoutes list as every other route module.
    # 2026-08-27 (on merge): the merged file's REAL line count again.
    # 2996 (2026-08-29, on merge): MEASURED on the merged file.
    # +1 (2026-08-30): remoteRefreshRoutes joins the registration
    # block — one line, one new route module.
    # +N (2026-08-30): a durable task RECORDS what it is, so a busy
    # refusal names the live work instead of saying "a durable task
    # is already live" -- which a researcher could not tell from
    # "something is stuck". Every launch site passes its own name.
    # +73 (2026-09-01): connect captures which image the container is
    # RUNNING, and the pure three-state comparison against the
    # envelope's pin lives beside it -- a rebuild without a snapshot
    # regeneration is announced instead of silently graded around.
    # 3071 (2026-09-02, on merge): MEASURED on the merged file. The
    # shadow branch recorded 3068 and main 2996 for changes that both
    # landed; neither number describes the file that now exists.
    # RAISED to 3175 (2026-09-05): two poll-payload builders for
    # the environment archive, homed here for the reason
    # fdictAssessEnvelopeImageCurrency beside them is —
    # both the pipeline poll and the L3 readiness route read
    # them, and a route module may not import a sibling. The
    # second is the connect-time probe of whether the daemon
    # still holds the pinned image, which cannot live on the
    # poll path: that path makes no daemon call, and the row it
    # feeds says an archiving opportunity is permanently gone,
    # which needs positive evidence rather than a guess.
    # +10 (2026-09-05, review): the presence probe reads the
    # envelope through the context's container adapter (a host
    # adapter over a container path finds nothing, so CLOSED was
    # unreachable), and a FAILED deposit no longer repaints the
    # row UNCHECKED. Both are the reasons, written where the
    # next reader will look for them.
    # +1 on 2026-09-07: the reproduction route module's registration.
    # 2026-09-08: +39 for the environment-archive row payload gaining
    # its Level 2 verdict, the recorded answer and the unchecked
    # reason, plus the small reader for the answer. Same cohesive
    # responsibility (this module builds the poll payloads), so the
    # seam a split would need does not exist here; the candidate seam
    # is moving the whole archive-row builder beside its routes.
    # RAISED to 3287 (2026-09-10): the terminal resize became an
    # ORDERING problem rather than a single ioctl call. xterm
    # re-wraps its buffer the instant it is resized while the
    # program in the pane learns its width only on SIGWINCH, so a
    # repainting agent had its frames painted at a width they were
    # not composed for and stranded old output on screen -- the
    # duplicated-text report that stood for months. The fix is the
    # read loop draining the pty and resizing it BEFORE the browser
    # is told it may reflow. That is the same responsibility this
    # module already owns (it holds both terminal loops), so the
    # growth is one concern deepening, not a second arriving.
    # A split of the terminal streaming loops into their own module
    # is the real seam here and is worth doing on its own terms --
    # deliberately NOT bundled into a defect fix.
    # +62 (2026-09-11): the connect-time image capture also records
    # whether the running image IS the obtained pin or is DERIVED from
    # it, and the currency assessment reads that beside the value
    # comparison. Both sit on the capture they extend; the seam named
    # above is unchanged.
    # Merged 2026-09-12 at the MEASURED size of the two branches
    # together, never the sum of their allowances.
    # +18 (2026-09-14): the environment-archive row payload gains its
    # deposit's permanence, and the sync-setup request gains the
    # credential-only flag a promotion needs. Both are fields on
    # shapes this module already owns.
    # +1 (2026-09-14): the promotion-recovery route module registers.
    # +55 (2026-09-23): the dispatch loop refuses a run aimed at
    # another project and names the project whose pipeline holds the
    # container, and the task records which project it runs. The
    # refusal's CONTENT moved out to agentProjectScope; what stays is
    # dispatch, which is this module's job.
    # +46 (2026-09-24): each dispatch takes its workflow path, its
    # directory and its provenance committer from the workflow it runs
    # rather than from the socket or the open slot, and the save seam
    # refuses a workflow read before a project switch. Dispatch again.
    # +53 (2026-09-24, same day): dispatch admits a run beside other
    # projects' runs once acknowledged, refuses a second run of the
    # same project, gives each run its process marker, and reads each
    # workflow's own dependency scan.
    # +113 (2026-09-24, same day): an agent's pipeline socket binds to
    # the project the agent works in -- found by discovery, read from
    # its own file, reloaded by the freshness gate from that file --
    # instead of the project the dashboard shows. Socket binding is
    # this module's job; the rule for which project lives in
    # agentProjectScope.
    # +1 (2026-09-25): registers the Prompt Record viewer's route module.
    # 3659 -> 3660 (2026-09-29): one registration line for councilCredentialRoutes.
    # 3660 -> 3661 (2026-09-29): one registration line for councilSnapshotRoutes.
    # 3661 -> 3678 (2026-10-01): fdictConfinedWriteKeywords, the one place
    # that turns the lexical write denylist into the write's own confinement.
    # 3678 -> 3719 (2026-10-01): an interactive pause belongs to its run:
    # the per-run registry, the replay to a reconnecting socket, and the
    # frame routing that finds the waiting run.
    # 3719 -> 3720 (2026-10-01): the dependency scan's task is kept referenced.
    # 3720 -> 3767 (2026-10-01): a malformed or unresolvable run frame is refused with an event.
    # +1 (2026-09-26): registers the committed-file route module.
    # +2 (2026-09-28): the envelope-currency comparison passes the
    # agent-free environment's identity, so a pin on the environment
    # below the agents reads as derived rather than as drift.
    # +9 (2026-09-28): the archive row's payload carries the deposit
    # plan -- where a deposit can go and which is recommended.
    # 3671 -> 3770 (2026-10-04): measured after merging the agent-free
    # environment archive branch into main; both sides' growth.
    # 3770 -> 3771 (2026-10-06): one registration line for uploadRoutes.
    # 3771 -> 3772 (2026-10-06): one registration line for downloadRoutes.
    # 3772 -> 3782 (2026-10-15): re-exports the ten public
    # fileStatusManager symbols, required by the orchestrator re-export
    # invariant.
    # 3782 -> 3787 (2026-10-28): the post-save self-write bookkeeping
    # is one function, shared by the save and the project rename.
    # 3787 -> 3809 (2026-10-28): a run the carrier refuses while a Quit
    # holds the gate says so, rather than calling it a busy container.
    # 3782 -> 3783 (2026-10-28): the agent-token comparison is constant-time.
    # 3783 -> 3784 (2026-10-29): the remote-binding routes are mounted.
    # 3784 -> 3792 (2026-10-29): the Zenodo token migration routes are
    # mounted, and connect runs a migration pass.
    # 3809 + 3792 -> 3820 (2026-10-29): the two
    # lines of work above, merged.
    # 3820 -> 3821 (2026-11-07): mounts the saved dashboard layout routes.
    # 3821 -> 3822 (2026-12-14): re-exports fbDropContentVouchedModifications, as it does every fileStatusManager public name.
    # 3822 -> 3820 (2026-12-18): a scan's own failure handling moved to stepDependencyScan with the rest of its lifecycle; the scan-flight map is registered here.
    # 3820 -> 3825 (2026-12-23): the body model for deleting test files
    # no command runs, beside the other test-route bodies.
    # 3825 -> 3826 (2026-12-27): mounts testAnswerRoutes.
    "pipelineServer.py": 3826,
    # NEW at 975 (2026-07-31): the commit-guard carrier (design §8) is
    # one normative unit — three commit modes, the shielded supervisor
    # + registry, the out-of-band cancellation plane, the parent-gated
    # helper spawn, and the ordered-shutdown drain. Splitting it would
    # smear a single security boundary (who may commit a container
    # mutation, and who releases the drain) across call hops; every
    # piece changes for the same reason (the §8 model).
    # +19 (2026-08-02): the lock holder registers WHAT it is doing, so
    # a busy refusal can name the live operation. An asyncio.Lock knows
    # only that it is held; the metadata has to live with the holder,
    # and the holder is the supervisor this module owns.
    # +40 (2026-08-02): the carrier refuses a coroutine worker at
    # RUNTIME -- both the declaration and an awaitable result -- because
    # a source-shape check caught only the spelling that had already
    # burned us.
    # +22 (2026-08-02): the coroutine-worker refusal moved to the public
    # entrance as well, so a programming error cannot journal an
    # operation and quarantine a container before being caught.
    # +4 (2026-08-05): CommitRefusedError reparented off PermissionError
    # onto ControlPlaneRefusalError, which is an import line and a
    # three-line docstring pointing at the base. No responsibility
    # moved in or out -- the module is still the §8 commit boundary --
    # and the rationale lives once, on the base class, rather than
    # being restated here.
    # +80 (2026-08-08): the automatic-read pause (host mode wave 3).
    # An automatic read -- one the dashboard issues on its own -- must
    # never QUEUE behind live work, so mode (b) grew a "report what is
    # busy instead of acquiring" path. The decision has to be taken
    # inside the supervisor, immediately before the acquire and with no
    # await in between, or it can go stale between deciding not to wait
    # and the wait it decided against; that is why it lands here rather
    # than in the caller. The three busy states it reads (a live
    # supervisor, a drain held by a non-carrier such as reconcile, a
    # live durable task) are the three this module already tracks, so
    # no responsibility moved in.
    # +33 (2026-08-28): ftOpenDisposableContainerAdmission — the seam
    # the L3 shadow rerun opens for a container vaibify created and
    # will destroy. It has to live here and nowhere else:
    # _fadmissionMintForCommitCarrier is importable ONLY by this module
    # (structurally enforced), which is what makes an admission
    # unforgeable in practice rather than by convention. No
    # responsibility moved in — it is one more mode of the one thing
    # this module does.
    # +N (2026-08-30): a durable task RECORDS what it is, so a busy
    # refusal names the live work instead of saying "a durable task
    # is already live" -- which a researcher could not tell from
    # "something is stuck". Every launch site passes its own name.
    # +10 (2026-09-01): the disposable admission's docstring explains
    # why it is minted DURABLE -- the rerun's steps stream through the
    # durable-exec gate, and minted plain it refuses every step of
    # every shadow rerun (external-review finding).
    # +115 (2026-09-24): a durable launch may JOIN live work of its own
    # joinable kind -- pipeline runs of different projects in one
    # container share one durable record, which release, transfer and
    # the reaper keep reading as the container's one unit of live work.
    # The join, its member bookkeeping and the join-aware busy question
    # are durable-launch semantics; they belong beside the launch.
    # 1317 -> 1321 (2026-10-01): type-only imports name the annotations.
    # 1321 -> 1359 (2026-10-28): the carrier's entry asks the Quit
    # gate, and names every live item so a Quit can say what it waits for.
    # 1359 -> 1385 (2026-11-07): modes (a) and (b) settle the record of
    # a request the identity gate refused before its effect existed;
    # it stayed IN_FLIGHT, a phantom operation per refused request.
    "commitCarrier.py": 1385,
    # NEW at 810 (2026-08-01): ORPHANED_SESSION slice 8 added the fifth
    # allowlisted operation, `mint-bootstrap` (the headless `vaibify do`
    # credential, §6b), to hostControlChannel.py. The module IS the
    # closed operation schema plus the one peer-credential portability
    # shim that guards every operation in it; a handler homed elsewhere
    # would be an operation the allowlist does not visibly enumerate,
    # which is the property this protocol exists to hold.
    # +5 (2026-08-02): the break-glass stop callback now reports whether
    # it PROVED the container stopped or absent, so the handler's local
    # shim documents that contract instead of forwarding blindly.
    # +4 (2026-08-02): the force-abandon routes its poison through the
    # single writer and schedules the connection fencing.
    # 819 -> 833 on 2026-08-07: a cross-platform fix, not new
    # responsibility. A hub that closes on a peer it will not serve
    # surfaces as EOF on macOS and RST on Linux, so the client had to
    # catch the reset and give the same sentence; the comment explaining
    # that is most of the rise, and it earns its place -- the suite is
    # developed on macOS and CI was the only place the difference could
    # ever appear.
    # +51 (2026-08-10): one more allowlisted opcode,
    # ``abandon-host-journal`` (host-mode wave 5). Deliberately a
    # SEPARATE handler rather than a mode branch inside the
    # break-glass: the two clear the same marker for opposite reasons,
    # one having proven the writer gone and one having recorded that
    # nobody could, and a single opcode choosing between them on a
    # registry lookup would make the unproven path reachable by
    # accident. The duplication is the point.
    # +31 (2026-08-17): the held-hub reconcile transaction was
    # factored out of the socket handler into
    # fdictReconcileHeldContainer so the dashboard's quarantine route
    # runs the IDENTICAL prove-and-clear — two entry points, one
    # transaction, which is the whole reason the route lives on this
    # module's core rather than reimplementing it.
    # +5 (2026-08-18): mint-bootstrap accepts bRemoteSession. The
    # operation already existed; it now carries one flag, read from
    # a request the socket already parses.
    # +39 (2026-08-18): list-reattachable. The socket is where a
    # process asks the hub questions only the hub can answer, and
    # "which session here lost its browser" is exactly that -- a
    # returning client cannot know, because it never named a project.
    # It NAMES rather than chooses: whether to reattach, and what to do
    # with more than one candidate, stays with the caller, which can
    # ask a human. Putting the choice here would have made the socket
    # decide policy.
    # +83 (2026-09-10): repair-container. A repair RESTARTS or
    # RECREATES a container, which is a lifecycle operation the owning
    # hub is answerable for -- so `vaibify repair` asks it here rather
    # than reaching around it, exactly as `vaibify reconcile` does, and
    # under the same bounded wait on the same container-mutation lock.
    # The transaction itself is not here: it lives in
    # docker/containerLifecycleRepair.py, shared with the direct lane
    # that runs when no hub holds the container. What this module owns
    # is what it already owned -- validation, the flock question, and
    # the drain.
    # +28 (2026-09-10, review round 2): the recreate refusal. A
    # RESTART keeps the container's id, so every hub-side binding to it
    # stays true; a RECREATE does not, and this hub's owner record,
    # workflow cache and file paths are all keyed by the old one. The
    # refusal and its reasoning live here because this is the module
    # that knows a hub holds the container.
    # 1070 -> 1078 (2026-10-28): the reconcile stop holds the name's
    # lifecycle lock, so it cannot interleave with a rename or a start.
    # 1078 -> 1146 (2026-10-28): describe-busy, close-admissions and
    # reopen-admissions, a parent's Quit reaching the hubs it spawned.
    "hostControlChannel.py": 1146,
    # NEW at 823 (2026-08-01): sessionLifecycle.py is the single
    # state-transition authority (design §3) — claim, release,
    # transfer, and now the slice-6 orphan transition commit in one
    # module, each under the same canonical lock order. Splitting the
    # transitions apart would smear the one place that may commit an
    # ownership state change across several files; every function here
    # changes for the same reason (the §1 state machine).
    # +100 (2026-08-01): ORPHANED_SESSION slice 6 — the owner-aware
    # session sweep and the evaluator pass that drives it. It belongs
    # beside the orphan transition it commits through: the sweep's
    # whole point is that an expired OWNING session must go through
    # fnOrphanSession, never a bare revoke, so splitting it out would
    # put the caller and the only correct commit path in different
    # files. The evaluator's SCHEDULING lives in serverLifespan.
    # +60 (2026-08-01): ORPHANED_SESSION slice 7 — the absolute cap and
    # fdictSessionExpiryView, the backend truth the pre-expiry warning
    # renders. The view is the read side of the very predicate beside
    # it (the cap is the deadline it counts down to, and the socket
    # veto it must NOT count down to); homing it anywhere else would
    # let the countdown and the expiry drift apart.
    # +101 (2026-08-01): ORPHANED_SESSION slice 6 — the §10 explicit
    # release authority: the busy arbitration (live run / live guarded
    # mutation / live agent, with force scoped to the agent alone) and
    # the channel close that must precede freeing the flock. It is the
    # same transition table as the rest of this module and shares its
    # lock order, its terminal drain, and its connection-detach helper.
    # +146 (2026-08-01): ORPHANED_SESSION slice 9 — the start axis's two
    # ownership transitions (§10b): ftReserveContainerForStart, whose
    # claim-plus-cardinality read-check-write must be atomic against a
    # concurrent claim on a DIFFERENT container, and
    # ftSettleFailedStartOwnership, which frees the flock only for a
    # settlement proven clean. They live here for the same reason every
    # other transition does — this is the only module that may call the
    # ownership primitives — plus the public cardinality-lock accessor
    # and the start-result entitlement rebinding in the transfer commit.
    # +17 (2026-08-01): the failed-start settlement may free the flock
    # only for a record the start CREATED. A start on a container the
    # caller already owns reserves on the existing record, and releasing
    # that dropped a valid owner's lease and flock when the start
    # refused — one click on an already-running container you own. The
    # guard belongs here, in the module that owns release, rather than
    # in the settlement callback that answers cleanliness.
    # +24 (2026-08-02): the failed-start release gate compares the
    # RECORDED ownership identity against the live record instead of a
    # Boolean, so a start cannot free ownership a transfer replaced
    # while it ran.
    # +22 (2026-08-02): fnScheduleConnectionFencing — closing a fenced
    # socket is an await, and the poison commit is synchronous under the
    # held locks, so the close is scheduled rather than awaited there.
    # +6 (2026-08-02): the transfer docstring records that a live
    # mode-(c) task is ADOPTED rather than refused, and why -- an
    # external review read the old wording as a claim that transfer
    # blocks every live mutation, which it does not and should not.
    # +12 (2026-08-02): the transfer docstring enumerates its three
    # cases (lock-held refuses, durable adopts, unregistered is
    # invisible) after an earlier wording claimed the opposite of the
    # third.
    # +51 (2026-08-10): fbOwningBrowserIsPresentBeforeFirstSocket, the
    # reaper's presence veto for a claim that has not opened its first
    # socket. It is a lifecycle clock, and this module is where the
    # lifecycle clocks live — it reads the browser-session stamp the
    # §11 sweep reads and answers about the same ACTIVE/ORPHANED states
    # the §4 trigger two functions above it answers about. Homing it in
    # serverLifespan (its only caller) would put a window that decides
    # whether an ownership survives in the module that merely schedules
    # the pass.
    # +1 (2026-08-12): the transfer's quarantine refusal names the
    # record's kind and target, like the sentence directly below it
    # already did. A refusal identified only by a hex id sends its
    # reader to debug the guard rather than the operation.
    # +17 (2026-08-17): ffReconnectWindowSecondsForSession. The window
    # already lived here as a constant; what is new is that it is now
    # ANSWERABLE, because the client is told the window rather than
    # holding a second copy of it. The docstring carries why, which is
    # the part a future reader needs before adding a lane with a
    # different window.
    # +18 (2026-08-18): the remote lane's hold window and the
    # branch that chooses between the two. The window already
    # lived here; what is new is that there are two of them and a
    # session decides which applies. Same responsibility, and the
    # alternative -- a second module owning one constant -- would
    # put the pair somewhere they could drift apart.
    # +14 (2026-08-20): a live Agent Council drive joins the release
    # busy-refusals, beside the durable-task and guarded-mutation
    # vetoes it behaves like (not force-overridable): paid provider
    # work no release should silently abandon. The predicate lives in
    # the controller; this is only the arbitration point reading it.
    # +56 (2026-08-20): council admission closes ATOMICALLY inside the
    # release commit (close-then-recheck in one synchronous stretch
    # under the mutation lock) and reopens on an aborted release or a
    # fresh claim — the check-then-act race where a respond authorized
    # in the same tick could start a paid turn after the busy check.
    # The arbitration point lives here because the ordering against
    # the flock is the whole point.
    # +23 (2026-08-20): council settlement moved INSIDE the release
    # transaction (_fnSettleCouncilStateBeforeRelease under the
    # mutation lock, reopen-on-any-non-commit in finally) — the
    # post-release drain raced a new claim's admission reopen.
    # +31 (2026-08-21): the council settlement helper became a REFUSAL
    # (busy when a boundary is unproven; the finally reopens and the
    # owner is kept), and the start-reservation door reopens council
    # admission exactly as a claim does — a released-then-restarted
    # container inherited the previous era's closed admission.
    # 1530 -> 1546 (2026-08-25): a chairbot answering a question is
    # its own release-busy clause with its own words. Widening the
    # council clause would have sent the researcher to "stop the
    # council", which does not end a conversation.
    # 1546 -> 1580 (2026-08-27): the orphan commit, session expiry,
    # release outcomes, transfer, and start reservation each log the
    # transition they commit (tests/testLifecycleLogging.py pins the
    # orphan line — the one whose silence made a lease loss
    # undiagnosable).
    # 1580 -> 1724 (2026-08-29): the session windows became host-global
    # SETTINGS. The three-tier resolvers, their live re-read at every
    # evaluation (which is what lets raising the cap rescue a session
    # that has not expired), and the sentence a returning researcher is
    # shown in place of a bare "Unauthorized" all live where the
    # windows are decided. Not split: they are the same responsibility
    # this module already owns — deciding when a browser session ends —
    # and moving them out would put the policy in one file and the
    # numbers it reads in another.
    # 1758 -> 1825 (2026-09-21): the warning became a sequence of
    # FRACTIONS of the cap rather than a fixed lead, and gained the
    # renewal the researcher can answer it with. All three additions
    # read or write the same clock this module already owns: the two
    # band helpers answer "how far through its cap is this session",
    # the renewal restarts that clock, and every one of them is
    # meaningless away from the cap resolver above them. Homing the
    # bands elsewhere is the specific mistake the frontend is forbidden
    # to make — a second copy of the thresholds firing at a moment the
    # server does not believe in. The band a session is in, and how
    # loudly to announce it, are both decided here for that reason.
    # +2 (2026-09-24): a transfer retags every project's run and adopts
    # every command the shared durable record has in flight.
    # 1837 -> 1839 (2026-10-01): a fenced socket's close task is kept referenced.
    # 1839 -> 1870 (2026-10-09): a claim refused busy while a reaper pass is
    # ending an earlier hub's sessions says so, and a granted claim of a
    # running neverSleep container starts its session lane; the claim path
    # is the one place that holds the verdict, the state and the lock.
    # 1870 -> 1872 (2026-10-28): a claim is refused while a Quit settles.
    # 1872 -> 2003 (2026-11-25): the expiry warning leaves a record. The
    # view logs the first read of each band, a page's report of what it
    # did with a warning is checked against the server's own bands and
    # logged, the expiry line names the highest band the session was
    # told, a renewal names its session and control, and the ended
    # notice and orphan line say terminal work stops. Each is the record
    # of the view or the expiry beside it, homed here for the reason the
    # view is: so what is logged and what is enforced cannot drift.
    # 2003 -> 2006 (2026-12-01): a granted claim points a sealed container's proxy at the claiming hub, beside the keep-alive it already starts (projectEgressLifecycle holds the pin).
    "sessionLifecycle.py": 2006,
    # NEW at 963 (2026-08-20, review fixes): the controller crossed the
    # default cap when the enabled launch path became real — the
    # once-per-campaign runner-access provisioner (egress boundary +
    # staged credential) the production connection factory wears, its
    # release on every no-further-turn settlement path, the
    # transactional launch (a failed start leaves a failed record,
    # never a phantom planning one), the release busy-predicate, the
    # bounded shutdown settle, and the fuller plan.md composition. One
    # cohesive responsibility: the controller is the sole writer of
    # campaign state, and every one of these is a campaign-lifecycle
    # transition it alone may make; a separate "provisioning module"
    # would move the access lifecycle away from the settlement points
    # that release it, which is how resources get stranded.
    # +91 (2026-08-20, second-review fixes): credential staging became
    # per-turn (the provisioner owns egress only), the release drain
    # SETTLES paused runtimes instead of merely flagging them, delete
    # gained its controller half (fdictDisposeCampaignRuntime), the
    # launch window counts as live for the busy predicates, an
    # indeterminate egress teardown keeps its retry state, and plan.md
    # gained resolved model provenance and the sealed content hash.
    # Still the one responsibility: every line is a campaign-lifecycle
    # transition only the sole state-writer may make.
    # +98 (2026-08-20, third-review fixes): teardown returns a
    # SETTLEMENT (indeterminate keeps the retry state; delete refuses
    # rather than orphan what the startup sweep could no longer name),
    # cancellation takes the same launch-settlement path as any fault,
    # and the release authority's atomic admission close/reopen pair
    # plus the command gate that enforces it. Same one responsibility.
    # +47 (2026-08-20, fourth-review fixes): the SHIELDED runtime
    # build — cancelling the awaiting future never stops the worker
    # thread, so the failure handler waits the thread out
    # (_fnAwaitBuildWorkerCompletion) before cleaning, closing the
    # reproduced late-registration leak — and the provisioner records
    # its tombstone BEFORE creating anything, keeping it when its own
    # in-line cleanup is indeterminate.
    # +15 (2026-08-21): the resource drain returns a SETTLEMENT
    # (bAllSettled + the campaigns whose boundaries are unproven) so
    # the release authority can veto rather than drop a lease over a
    # proxy nobody proved gone — retaining the runtime told the caller
    # nothing.
    # +7 (2026-08-21): the plan renderer gained the three design 7.1
    # sections the turn schema now asks participants to produce
    # (rejected alternatives, verification requirements, stop
    # conditions) — the artifact half of the charter 1.1.0 change.
    # +7 (2026-08-21): the runtime gateway is handed the campaign's own
    # project container name, so the containers it creates say whose
    # they are. This is the production join for the peer-hub isolation
    # fix; the reconcile logic itself lives in the registry, which is
    # where survivor settlement already lived.
    # 1228 -> 1232 (2026-08-22): the launch records the snapshot's
    # SCOPE beside its identity, so a partial snapshot travels to the
    # participants as a statement rather than as silence.
    # 1232 -> 1240 (2026-08-24): the connection is built with the
    # CAMPAIGN's turn time budget rather than the module default, so
    # raising the setting actually governs a turn.
    # +1 (2026-08-25): the continuation carries the per-decision answers
    # through to the engine.
    # 1241 -> 1250 (2026-08-25): the startup classifier declines to
    # declare a live peer hub's campaign interrupted. The check belongs
    # in the loop that does the classifying — one line earlier and it
    # would be filtering a list nobody had read yet.
    # 1250 -> 1316 (2026-08-25): the ask-the-chairbot conversations
    # join the controller state, so what settles a container's live
    # council state settles its conversations too — the release
    # drain, the delete disposal and the shutdown settle each grew
    # the chat half beside the runtime half they already had.
    # +21 (2026-08-26): fsComposePlanMarkdown watermarks an unaccepted
    # draft in the document's own text and takes the route-computed
    # staleness sentence — the composer stays the ONE renderer, so the
    # honesty additions land in it rather than in a second one.
    # +256 (2026-08-26): explicit resume (continuation plan section 4)
    # — the launch-time identity pins, the five admission refusals, the
    # non-destructive runtime rebuild the respond path shares, and the
    # resume command itself. The refusals live beside the launch whose
    # transactionality they deliberately invert; a separate module
    # would put the two failure disciplines a hop apart and invite the
    # wrong one being reused (which is exactly the 4.3 hazard).
    # +144 (2026-08-27, review fix R2): the retry command — the
    # same admission ladder as resume (which is the point: "Reconcile,
    # then Retry" IS the unsettled-work refusal), the whitelist
    # consultation, and the evidence marking that precedes the
    # engine's retirement checkpoint.
    # +16 (2026-08-27, review round 2): retry surfaces the
    # standing-stop choice exactly as resume does — a kept flag would
    # archive the retried campaign the moment its drive starts.
    # 1753 -> 1787 (2026-08-27): campaign work rests the chairbot
    # conversation before the unsettled gate — an open chat's runner
    # reservation turned every "Record decision" into a reconcile
    # instruction over a healthy conversation.
    # 1787 -> 1798 (2026-08-27): an egress-provisioning fault on a
    # runtime rebuild carries its reason back as the route's refusal —
    # a retry died as an unhandled 500 and the click looked like
    # nothing.
    # +implementation councils (2026-08-28, researcher direction):
    # the kind-aware walk, the patch schema, the seeded convene and
    # the patch artifact. One cohesive protocol addition across the
    # modules that already own each seam — no module gained a
    # second responsibility.
    # 1810 -> 1841 (2026-08-28): a spent runtime record no longer
    # blocks the retry it exists for; the refusal that survives names
    # the startup sweep.
    # 1841 -> 1895 (2026-08-28): a stale quarantine is RE-PROVED
    # against the daemon before it can refuse a retry, and the refusal
    # that survives names the hub restart rather than a reconcile
    # command that has never touched council reservations.
    # 1895 -> 1931 (2026-08-28): a participant retired by a TRANSIENT
    # failure rejoins when the researcher continues the council — one
    # rate limit used to retire a model for the campaign's life, and
    # with two participants the next blip was a quorum shortfall
    # nothing could leave.
    # 1931 -> 1952 (2026-08-28): an unproven egress teardown is
    # RE-ATTEMPTED before it may refuse a continuation — one unlucky
    # cleanup used to cost a hub restart on every later attempt.
    # 1952 -> 2066 (2026-08-29), MEASURED on the merged file, not
    # summed from the branch numbers (2021 pause, 1997 charter): the
    # pause command beside the plan document's new notes section and
    # the deliberation summary. The document changes are both inside
    # fsComposePlanMarkdown, this module's existing single authority on
    # what that artifact says.
    # 2066 -> 2091 (2026-08-30): the output cap and the stall
    # window threaded to the connection, beside the wall clock
    # that was already there. Same responsibility — this is where
    # a campaign's budgets become a runner's budgets.
    # 2142 -> 2187 (2026-09-22), MEASURED on the file, not summed: a
    # settled campaign's delete WAITS for the drive task's epilogue
    # instead of refusing over it. The epilogue is this module's own
    # turn retirement and egress teardown, and the wait reads the same
    # liveness predicate every other continuation reads, so it belongs
    # beside them; extracting it would put half of one refusal
    # decision behind a call hop.
    # 2187 -> 2188 (2026-09-29): the launch passes the manifest to the scope
    # note so participants learn what a tracked snapshot left out.
    # 2188 -> 2197 (2026-10-01): the plan seal hashes the file as written.
    # 2197 -> 2204 (2026-10-01): the baseline executor runs under the
    # campaign's turn wall clock, named once for both budgets.
    # 2204 -> 2219 (2026-10-01): runners are created with the limits the
    # daemon allows, resolved once per campaign runtime.
    # 2219 -> 2238 (2026-10-01): a campaign a dead hub interrupted gets its
    # running attempt settled as an interruption, so Retry can admit it.
    # 2238 -> 2251 (2026-10-01): the shutdown releases the egress boundary after the runners drain.
    # 2251 -> 2279 (2026-10-26): the launch composes the note telling a
    # member what its council's kind permits and how much room it has.
    # 2279 -> 2283 (2026-11-07): shutdown and release set chairbot conversations aside instead of closing them, with why.
    "agentCouncilController.py": 2283,
    # NEW at 857 (2026-08-27): the conversation now outlives its
    # runner (researcher ruling — it must survive a meeting or a
    # class). Resting, waking, and the campaign-work drain predicate
    # are the same lifecycle the module already owned; the clocks
    # changed from bounding the conversation to bounding only the
    # runner's credential residency.
    # 868 -> 870 (2026-10-01): the chat runner is created with the limits
    # the daemon allows.
    # 870 -> 969 (2026-11-07): a hub shutdown or lease release sets a chairbot conversation aside, open on disk, and every state change is saved (records in agentCouncilChatRecords).
    "agentCouncilChat.py": 969,
    # NEW at 899 (2026-08-01): ORPHANED_SESSION slice 9 —
    # startReservation.py is one lifecycle (design §10b): arbitrate the
    # start under the flock and the cardinality lock, launch it as a
    # mode-(c) durable task, settle it, cancel it, and deliver its
    # outcome. The one real seam has already been taken — the bounded
    # outcome ledger lives in startResultStore.py, which changes for
    # its own reasons (lifetime, caps, rebinding) — and what remains is
    # a single state machine whose steps share the reservation object
    # and the two locks. Splitting it further would put the ordering
    # that IS the safety argument (process confirmed exited → labelled
    # container conclusively gone → reservation compare-and-deleted →
    # flock freed) across several files.
    # +9 (2026-08-01): the reservation records whether the start
    # established the ownership it runs under, which is the fact the
    # settlement guard above consults.
    # +145 (2026-08-02): the start arbitration hardening — the
    # already-running refusal that precedes the reservation, the
    # re-inspection of the exact incarnation before SUCCEEDED may be
    # committed, the hard ceiling, and the owner-lease recovery for a
    # poll whose result record has expired. All four are steps of the
    # same ordering, and that ordering IS the safety argument, so they
    # belong beside it rather than in a module that would have to
    # re-derive the reservation's state to act.
    # +13 (2026-08-02): the quarantine path poisons through the single
    # writer and fences the container's pipeline socket.
    # +3 (2026-08-08): the reservation probe's daemon-down guard
    # asks fbDockerReachable (host-mode wave 2).
    # +N (2026-08-30): a durable task RECORDS what it is, so a busy
    # refusal names the live work instead of saying "a durable task
    # is already live" -- which a researcher could not tell from
    # "something is stuck". Every launch site passes its own name.
    # 1069 -> 1119 (2026-10-01): the start asks how an unbuilt image may
    # run before it reserves, and a failed restricted launch says so.
    # 1119 -> 1122 (2026-10-01): type-only imports name the annotations.
    # 1122 -> 1123 (2026-10-03): the process handle's annotation names
    # its import, under the type-only guard.
    # 1123 -> 1136 (2026-10-08): the start reads how the stopped
    # container it removes ended, BEFORE removing it, and records an
    # out-of-memory kill when the start settles; the worker thread has
    # no app state, so the evidence rides the start task record.
    # 1136 -> 1141 (2026-10-28): the reserved create-and-start holds the
    # name's lifecycle lock, so a rename or a CLI start cannot land
    # between the clear, the create and the start.
    # 1141 -> 1174 (2026-11-04): the start route asks, before reserving, to approve what the container may reach (ruling D2).
    "startReservation.py": 1175,
    # +5 (2026-07-02): push-staged guards the commit on "anything
    # staged?" so an already-committed repo still pushes.
    # +13 (2026-07-10): the host ls-remote validation resets ambient
    # git credential helpers (credential isolation) so it can only
    # exercise the vaibify-managed token, never a keychain entry for
    # the same host.
    # +33 (2026-07-10): fbCopyCredentialInContainer — the in-container
    # keyring snapshot/restore primitive for the connect flow's
    # stage-validate-commit; the secret never crosses the exec
    # boundary.
    # +69 (2026-07-25): the GitHub connectivity check grew a host lane.
    # The push runs on the host, so a container-only probe reported
    # "Connected" while every dashboard push was refused; the check now
    # resolves the same credential the push will use and reports both
    # lanes separately. Cohesive with the connectivity family here.
    # +16 (2026-08-12): the two DAG exporters collapse into one
    # renderer whose scratch and persist paths are resolved per
    # resource. Net of the collapse it is +16 of docstring stating why
    # a host project cannot render into /tmp or /workspace, and one
    # fewer duplicated body.
    # +103 (2026-08-12): the three credential dispatchers that pick
    # the keyring this project uses, and the two connectivity probes
    # that follow them. Cohesive with the credential family already
    # here -- the container primitives beneath them are unchanged and
    # still say what they do.
    # +54 (2026-08-12): every program this module composes imports
    # vaibify, keyring or requests, so each names the interpreter
    # that has them and the directory where this resource keeps
    # zenodoClient. Cohesive with the command building already
    # here.
    # +33 (2026-08-17, host GitHub check): the two probe commands
    # become composers of the project repo path (mode-correct for
    # host projects), plus the empty-path refusal and the recorded
    # rationale for why no root may be hardcoded here.
    # +10 (2026-08-17, push retry): the add-variant push adopts the
    # staged variant's commit guard, with the docstring recording the
    # stranded-commits failure it closes.
    # +16 (2026-08-26, single-file push): ftResultAddFileToGithub
    # finally adopts the SAME commit guard — it had been left with the
    # unguarded chain since 2026-07-02 and shipped that defect, so the
    # docstring records the class-versus-instance miss and the
    # non-obvious reason the grouping parentheses matter (a clean index
    # stops under either parse; only a dirty one diverges). This entry
    # falls again if the deprecated, caller-less
    # ftResultPushScriptsToGithub is removed.
    # -110 (2026-08-26, deletion): ftResultPushScriptsToGithub and the
    # four helpers only it reached are gone. Deprecated, caller-less,
    # and the least safe command path in the module -- `git add -A`
    # with no hardening flags at all, where every sibling carries the
    # protocol/symlink/submodule guards. Deleting it removed three
    # rows from the audited ledgers, one of them an UNCLASSIFIED
    # arbitrary-command site.
    # +16 (2026-08-26, dedup): the three push variants' identical
    # commit/push/report tail becomes _fsComposePublishSuffix. The
    # extraction removes 12 duplicated lines and the docstring costs
    # more than that back — deliberately, because the duplication had
    # already caused a fix to land in two of three sites and forced
    # iExpectedOccurrences=3 on two falsification entries. The history
    # is the reason the seam exists, so it lives at the seam.
    # +90 (2026-08-27): the Zenodo validation failure classifier —
    # ftResultValidateZenodoToken and fsClassifyZenodoValidationFailure.
    # Every failure (missing container package, instance rejection, no
    # token, no network) used to collapse into "check deposit scopes";
    # the classifier lives beside the validation whose output it names.
    # +18 (2026-08-27): the archive script marks local file errors
    # distinctly and the classifier checks the marker FIRST, so a
    # missing local file can never again classify as a remote
    # notFound ("check your DOI").
    # +60 (2026-08-27): flistCollectZenodoArchiveCandidates — the
    # Zenodo push-modal candidates are the publication union the
    # gates actually compare, existence-filtered.
    # +9 (2026-08-27): the Repos-panel staged push stages tracked
    # changes (git add -u) before the guarded commit, so the
    # dirty-dot tooltip's "click Push to commit and push them"
    # becomes true.
    # RAISED to 2102 (2026-09-16): the archive flow gained
    # fnEnsureStagedClientCurrent, restaging the container-
    # side Zenodo client whose build-time copy broke a
    # 14-day container's publish with an ImportError. Same
    # archive concern.
    # 2112 after the same day's triage: staging tolerates a router
    # leg without the surface (AttributeError is "cannot stage",
    # not a crash).
    # 2112 -> 2132 (2026-10-01): the Overleaf CLI is run with an exact
    # argument vector and the token on stdin instead of composed shell text.
    # 2132 -> 2140 (2026-10-03): the Overleaf token validation asks from
    # an empty directory with the hardening list, so a repository in the
    # hub's working directory cannot configure the call that carries the
    # token.
    # 2140 -> 2141 (2026-10-12): the poll's discovery script counts the
    # conftest loader as an installed conftest.
    # 2141 -> 2142 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    # 2142 -> 2144 (2026-10-28): the integrity-read lane on the digest read.
    # 2144 -> 2572 (2026-10-31): the PROOF receipt's narrow write and staging hook, and the completion version's Zenodo steps and settlement (proof-receipt plan, A13).
    # 2572 -> 2574 (2026-10-31): the GitHub credential probe passes control-plane refusals through, now that the module imports the carrier (proof-receipt plan, A13).
    # 2574 -> 2604 (2026-11-24): an Overleaf token is checked as a candidate through the module's own hermetic ls-remote before it is stored, and the keyring presence check says when the keychain cannot be read (token-remedies plan, approved rise).
    "syncDispatcher.py": 2604,
    # +9 (2026-07-14): the run loop resolves each step's wall-clock
    # budget and threads it onto the stepStarted event so the state
    # writer can stamp it beside the step start time. Cohesive with the
    # per-step run orchestration it extends.
    # +87 (2026-07-16): the remote-data provenance recorder — after a
    # successful pull step, one exec sha256-hashes the declared
    # remote files, updates listRemoteData records, and emits
    # remoteDataRecorded. Cohesive with the step execution it stamps.
    # +4 (2026-07-18): the orchestrator re-export shim carries the
    # slug-contract helpers (fsSlugFromStepName etc.) from
    # pipelineUtils, as testOrchestratorReExportsAreComplete demands.
    # +1 (2026-07-25): the same shim carries fbStepIsInteractive, the
    # single interactive-flag classifier the runner now uses to pick
    # the interactive lane. No new responsibility.
    # +158 (2026-08-15, slice 4): remote-data provenance now refreshes
    # on EVERY step exit (closing the §4.5 pull-succeeds-later-
    # command-fails hole), hands the records to the threaded
    # committer, and runs inside the pull-marker bracket — publish
    # fail-closed before execution, conditional clear after the
    # records reconcile. One execution path, deliberately in one
    # place.
    # RAISED to 1661 (2026-08-15, host CPU): the host branch of
    # _ftRunSingleCommand now threads the wait4 reap's reading
    # (ExecResult.fCpuSeconds) instead of a hardcoded None, and the
    # comment beside it says where host CPU comes from. Three lines
    # of the same single purpose, not a new responsibility.
    # RAISED to 1672 (2026-08-15, structured determinism env, measured
    # after the chain rebase onto the wait4 change): the command list
    # now threads the host lane's environment overlay to the exec
    # primitive, passed only when present so the container call stays
    # byte-identical. Same single purpose — delivering a step's
    # command with its run environment — not a new responsibility.
    # RAISED to 1714 (2026-08-15, ruling R6 taint, measured after the
    # chain rebase): the run's shared taint record is created in
    # _fiRunStepList, set beside the three degradation event emits,
    # and read at step entry so a degrading step marks its
    # successors, never itself. The threading rides the existing
    # step-execution spine — the same single purpose, not a new
    # responsibility.
    # +10 (2026-09-01): a step whose directory is missing skips its
    # command checks. The command probe is "cd <dir> && test -f
    # <script>", so an absent directory made every command in the step
    # report "command not found" -- twelve lines for two faults, with
    # the two that mattered buried among them.
    # 1725 -> 1735 (2026-09-04): MEASURED. A failed command carries a
    # plain-English cause for the exit codes that have one, stamped on
    # the event rather than rendered by each surface -- the dashboard,
    # the run log and the CLI all report this failure, and a diagnosis
    # written three times is three diagnoses. Found by a researcher
    # driving the shipped example on Ubuntu, where every step returned
    # a bare "exit code 127".
    # RAISED to 1769 (2026-09-04): _flistRefreshConftestsBeforeRun
    # joins the preflight warnings collector, so each run re-probes
    # the conftests the connect-time sweep caches for the hub's whole
    # process. It sits here because a run is the moment a stale copy
    # starts to matter, and the collector is already the path that
    # reports to the researcher without blocking the run.
    # +2 (2026-09-23): the run's state and logs name its project.
    # +25 (2026-09-24): every container command a run starts exports
    # that run's marker, so a Stop can find its processes among other
    # projects' runs. The runner's command assembly is its job.
    # 1796 -> 1818 (2026-09-30): the attestation rerun's run mode, and
    # Verify using the run's own variables.
    # 1818 -> 1843 (2026-10-01): preflight, the warning probes and the
    # teardown joins run on worker threads, bounded.
    # 1843 -> 1845 (2026-10-01): the pre-step check also matches symbolic tokens.
    # 1845 -> 1863 (2026-10-03): the CPU-time wrapper hands the command to
    # a shell instead of to ``time``, and a CPU marker glued to an
    # unterminated last line is split off. Both are the runner's own
    # command assembly and output handling.
    # 1863 -> 1865 (2026-10-04): the run log names the epoch that dated the run.
    # 1865 -> 1873 (2026-10-12): the pre-run refresh targets the root the
    # steps RUN under, so the Level 3 shadow's copy gets the marker plugin.
    # -> 1874 the same day: re-exports
    # pipelineTestRunner.fsDescribeUnrecordableTestRun, required by the
    # orchestrator re-export invariant.
    # 1874 -> 1896 (2026-10-15): the step docstring states the
    # data -> plots -> tests order per mode, and a plot failure leaves
    # the tests unrun with a line that says so.
    # 1896 -> 1932 (2026-10-17): the attestation rerun's evidence. The
    # step label reaches every section as an invocation scope, and the
    # command loop names each command, exports its JUnit path and
    # records its exit status. The helpers that say WHAT is exported
    # live in rerunEvidence; what is left is the runner's own threading.
    # 1932 -> 1944 (2026-10-17): the execution profile (design I10) is
    # threaded through the run's preparation -- the replayed profile
    # from the rerun evidence, the run context handed back, the
    # profile's run-start warning and its pre-flight refusal. The
    # stages themselves live in determinismEnvironment.
    # 1944 -> 1955 (2026-10-17): the two section hooks that record how
    # each output was produced (design I7), and the run-context set-up
    # beside the execution settings. The record lives in
    # outputProvenance; the runner says only WHEN a section completed.
    # 1955 -> 1958 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    # 1958 -> 1960 (2026-10-28): the integrity-read lane import for the
    # remote-data hasher.
    # 1960 -> 1966 (2026-12-18): a run hashes its scripts before the first command and settles the record after the last (scriptChangeEvidence holds both).
    # 1966 -> 1969 (2026-12-20): a forced run of every step keeps each step's script record while it clears the rest of the statistics; the record's key names are re-exported with the rest of pipelineUtils.
    "pipelineRunner.py": 1969,
    # NEW at 876 (2026-08-13, slice 1): pipelineState.py crossed the
    # default cap gaining the acknowledged-write path
    # (fbWriteStateAcknowledged) and the StateWriter's terminal flush
    # with revert-on-failure, plus the executed-step stats record the
    # completion merge reads back. All of it is this module's one
    # responsibility -- the pipeline state file's schema and its
    # writers -- and the terminal flush must live beside the writer
    # thread whose in-memory state it merges into and reverts.
    # +68 (2026-08-13, slice 1 round 2): the terminal flush now rides
    # the writer thread's OWN queue as a result-carrying request. The
    # first version wrote synchronously from the caller's thread,
    # which broke single-writer ordering -- the writer thread could
    # land a pre-terminal snapshot AFTER the terminal write, so the
    # run's final durable state said running and the next poll lit a
    # phantom running marker (caught by the stop-test under full-suite
    # load). Ordering machinery belongs beside the thread it orders.
    # RAISED to 956 (2026-08-15, ruling R6 taint): the step-result
    # record carries the downstream-of-degraded-provenance flag so a
    # reconnect re-renders the mark; the growth is the flag's
    # only-when-True install and the docstring saying why.
    # +105 (2026-09-23): run state is per PROJECT. The path resolver,
    # the reader's choice of project (open, else the live run's), and
    # the container-wide busy question that the release and idle-exit
    # vetoes ask. All three are about where run state lives and who
    # reads it, which is this module's one responsibility.
    # +2 (2026-09-24): the live-run readers ask the per-project run
    # slots instead of a single per-container task.
    # 1063 -> 1068 (2026-10-01): the writer's stop accepts a join bound.
    # 1068 -> 1097 (2026-10-27): a host incident reaches the
    # container-readable state as a redacted, bounded summary.
    # 1097 -> 1102 (2026-10-27, review): the incident is redacted
    # before its whitespace collapses, and the real home path too.
    "pipelineState.py": 1102,
    # 1222 -> 1229 (2026-10-01): a TFRecord feature is read from the decoded example.
    # 1229 -> 1240 (2026-10-01): the module says where its loaders run.
    "dataLoaders.py": 1240,
    # +20 (2026-08-12): the runner asks where this resource may write
    # its program instead of naming /tmp, and shell-quotes the answer
    # because a host scratch path descends from the researcher's home.
    # +2 (2026-08-12): the program runs on the interpreter that has
    # vaibify's dependencies, which on the host is not python3.
    # 1214 -> 1215 (2026-10-01): the container twin reads TFRecord features from the decoded example.
    # 1215 -> 1213 (2026-10-19): two calls joined while the
    # introspection failures became OutputAnalysisError.
    # 1213 -> 1214 (2026-12-21): a ruler line's empty key is no name.
    # 1214 -> 1224 (2026-12-24): JSON that is itself a string of JSON
    # is decoded once more, as the quantitative loader does; without it
    # the generator found no values or keys in such files.
    # 1224 -> 1254 (2026-12-28): a JSON file whose top level is a list
    # is read as the same list under a key was (record keys, every
    # number), and keys in a layout still unread are reported, so the
    # generator never states "no keys" of a file that has some.
    "introspectionScript.py": 1254,
    # +30 (2026-08-24): per-category deterministic generation. A
    # researcher or agent asking for one tier must not have the other
    # two silently rewritten underneath them, so each write is gated
    # and an unrequested category is ABSENT from the result rather
    # than empty in it.
    # +47 (2026-08-27): generated test and standards filenames are
    # step-suffixed (fsStepTestSuffix), so two steps can never mint
    # the same basename into a flat Zenodo deposit.
    # +1 (2026-09-04): one line, re-exporting
    # conftestManager.flistRefreshConftestsForRun. The orchestrator
    # re-export invariant requires every public conftestManager symbol
    # to appear here, so this shim grows whenever that module gains
    # one.
    # +4 (2026-10-08): re-exports templateManager.fbIsVaibifyTemplateHash
    # and SET_PRIOR_TEMPLATE_HASHES, required by the same invariant.
    # +6 (2026-10-12): re-exports the conftest loader text and the
    # marker plugin's path and write helpers, same invariant.
    # 1151 -> 1052 (2026-10-19): language-model generation moved to
    # llmTestGeneration, which also holds the narrow fallback policy.
    "testGenerator.py": 1052,
    # +20 (2026-07-18): flistQueryHostDirectory gains bIncludeFiles
    # (+ _fdictBuildHostFileEntry) so import pickers can list host
    # files, not just directories (concurrent project-context lane).
    # +72 (2026-07-18): per-container resource limits — the
    # CPU/memory fields on CreateProjectRequest and
    # ContainerSettingsRequest, the settings GET/POST threading, the
    # _fnRequireValidResourceLimits API-boundary guard, and the
    # _fnUpdateYamlScalarField extraction the bool/number field
    # writers now share. Cohesive with the settings surface it
    # extends.
    # +27 (2026-07-25): _fnRequireLimitWithinRange — the API-boundary
    # guard now rejects non-finite and oversized caps, which %g would
    # otherwise render into vaibify.yml as text PyYAML reads back as a
    # string, bricking every later load. Cohesive with the guard it
    # replaces.
    # 1106 -> 1125: _fnRejectUninstallablePackages, refusing a conda
    # package list the image build would silently drop. Project
    # creation validation is this module's existing responsibility,
    # so this is the cohesive-module case, not a new concern.
    # +33 (2026-07-26): independent Codex/Gemini settings request fields,
    # readback, and validation. This is the existing container-settings API;
    # extracting a provider abstraction for three short branches would add
    # indirection without separating a distinct responsibility.
    # +9 (2026-07-31): the operation-journal state joins the registry
    # listing (design §8: QUARANTINED must never render as available)
    # and the claim threads the Docker connection into the journal's
    # automatic tier. Annotating listed containers with host lock and
    # journal state is this module's existing responsibility.
    # +7 (2026-07-31): the poison axis joins the same listing annotation
    # (design §2.1: a force-abandoned owner surfaces as bPoisoned, the
    # live in-process mirror of the durable quarantine record).
    # +32 (2026-08-01): the release route answers a RETAINED refusal
    # with 409 and its reason (design §10) instead of a 200 carrying
    # "bReleased: false", and reads the optional bForce flag off a
    # body the pagehide beacon may not send at all. The arbitration
    # itself is in sessionLifecycle; this is its HTTP skin.
    # +28 (2026-08-01): ORPHANED_SESSION slice 9 — the start route
    # becomes the reservation's HTTP skin (202 + status location, never
    # a lease), beside its cancel sibling and the canonical status
    # poll. The arbitration, launch, settlement, and delivery live in
    # startReservation.py; these three handlers resolve the browser
    # session, load the project config, and map outcomes to codes.
    # +3 (2026-08-02): the release force flag's docstring records that
    # an unreadable body fails CLOSED, replacing a rationale that
    # named a pagehide beacon the frontend deliberately never sends.
    # 1237 -> 1281 on 2026-08-06, the last three routes of the carrier
    # migration (stop, start/cancel, settings). Almost all of it is
    # rationale rather than code: the stop route's entry records an
    # AUDIT FINDING -- it holds no lock and writes no journal record,
    # because `container-lifecycle` is authorized without being
    # lease-enforced, so a stop must answer for a container nobody owns
    # and cannot take a lock that needs an owner record. Trimming that
    # to hit the number would delete the finding and leave the bare
    # declaration reading like a guarantee.
    # +9 (2026-08-08): three daemon-down guards ask
    # fbDockerReachable instead of `is None` (host-mode wave 2's
    # connection router made bare None checks meaningless).
    # +11 (2026-08-08): the claim path's host branches (wave 2 chunk
    # B) — a host project's resource id is its registry name (no
    # Docker query), and the take-over veto asks the host busy oracle
    # instead of walking the container list for a name Docker has
    # never heard of.
    # +9 (2026-08-08): start, cancel-a-start and stop refuse a host
    # project before asking the daemon (wave 3). One shared call and
    # its ordering comment per route — the refusal itself lives once,
    # in routeContext, because a second copy is how one of them would
    # come to answer differently from the others.
    # +18 (2026-08-08): registration carries the project's MODE. Until
    # it did, a host project could be created only from Python, so
    # nothing a researcher can reach could make one. The mode decides
    # which leg every later call takes, so it is recorded here rather
    # than inferred later.
    # +27: container recognition moved off an arbitrary exec onto the
    # typed read, and stopped swallowing a control-plane refusal as
    # "not a vaibify container". The added lines are the reasoning for
    # both — this defect cost a researcher a working dashboard and
    # every link in its chain was silent, so the next reader gets the
    # chain rather than a one-line docstring.
    # +43 (quarantine visibility): the read-only
    # GET /api/registry/{sName}/quarantine route surfaces WHY a
    # container is refused (its unsettled journal records + the host
    # remedy) so a researcher need not reach an agent. It is one more
    # container-scoped registry route, cohesive with claim/release
    # beside it; splitting it into its own module would be the premature
    # abstraction the "When to modularize" guide warns against.
    # +82 (2026-08-17): POST /api/registry/{sName}/reconcile — the
    # dashboard face of `vaibify reconcile`, restricted to the
    # non-destructive prove (held-hub core when this hub holds the
    # flock, crash-time transaction otherwise). Cohesive with the
    # quarantine-detail route beside it: the detail shows the records,
    # this clears them. Destructive exits stay CLI-only.
    # +33 (2026-08-17): _fnRequireValidProjectName on the create route —
    # a host sandbox may be named "AI Greenhouse" but a container may
    # not (the name becomes a Docker object). Cohesive with the sibling
    # create-time validators (_fnValidateCreateDirectory,
    # _fnRejectDuplicateProjectName) already in this module.
    # +188 (2026-08-17): POST /api/registry/{sName}/convert-to-container
    # — the host->container conversion route, its request model, and its
    # helpers (busy refusal, config rewrite, build hand-off). One more
    # registry lifecycle route, cohesive with create/claim/release/
    # reconcile already here; it reuses this module's own validators and
    # the create flow's container-field translation rather than
    # duplicating them, so a separate module would only scatter the
    # registry surface it belongs with. The +29 over the first estimate
    # is the conversion-aware duplicate check that skips the project
    # being converted (so an already-safe name may be kept).
    # +121 (2026-08-18): POST /api/registry/{sName}/promote-to-host-project
    # — the host twin of convert, its request model, and its helpers
    # (already-Project idempotency refusal, projectName-only config
    # rewrite, no-build result). One more registry lifecycle route,
    # cohesive with convert/create/claim/release beside it; it reuses this
    # module's own busy-refusal, name validator, and self-skipping
    # duplicate check rather than duplicating them, so a separate module
    # would only scatter the registry surface it belongs with.
    # +15 (2026-08-20, remediation R1): a successful release drains the
    # council controller's live drives for the released resource — no
    # deliberation may keep running against a project whose lease is
    # gone. Cohesive with the release route it extends.
    # +51 (2026-08-20): _fnReleaseCallerOwnedSession — the
    # convert/promote routes now release the CALLER'S OWN open session
    # through the lifecycle authority instead of refusing it, so a
    # sandbox can be promoted from inside the open project. One helper
    # shared by both conversion routes, cohesive with the busy-refusal
    # it sits beside.
    # +2 (2026-08-20): the create route maps templateManager's
    # FileExistsError (refusing to scaffold over an existing Project)
    # to a 409.
    # +59 (2026-08-20): _fnScaffoldEmptyWorkflowForPromotion — a
    # sandbox scaffolds no workflow, so promotion is the moment a
    # Project's first workflow file comes into being; without it the
    # post-promotion re-entry stranded the researcher on an empty
    # picker. Lives beside the promote route it serves.
    # +73 (2026-08-21): the project git-remote pair (read + set) and
    # the directory resolver they share. A project with no remote is
    # the ordinary state of a local directory, and the conversion
    # wizard says so at the moment the container becomes the only copy
    # not on the researcher's disk. It belongs with the other
    # project-scoped registry operations — it resolves a project the
    # same way convert and promote do, and splitting it out would
    # separate two small routes from the registry lookup and the
    # name validator they depend on.
    # +19 (2026-08-21): containerizing now creates the PROJECT too,
    # not just the container — a container IS a Project in vaibify's
    # model, and a conversion that made only the container left the
    # researcher at a Project hub offering nothing but "Blank
    # Project". The scaffold helper it shares with promotion was
    # generalized rather than duplicated.
    # +85 (2026-08-21): the dependency-scan route and the two helpers
    # that select which of the researcher's selected entries are
    # Python files, walking a chosen directory and proving each
    # resolved path stays inside the project. It sits with the other
    # project-scoped registry operations because it resolves a project
    # exactly as they do; the analysis itself is a separate module
    # (dependencyScan.py) precisely so this one only routes.
    # 2026-08-21 (on merge): as with pipelineServer above, this is the
    # merged file's real size. The council entry had carried ten lines
    # of slack since it was written; the merge is where that gets
    # returned rather than added to main's.
    # +5 (2026-09-04): Antigravity joins the existing agent-feature
    # request, settings, and wizard serialization tables. These are
    # rows in the registry surface's existing closed mapping, not a new
    # responsibility or a useful module seam.
    # +64 (2026-09-11): two request fields, the archive branch of the
    # convert route, its hand-off, and the pinned-environment route.
    # The POLICY behind them -- the runtime whitelist, the candidate
    # baseline, the image-source record -- was split out on arrival
    # into pinnedEnvironmentConversion.py, along the fault line
    # between the registry's HTTP surface and the pinned-image lane's
    # rules; what stays is the routing.
    # +16 (2026-09-13): the listing annotates each built project with
    # whether its clone pins an obtainable image, so the tile can
    # offer the switch to the author's image. The question itself
    # lives in pinnedEnvironmentConversion (one function, shared with
    # the verify's refusals); what stays here is the loop that asks it.
    # +9 (2026-09-13): permanent environment deletion arrived as its
    # OWN route module (environmentDeletionRoutes.py, split on the
    # buildRoutes seam) and its own mechanics module, so what landed
    # here is only the registration line and the sentences explaining
    # why the busy refusal now names the action it is refusing --
    # convert, promote or delete. A single hard-coded "convert" told a
    # researcher who asked to delete that they could not convert.
    # +3 (2026-09-13, same change): the self-release helper is no
    # longer named "ForConversion" -- deletion is its third caller and
    # needed it for the same reason, so a researcher can delete an
    # environment they had just looked inside instead of meeting the
    # "close it, then delete it" dead end only the command line could
    # finish. The three lines are that third case in its docstring.
    # +48 (2026-09-16): the busy check's journal axis waits, bounded,
    # for a record to settle instead of reading it once. Promotion
    # refused ITSELF without it: it releases the caller's own session
    # one line above the check, which ends the dashboard's in-flight
    # file-status poll -- a read that travels the arbitrary-exec path
    # and so is journaled like a mutation -- and the check then read
    # the journal in the gap before that record settled, answering
    # "reconcile it before you promote it" about a container that
    # needed no reconciling. Measured at 142ms and 154ms to settle,
    # failing two runs in three on Firefox. What landed here is the
    # wait and the paragraph explaining why it must be asynchronous:
    # the record belongs to an in-flight request on this same hub, so
    # a blocking sleep would hold the event loop and guarantee the
    # refusal it exists to prevent. It stays in this module because
    # the busy refusal is this module's responsibility; the journal
    # itself is only read.
    # +1 (2026-10-01): the registry removal declares its carrier mode.
    # 2329 -> 2332 (2026-10-01): the settings payload carries the image-trust answer.
    # 2332 -> 2334 (2026-10-01): adding a project names an unreadable registry
    # (409) instead of a 500.
    # 2334 -> 2335 (2026-10-01): one text open names its encoding.
    # 2335 -> 2336 (2026-10-01): the archive source is resolved before the session is released.
    # 2336 -> 2366 (2026-10-02): the wizard requests and the settings route carry the
    # x11Forwarding opt-in, refused beside networkIsolation (one helper, same module as
    # the agent auto-update helper it parallels).
    # +35 (2026-09-26): the Files page's read of which pinned files in
    # the researcher's own directory differ from the last commit. It
    # sits beside the wizard's other reads of that directory (the git
    # remote, the dependency scan), sharing their directory lookup and
    # agent-lane refusal; the restore itself runs in the container.
    # +12 (2026-09-27): the conversion records the Files page's choice
    # on the registry entry, so the first start that succeeds -- not
    # only the wizard's own -- copies it.
    # 2375 -> 2413 (2026-10-04): measured after merging the agent-free
    # environment archive branch into main; both sides' growth.
    # 2413 -> 2433 (2026-10-08): a settings save writes only the limits
    # that changed and answers each with its outcome; the planning and
    # the wording live in vaibify/config/resourceLimits.py, and only the
    # YAML writes stay here, beside the writer they use.
    # 2433 -> 2452 (2026-10-08): the read-only writable-layer preview
    # route, beside the other name-keyed container routes; the
    # measurement and its sentence live in writableLayerPreview and
    # vaibify/docker/writableLayerLoss.py.
    # 2452 -> 2457 (2026-10-08): the settings save answers with the
    # agent-memory advisory from vaibify/config/resourceAdequacy.py.
    # 2457 -> 2469 (2026-10-08): the settings save applies a saved limit
    # to the running container where that is safe; the route's carrier
    # declaration names the gateway call, and the planning, the update
    # and the re-inspection live in resourceLimitApplication.
    # 2469 -> 2476 (2026-10-09): saving neverSleep starts or stops the
    # session lane of a held, running container, beside the file write,
    # and the registry poll carries the remnant glyph's summary.
    # 2476 -> 2481 (2026-10-10): the neverSleep save takes the
    # per-container mutation lock, so it and a concurrent claim cannot
    # both spawn a session lane.
    # 2481 -> 2487 (2026-10-11): the conversion carries the wizard's
    # image-trust answer for the author's pin; the rule itself lives in
    # imageTrust and pinnedEnvironmentConversion, the route only routes.
    # 2487 -> 2528 (2026-10-14): "Convert and obtain" converts nothing
    # until the image is in hand; the route hands the wizard's answers
    # to conversionLifecycle, which owns the record, the worker and the
    # commit, and the way back lives in routes/conversionRoutes. What
    # stays here is the branch and the one helper that shapes its answer.
    # 2528 -> 2533 (2026-10-14): removing a project cancels its pending
    # containerization, the one automatic deletion a partial has.
    # 2533 -> 2544 (2026-10-14): that cancel runs BEFORE the entry goes,
    # so a commit in flight refuses the removal by name (409) instead of
    # losing its journal under a vanished entry.
    # 2544 -> 2584 (2026-10-28): the per-name lifecycle lock. Start,
    # stop, claim, un-register, create, convert and promote each hold
    # (or refuse on) the name's lock, and the bodies they wrap gained a
    # level of indentation; the routes stay where the operations are.
    # 2584 -> 2644 (2026-10-28): the environment rename route, whose
    # checks run in a fixed order before anything is written, and the
    # start refusal while a rename has not finished.
    # 2644 -> 2646 (2026-10-28): a containerization is refused while a
    # Quit holds the admission gate.
    # 2646 -> 2653 (2026-10-29): turning x11Forwarding off revokes the
    # running container's X authorization at once.
    # 2653 -> 2793 (2026-10-29): the network mode in the wizard and settings, the allow-host route and the YAML list append.
    # 2793 -> 2798 (2026-11-02): a creation request that names no mode gets the new-project mode, web (web network mode plan, A5).
    # 2798 -> 2800 (2026-11-03): every writer composes both network keys through projectConfig.fdictNetworkKeysForMode (follow-up-after-210 plan, A6, A8).
    # 2800 -> 2807 (2026-11-03): the Files to Copy listing describes each top-level link with what the seed's link contract will do (follow-up-after-210 plan, A7, A8).
    # 2807 -> 2840 (2026-11-04): the X11 refusal names a file with no mode (ruling D1 revised), and the settings, allow-host and creation routes record the reach approval for the file they wrote (ruling D2); merged with main, re-measured.
    # 2840 -> 2853 (2026-11-05): the listing attributes a held record bound to the caller's own browser session to the caller, so a tab's in-flight start is not "another session".
    # 2853 -> 2857 (2026-11-07): removing a registry entry removes the dashboard layout its name owned.
    # 2857 -> 2844 (2026-12-08): _fnAppendYamlListItem delegates to buildConfigPatch.flistAppendYamlListItems.
    "registryRoutes.py": 2844,
    # Grandfathered at 807 (2026-07-18): the catalog grows by design —
    # one block per new agent action (create-project in this lane;
    # project-context actions in the concurrent lane). It remains one
    # cohesive responsibility: the agent-action registry.
    # +33 (2026-07-18): the three Prompt Record actions and the
    # approve-first-capture exclusion (concurrent Replay lane).
    # +3 (2026-07-19): the supervision/configure exclusion — the
    # supervised party must not toggle its own supervision.
    # +22 (2026-07-19): the declare-personal-layer action (user-only
    # L2 consent moment) and the personal-layer/hash exclusion — the
    # host-file hash oracle must never be agent-invokable.
    # +49 (2026-07-25): fbAgentLanePermitsRoute — the server-side
    # enforcement point for bAgentSafe, which until now existed only as
    # client-side advice in vaibify-do. It belongs beside the data it
    # decides on; the catalog stays one cohesive responsibility.
    # +17 (2026-07-26): the reconcile-remote-state entry plus the
    # push-to-github description that now names it. One catalog
    # entry per researcher-invokable action is this module's whole
    # job; the growth is the job being done.
    # +1 (2026-07-29): the run-all / force-run-all descriptions now
    # state that disabled steps are skipped, correcting agent-facing
    # text alongside the Run All disabled-step fix.
    # +18 (2026-07-29): the ten hub control-plane routes added to
    # SET_INTENTIONALLY_EXCLUDED_PATHS so the agent lane refuses the
    # control plane. Governing every route is the catalog's whole job.
    # +5 (2026-07-30): the /api/bootstrap auth endpoint excluded from the
    # agent lane (A1). Same governance responsibility.
    # +5 (2026-08-01): the /api/transfer redemption endpoint excluded
    # from the agent lane (ORPHANED_SESSION slice 5, 'vaibify open').
    # Same governance responsibility.
    # +1 (2026-08-01): cancelling a start joins the container control
    # plane the in-container agent may never operate (slice 9).
    # +3 (2026-08-02): saQueryFields on the three actions whose routes
    # read a parameter from the query string, so a generated command
    # sends each field on the transport the route actually reads.
    # +4 (2026-08-08): the host-warning acknowledgement preference PUT
    # excluded from the agent lane. Same governance responsibility.
    # +4 (2026-08-08): the host exit from Supervised mode joins its
    # sibling in the exclusion list, with the reason they share.
    # +4 (2026-08-17): the reconcile route joins the control-plane
    # exclusion block with its rationale.
    # +6 (2026-08-17): the convert-to-container route joins the
    # control-plane exclusion block with its rationale — a compromised
    # agent must never re-register an environment under a new name.
    # +6 (2026-08-18): the promote-to-host-project route joins the
    # control-plane exclusion block with the same rationale — promotion
    # also re-registers an environment under a new name.
    # +3 (2026-08-18): the idle-timeout preference PUT excluded from the
    # agent lane — a compromised agent must not disable the idle reaper.
    # Same governance responsibility as the host-warning PUT above.
    # 2026-08-19: this branch and main each raised the entry for a
    # different exclusion, so the merge keeps BOTH justifications and
    # the figure is the merged file's real size. Taking either side's
    # number alone would have re-armed the ratchet below the module it
    # governs, which fails closed but for a reason nobody could read.
    # +14 (2026-08-19): the Agent Council's five human-only mutating
    # routes joined SET_INTENTIONALLY_EXCLUDED_PATHS with their
    # rationale — registering a new route module inherently touches the
    # exclusion set, and the alternative (splitting the catalog) is the
    # premature-abstraction failure the ratchet exists to prevent.
    # +9 (2026-08-20, remediation R6): the three exhausted-round exit
    # routes (grant-resolution-round / resolve-objections /
    # reject-candidate) joined the same human-only exclusion block.
    # +6 (2026-08-21): the seed's journal-kind rationale — it is
    # journalled as a file-write rather than a bespoke kind, because
    # the journal's allowlist is the set of kinds `vaibify reconcile`
    # knows how to settle, and that is worth stating where somebody
    # would otherwise add one.
    # +12 (2026-08-21): seed-workspace, the one action carrying content
    # from the researcher's own directory into a container. Its entry
    # is long because it is NOT agent-safe and the comment has to say
    # why — a catalog entry cannot express "reads host filesystem
    # state", so the handler refuses the agent lane as well.
    # +10 (2026-08-21): set-project-git-remote, on the same terms — it
    # rewrites the researcher's own git config, so it too is excluded
    # from the agent lane and its entry carries the reason.
    # +8 (2026-08-21): the dependency scan's exclusion entry. It reads
    # host source and writes nothing, so it is excluded from the agent
    # lane rather than advertised — an agent-invokable version would
    # be an import oracle over the researcher's own files. The comment
    # carries that reasoning because the exclusion set is where a
    # future reader will ask why this route is not offered.
    # 1044 -> 1056 (2026-08-25): the three ask-the-chairbot mutating
    # routes join the human-only exclusion set.
    # +13 (2026-08-24): report-l1-blockers. A second action name on the
    # level2/readiness path -- the established pattern there, which
    # report-l2-gaps already uses -- because the agent had no way to
    # ask what blocks Level 1 and answered from raw project.json
    # instead, twice inventing a rule that does not exist. The catalog
    # is a flat registry whose whole purpose is to be one list; a
    # split would give the agent two places to look.
    # +16 (2026-08-24): generate-tests-deterministic. The agent-safe
    # half of a dual-mode route: generate-tests can also reach an LLM,
    # so it stays user-only, which had left an inversion where an agent
    # hand-writing assertions was permitted and vaibify deriving them
    # from the researcher's own data was not.
    # +1 (2026-08-26): the resume route joins the human-only
    # exclusion set beside its sibling council actions.
    # +1 (2026-08-27): the retry route joins the human-only
    # exclusion set beside resume.
    # 2026-08-27 (on merge): the merged file's REAL line count again.
    # 1115 (2026-08-29, on merge): MEASURED across four changes that
    # all landed — the council pause action, main's two Zenodo record
    # actions, and the session-cap preference, which joins the idle
    # timeout in the intentionally-excluded set because an agent that
    # could set the cap to "never" would remove the bound on a
    # credential it shares a container with. Three branches each
    # recorded a different number (1110, 1092, 1087->1092) and none
    # describes the merged file.
    # +18 (2026-08-26): declare-zenodo-record /
    # remove-zenodo-record. Both agent-safe: declaring a record
    # cannot fake agreement (files still hash-match or not), and
    # removing one only weakens the claim.
    # +12 (2026-08-27): audit-determinism and get-host-log-tail
    # descriptions corrected. Both had promised the agent something
    # the backend does not do (prose rendering; raw log lines on the
    # agent lane), and a catalog entry is the only spec an agent
    # reads before calling.
    # +14 (2026-08-27): copy-image-dockerfile. The L3 Dockerfile row
    # was unreachable for every project — the image is built from
    # vaibify's own packaged Dockerfiles, which are not in the
    # researcher's repo — so the action composes the build chain into
    # one they can commit.
    # +16 (2026-08-28): scan-determinism. The scanner behind it
    # shipped with no caller anywhere in the GUI because it read HOST
    # paths, and a container project's scripts are not on the host.
    # +9 (2026-08-30): the open-time remote refresh is excluded
    # from the agent lane; eight of the nine lines say why, since
    # "the agent already has verify-remote" is the whole argument.
    # +6 (2026-08-30): declare-determinism now describes THREE
    # separately-answered questions and their pinned-value
    # coupling, because an agent relaying "declare determinism"
    # to a researcher has to know what is being asked.
    # 1172 (2026-09-02, on merge): MEASURED on the merged file. The
    # shadow branch recorded 1125 and main 1115 for changes that both
    # landed; neither number describes the file that now exists.
    # RAISED to 1202 (2026-09-05): two entries for the
    # environment archive, both bAgentSafe False. This module
    # is a catalog — it grows by one record per action by
    # construction, and a record carries its own rationale.
    # +8 on 2026-09-07: the reproduction job's two human-only routes and
    # their rationale joined SET_INTENTIONALLY_EXCLUDED_PATHS.
    # 1210 -> 1229 later the same day, and the shape is what the review
    # asked for: those two paths left the exclusion set and became
    # three REGISTERED entries (stage, run, discard) carrying
    # bAgentSafe False, so the gate refuses them by their own flag and
    # the catalog says what they are. Net +19 for three records and one
    # rationale, which is a catalog growing by construction.
    # +7 (2026-09-11): two excluded control-plane routes (acquire the
    # pinned image, switch to building) and their rationale.
    # +1 (2026-09-13): the third of that family, switching a built
    # project to the pinned image; same rationale, one more row.
    # +9 (2026-09-13): permanent environment deletion joins
    # SET_INTENTIONALLY_EXCLUDED_PATHS. One row and the rationale that
    # has to travel with it: an in-container agent must never delete
    # the environment it is running inside, so the exclusion and the
    # handler's own agent-lane refusal have to agree, and a reader
    # needs to be told that is deliberate rather than an omission.
    # +14 (2026-09-14): the environment-archive promotion, registered
    # bAgentSafe False. A catalog entry is a row in a list; this
    # module grows by exactly one row per new researcher action.
    # +63 (2026-09-14, second batch): the project-deposit promotion,
    # start-new-concept, and the four recovery actions -- six rows in
    # a list, all bAgentSafe False.
    # +11 (2026-09-15): merge-upstream, one row, bAgentSafe False --
    # it writes a merge commit into the researcher's history.
    # +5 (2026-09-21): session renewal joins the excluded set. An
    # agent that could restart the researcher's session clock could
    # keep a credential alive past the attention it exists to track.
    # +28 (2026-09-21): adopt-directory-as-project, one row plus the
    # comment recording why it is the one project-structure action
    # that is bAgentSafe True. The policy reversal is the part a
    # reader will want justified, so it is written beside the row.
    # +5 (2026-09-25): capture-prompt-record declares its bAutomatic
    # query field and says what it now captures -- only sessions
    # launched inside the project -- and that a first pass is slow, so
    # an agent reads a long wait as work rather than a dead hub.
    # +23 (2026-09-25): update-ai-model (user-only: renaming a
    # declaration rewrites provenance) and the viewer's two agent-safe
    # reads, list-prompt-record-sessions and read-prompt-record-session.
    # 1395 -> 1409 (2026-09-29): the council credential consent, cancel and withdraw
    # routes join the human-only exclusions, with the reason.
    # 1409 -> 1413 (2026-09-29): the snapshot-scope choice joins the human-only
    # exclusions beside the credential consent routes.
    # 1413 -> 1419 (2026-09-30): update-step's description names the
    # fields the agent lane may write.
    # 1419 -> 1425 (2026-10-01): the image-trust answer route is user-only, with its reason.
    # +19 (2026-09-26): list-committed-file-differences (agent-safe
    # read) and restore-committed-files (user-only: it discards the
    # container's changes to the files it restores).
    # +5 (2026-09-28): deposit-environment-archive documents its
    # required sChoice argument.
    # +10 (2026-09-29): stop-environment-archive-deposit (user-only,
    # like the deposit it stops).
    # +11 (2026-09-29): publish-where-the-zenodo-record-is (user-only:
    # it decides where a permanent DOI is minted).
    # 1440 -> 1462 (2026-10-04): measured after merging the agent-free
    # environment archive branch into main; both sides' growth.
    # 1462 -> 1475 (2026-10-06): the streamed upload's catalog entry,
    # declared not agent-safe, with the reason beside it.
    # 1475 -> 1499 (2026-10-08): the AI Declaration's file-state read
    # and attach action; the catalog is one cohesive list of entries.
    # 1499 -> 1506 (2026-10-08): the remnant panel's two writes join the
    # intentional exclusions, with why an agent must never make them.
    # 1506 -> 1519 (2026-10-08): the pending containerization's three
    # decisions and the way back to host mode join the intentional
    # exclusions, with why an agent must never make them.
    # 1519 -> 1525 (2026-10-14): the reproduction retry's catalog entry,
    # human-only like its run and discard siblings.
    # 1525 -> 1540 (2026-10-19): the dependency rescan (agent-safe) and
    # the researcher-only dismissal of a scan-found dependency.
    # 1540 -> 1544 (2026-10-24): create-step and insert-step say that
    # bPlotOnly defaults off and that bNoInputData is accepted.
    # 1544 -> 1548 (2026-10-24): the setup wizard's step route is excluded from the agent catalog, with why.
    # 1548 -> 1553 (2026-10-27): run-all says it runs every step's
    # tests, and the L2/L3 readiness descriptions name their criteria.
    # 1553 -> 1557 (2026-10-28): the environment rename is excluded from
    # the agent catalog, with why.
    # 1557 -> 1568 (2026-10-28): the researcher-only rename-project entry.
    # 1568 -> 1572 (2026-10-28): Quit is excluded from the agent lane.
    # 1553 -> 1562 (2026-10-29): confirm-remote-binding, researcher-only.
    # 1562 -> 1580 (2026-10-29): the two researcher-only decisions about
    # Zenodo tokens moved out of the container.
    # 1572 + 1580 -> 1599 (2026-10-29): the two
    # lines of work above, merged.
    # 1599 -> 1603 (2026-10-29): allow-network-host is excluded from the agent lane, with why.
    # 1603 -> 1608 (2026-10-31): archive-zenodo-completion, the user-only retry for a PROOF completion version (proof-receipt plan, A11).
    # 1608 -> 1619 (2026-11-02): decide-token-rotation, the user-only answer to the token rotation notice (binding-and-rotation plan, A2, A5).
    # 1619 -> 1627 (2026-11-03): set-aside-binding-record, the user-only way out of an unreadable binding record (follow-up-after-210 plan, A3, A8).
    # 1627 -> 1633 (2026-11-04): the reach-approval route is researcher-only, with its reason; merged with main, re-measured.
    # 1633 -> 1644 (2026-11-07): the saved dashboard layout's routes are researcher-only, reads included, with why.
    # 1644 -> 1649 (2026-11-25): the expiry-warning report is excluded from the agent lane, with why.
    # 1649 -> 1651 (2026-12-03): restoring an environment's name in vaibify.yml is excluded from the agent lane, with why.
    # 1651 -> 1654 (2026-12-08): the build-config patch route is excluded from the agent lane, with why (merged with main, re-measured).
    # 1654 -> 1656 (2026-12-09): switch-to-rebuilt-image is excluded from the agent lane (rebuild-and-tools-tier plan, A1); merged with main, re-measured.
    # 1656 -> 1658 (2026-12-09): update-tools is excluded from the agent lane (rebuild-and-tools-tier plan, A1).
    # 1658 -> 1668 (2026-12-23): delete-unused-test-files, the user-only delete of test files no command names, with why.
    # 1668 -> 1686 (2026-12-27): declare- and withdraw-test-category-not-applicable, the user-only way to answer a test category with a stated reason, with why the agent lane may not.
    # 1686 -> 1696 (2026-12-27): move-test-command-into-category, the agent-safe move of a test command the step already holds into the category its file is named for.
    "actionCatalog.py": 1696,
    # +105 (2026-07-26): reconcile-remote-state — the one action that
    # repairs the dashboard after a push vaibify did not make (an
    # agent or a terminal 'git push'). It is fetch + verify-cache
    # refresh + sync-status bookkeeping + epoch bump, and every one
    # of those parts already lives here: the fetch cache, the fetch
    # runner, and the remote-heads view are this module's, and a
    # sibling route module may not import them. Same cohesive
    # responsibility — reconciling the dashboard with origin — not a
    # second concern.
    # +199 (2026-08-05): carrier plumbing for all six mutating routes
    # (phase 2, under the 2026-08-05 ruling above). The whole rise is
    # the shape the carrier forces: each handler's `await
    # asyncio.to_thread(...)` chain becomes a SYNCHRONOUS worker
    # function -- mode (b) runs workers in a thread and a coroutine
    # would be refused -- so every route grows a named worker plus the
    # docstring saying which commands share its held drain and why. The
    # module's responsibility is unchanged; only the call shape is.
    # −7 (2026-08-05): the settle-then-raise ordering lifted into
    # routeContext.fgenericRunWorkerUnderTheDrain on its fourth caller. Both
    # this module and repoRoutes are now fully migrated, so their
    # entries are ratcheted back down to what they actually measure
    # rather than left holding the migration's headroom.
    # +31 (2026-08-08): the badge refresh migrated too (host mode wave
    # 3), and it is this panel's first AUTOMATIC read. The lines are
    # the serialized collector that replaced the `asyncio.gather`, the
    # typed paused payload, and the two docstrings stating why the
    # probes are no longer concurrent and why a paused answer carries
    # no badge map. Same responsibility, same panel.
    # +27 (2026-08-10): the fetch route asks whether an origin exists
    # before running `git fetch --no-tags origin`. That command NAMES
    # the remote, so a repository with none exits 128 and the route
    # answered 502 on every workflow open -- the ordinary state of a
    # brand-new project, and the near-universal state of a host one.
    # Pre-existing and mode-independent; the first journey that ever
    # opened a workflow in a remote-less repository is what surfaced it.
    # 1095 -> 1120: the badge refresh now asks which tracked files are
    # actually on disk, because `git status --porcelain` reports
    # nothing about a file it has nothing to say about and the GitHub
    # badge was reading that silence as "in sync with remote". The
    # probe is its own named function beside the collector rather than
    # a fifth line inside it -- the reason it costs a round trip is
    # the whole point and belongs where a reader will find it.
    # +21 (2026-08-25): _fdictLoadCachedGithubStatus. The GitHub
    # badge became a real comparison against the published copy
    # rather than a reading of local porcelain, so the badge snapshot
    # now carries the same cached verify the Level 2 cells read. It is
    # a named function beside the collector, matching the arXiv loader
    # directly above it -- the two answer the same question for two
    # remotes and a reader who finds one expects the other.
    # +125 (2026-09-15): reconciling a DIVERGED branch. A refusal
    # builder, a preview helper, one route, its check-then-act worker
    # and its fail-raiser -- the same five pieces the fast-forward
    # above it is made of, for the case the fast-forward cannot
    # handle. Not split out: this module owns every project-repo git
    # endpoint, and a sibling module holding one endpoint of the same
    # concern would put "which file is the pull in?" between a reader
    # and the answer. The judgement-free half (preview classification,
    # the merge command) already lives in containerGit.
    # +11 (2026-09-24): the fetch throttle is keyed by the project's
    # repository as well as the container.
    "routes/gitRoutes.py": 1277,
    # NEW at 811 (2026-08-21): the workspace seed, which carries chosen
    # content from the researcher's own directory into a container's
    # volume. Justified here rather than split: this module's
    # responsibility is already moving files ACROSS the host/container
    # boundary in both directions -- the pull route sends them the
    # other way -- and a module holding one route would separate the
    # seed from the containment helpers and denylist it shares with
    # its neighbours. The added lines are the route, the two host-side
    # validators (registry lookup and per-path containment), and the
    # carrier commit.
    # +23 (2026-08-21): the always-seeded infrastructure list (.git and
    # .vaibify) and its helper. The Project file is written into
    # .vaibify DURING the conversion, i.e. after the researcher chose
    # from a list that could not have offered it, so the selection
    # alone cannot carry it.
    # +1 (2026-09-30): the refusal re-raise import.
    # 841 -> 853 (2026-10-01): upload and save pass the project root and
    # denylist to the confined write and answer a refusal with 403.
    # 853 -> 915 (2026-10-01): the capped, path-free pull and the RFC 6266
    # download header belong beside the routes that use them.
    # +59 (2026-09-26): the seed can start the container from the
    # committed versions of the pinned files that differ, among the
    # entries copied. It must run inside the seed's own admission,
    # after the copy lands and before anyone else can see the tree.
    # +33 (2026-09-27): the seed applies the conversion's recorded
    # choice when asked for the pending copy, and clears it once the
    # copy lands -- one seed route for the wizard and every retry.
    # 932 -> 1009 (2026-10-04): measured after merging the agent-free
    # environment archive branch into main; both sides' growth.
    "routes/fileRoutes.py": 1009,
    # NEW at 824 (2026-08-05): repoRoutes.py crossed the cap when the
    # two Repos-panel pushes were migrated onto carrier mode (b)
    # (migration plan phase 2). The added lines are one worker, one
    # carrier invocation, one shared post-push tail extracted from the
    # two handlers that had it duplicated, and the function that names
    # a push for the journal and the busy refusal without naming its
    # credential. All of it is the Repos panel acting on a repository
    # it already owns — the same cohesive responsibility, not a second
    # concern arriving. There is no seam to split on: the push helpers
    # thread the panel's own sidecar and remote through, and a
    # sibling route module may not import them.
    # −38 (2026-08-05): the lifted drain wrapper, as above.
    # +12 (2026-08-10): the status route declares `typed-read` and
    # threads the project root into the repository-status batch. The
    # comment carries most of it: this route is a five-second poll, and
    # the reason it may declare a mode with no carrier is that every
    # container primitive it reaches is now a declared read.
    # +19 (2026-08-12): _fsRepositoryPathFor, the one derivation of
    # where a repository lives for THIS resource. The panel composed
    # "/workspace/" + name in five places, so Init answered 500
    # "mkdir: /workspace: Read-only file system" on a host project
    # and the 500 quarantined it.
    # +32 (2026-08-14): the active workflow's project repo unions into
    # the tracked list at status assembly, alongside the build-time
    # union the manager already does — a hand-cloned or wizard-born
    # project repo is in neither the sidecar nor container.conf, so
    # the panel greeted the one repository the workflow lives in with
    # the track-or-ignore prompt. Same cohesive responsibility; the
    # only new code is naming the repo and reusing the shared merge.
    # 849 -> 890 (2026-10-27): a Repos-panel push of the project repo
    # records where it landed, as the GitHub sync push does.
    # 890 -> 899 (2026-10-27): a Repos-panel push is logged as the
    # GitHub sync push is.
    # 899 -> 865 (2026-10-27, review): the Repos panel records no
    # GitHub binding after all, since it runs no token-owner check.
    "routes/repoRoutes.py": 865,
    # NEW at 808 (2026-08-05): stepRoutes.py crossed the cap by 8 lines
    # when its last three routes were migrated (phase 2, under the
    # 2026-08-05 ruling above). Two of the three could not stay inline:
    # mode (b) runs its worker in a thread, so the rename cascade and
    # the alignment batch each became a named synchronous worker where
    # the handler used to `await asyncio.to_thread(...)`. The added
    # lines are those two workers, the update-step worker, and the
    # docstrings recording which failures are carried back and which
    # poison -- a judgement read out of stepRename's source that a
    # reader must not have to re-derive. Same cohesive responsibility:
    # step CRUD, in the module that owns it.
    # +12 (2026-08-13, slice 3): step-writing responses carry the
    # post-save exact-source fingerprint, which the client adopts as
    # its acknowledged value so its own edit never trips the dispatch
    # freshness gate.
    # +42 (2026-08-24): the test-category destructive guard. dictTests
    # is assigned wholesale by fnUpdateStep, so an agent declaring one
    # category silently erases the others -- and the loss reads as a
    # PASS, because the aggregators treat a missing category as absent
    # and the derivation marks the vanished axis "unnecessary", which
    # counts green. It sits beside the two guards that already answer
    # "what may an update-step request destroy", because that is one
    # question: a separate module would invite a second, drifting
    # notion of which step edits are destructive, which is the bug
    # class these guards exist to close.
    # +2 (2026-09-15): the host-mode fact again, at this module's one
    # fiProofLevel call.
    # +2 (2026-09-24): rename and align refuse only while THIS
    # project runs; another project's run does not touch its steps.
    # 866 -> 959 (2026-09-30): the update-step agent allowlist and the
    # server-side sign-off timestamp, dated by the container's clock.
    # 959 -> 984 (2026-10-08): the sign-off records what an AI
    # Declaration covers (the rules live in declarationFreshness; this
    # is the route's refusal when the files cannot be read).
    # 984 -> 1035 (2026-10-15): the sign-off records the bytes of every
    # declared plot, refuses (409) when one cannot be read, and carries
    # the stored baseline through every other update; the route's
    # mode-(b) drain is where the capture must run.
    # 1035 -> 1044 (2026-10-24): rename and directory alignment save
    # inside their own workers, so they announce an agent's change
    # after the worker returns, as fdictCommitWorkflowSave does.
    # 1044 -> 1076 (2026-10-27): the step save logs where its time
    # goes, phase by phase, so a slow sign-off is measured.
    # 1076 -> 1077 (2026-12-14): a plot-less step's sign-off records its data files.
    # 1077 -> 1081 (2026-12-18): a sign-off records its scripts' bytes and every other update carries the stored record forward.
    # 1081 -> 1085 (2026-12-27): update-step refuses a dictTests category that is not a declaration (400) before the save; the fingerprint check moved to routeContext.
    "routes/stepRoutes.py": 1085,
    # NEW at 962 (2026-08-05): replayRoutes.py crossed the cap when its
    # five remaining routes were migrated (phase 2, under the
    # 2026-08-05 ruling above). Three of the five are probe-then-write
    # sequences whose probe is the GUARD -- "create the context only if
    # it is absent", "import only if absent or bOverwrite" -- so each
    # became a named worker holding one drain across both halves, plus
    # the docstring recording which refusals are carried and which
    # poison. The context write also needed its own mode-(a) commit:
    # it writes .vaibify/AGENTS.md, not project.json, so it could not
    # reuse fdictCommitWorkflowSave's record without handing the journal
    # probe a hash belonging to a different file. Same cohesive
    # responsibility: the Replay axis, in the module that owns it.
    # +1 (2026-08-08): the file-write payload's Docker-id stamp
    # became mode-aware for host mode (one import line); the
    # payload site itself swapped line for line.
    # +86 (2026-08-08): the two halves of the Supervised honesty gate
    # (host mode decision 3). Entering Supervised mode is refused for a
    # host project, and the ONE mutation such a workflow is permitted
    # -- the recorded exit -- lives here beside the setting it undoes.
    # The flag is permanent and the event log hash-chained, so both
    # halves have to exist together: a refusal with no way out would
    # strand a workflow, and a way out with no refusal would let the
    # log keep claiming attribution it cannot support.
    # +58 (2026-09-25): the Prompt Record capture split into list /
    # sanitize / land. Holding the drain through the whole-file
    # sanitize wedged every write route on a container while an agent
    # was active; the two short drain phases, the unlocked phase
    # between them, and the automatic poll's stand-down behind a
    # running capture are one route's orchestration, in the module
    # that owns the Replay axis.
    # +105 (2026-09-25): the capture pass became a task of its own, one
    # per container, that a request waits on for at most 45 s before
    # answering bStillRunning -- an agent's client gave up at 60 s and
    # reported a working hub as unreachable. The registry, the start,
    # the bounded wait and the status route's in-flight report are the
    # same route's orchestration; each helper has one caller, so a
    # separate module would be a seam in name only.
    # +63 (2026-09-25): edit a declared AI model in place. Declaring a
    # corrected model id used to add a second entry beside the wrong
    # one; the route beside declare and remove is where it belongs.
    # 1275 -> 1281 (2026-12-07): the Prompt Record reads the session env
    # as its owner, fails closed on an unreadable one, and skips it for a
    # host project, so the agent token is redacted again.
    "routes/replayRoutes.py": 1281,
    # NEW at 923 (2026-08-06): reproducibilityRoutes.py crossed the cap
    # when its eight remaining routes were migrated (phase 2, under the
    # 2026-08-05 ruling above and its 2026-08-06 clarification about a
    # first entry). Three of the eight are one-line saves that gained
    # only a requestHttp and a fdictCommitWorkflowSave; the +182 is almost
    # entirely the other four, each of which needed a SYNCHRONOUS twin
    # because a mode-(b) worker runs in a thread and cannot await the
    # to_thread hop these chains used to make -- and, for the envelope
    # and the reproduce-script, a worker spanning work that used to sit
    # on BOTH sides of that hop, because the readiness re-read and the
    # manifest re-pin reach the container exactly as the generation
    # does. Same cohesive responsibility throughout: the AICS Level 3
    # readiness and attestation surface, in the module that owns it.
    # +82 (2026-08-06): the L3 verify, this module's last awaiting
    # route and the migration's first mode-(c) durable launch. The rise
    # is the readiness gate and the digest snapshot joining ONE
    # mode-(b) drain -- they must agree, or the attestation is keyed to
    # a digest from a tree the readiness check never saw -- plus the
    # durable launch itself, which replaces a bare asyncio.create_task
    # that no authority outside this module could see. **No route in
    # this module is awaiting any longer.**
    # +3 (2026-08-27): dictTierResults joins the envelope response,
    # so an isolated tier failure is distinguishable from a no-op.
    # +117 (2026-08-27): the copy-image-dockerfile route. Same
    # write-then-repin shape as the reproduce-script route beside it
    # (one carrier, because the manifest re-pin is what makes the file
    # count to the L3 check). The composition and the host-side
    # gathering deliberately live in reproducibility/ rather than
    # here: this module owns routing, and the logic is testable
    # without HTTP where it sits. The write goes through the repo
    # adapter rather than a direct connection call, which keeps the
    # mutation-capable reach outside the gateways from growing.
    # +44 (2026-08-28): the determinism scan route. Read-only, and
    # it carries its own scope caveat in the response so a caller
    # cannot report "clean" as "deterministic".
    # +6 (2026-08-28): prose only. The verify route now drives the
    # SHADOW rerun lane, and the docstring on _fdictRunReproductionSync
    # says which of its two repo adapters is the image PIN and which is
    # the comparison root — the distinction the whole lane turns on, and
    # the one a future reader is most likely to collapse. Trimming it to
    # satisfy a line ratchet would trade the warning for the number.
    # +36 (2026-08-30): the L3 readiness refusal NAMES the failing
    # verifiers instead of pointing at a tab. Most of the addition
    # is the label table and the docstring recording why: the one
    # failing check was determinism, on a row the dashboard was
    # painting green, and the message connected neither to the
    # other. A researcher met it and could not act on it.
    # +32 (2026-08-30): the declare route accepts and VALIDATES
    # the three answer keys. Validated rather than trusted: a
    # typo would record an answer the gate never recognizes,
    # leaving the row red with the form insisting it was filled.
    # +10 (2026-08-30): the determinism scan reports the maths
    # library alongside the anti-pattern findings, because a scan
    # that answered a different question read as "nothing to see".
    # +N (2026-08-30): a durable task RECORDS what it is, so a busy
    # refusal names the live work instead of saying "a durable task
    # is already live" -- which a researcher could not tell from
    # "something is stuck". Every launch site passes its own name.
    # +36 net (2026-08-31): a finished verification now has THREE
    # outcomes, not two. A rerun refused before any step executed
    # reached no verdict, so it is remembered in-process and reported,
    # never written as a failed attestation -- an attestation is a
    # scientific claim keyed to a manifest digest, and one saying a
    # project failed to reproduce sat on a researcher's disk because
    # the two were conflated. Both in-process registries then moved
    # OUT, to vaibify/gui/verificationProgress.py, because the
    # pipeline poll needs to know a verification is live and a route
    # module may not import a sibling route module.
    # +98 (2026-09-01): the verify refuses an image older than the
    # project's own dependency declaration, before spending a rerun on
    # it. The route is where the two halves meet -- vaibify.yml is a
    # HOST file the gates cannot see, and the mirror is repo-relative
    # -- so the comparison is composed here rather than threaded
    # through fdictL3ReadinessGaps's twenty-two call sites.
    # +76 (2026-09-01): external-review fixes -- the package check
    # resolves the Docker id to the registry name, the attestation
    # prefers the digests the shadow actually used, a shadow not
    # proven destroyed is recorded and shipped to the PROOF tab, and
    # the declaration-mismatch refusal names a remedy per direction
    # (a researcher rebuilt twice chasing the shared one).
    # +64 (2026-09-01, second batch): the Dockerfile-provenance
    # assessment (recipe fingerprint vs pinned image's build label)
    # joins the package check as a verify precondition, computed here
    # because it reads host docker state the levelGates verifiers
    # (repo-only) cannot.
    # RAISED to 1568 (2026-09-05): the attestation now records
    # the environment-archive re-check beside its other
    # verdicts. The archive's own routes are NOT here — they
    # were split into environmentArchiveRoutes.py, because a
    # deposit lane with a credential crossing, a durable task
    # and a progress record changes for different reasons than
    # the readiness verifiers.
    # +20 (2026-09-05, review): the re-check re-saves the pinned
    # image, minutes for a multi-gigabyte one, and it ran ON the
    # event loop at the end of every verify. It now runs in the
    # worker's thread, which is one helper and its reason.
    # +30 (2026-09-05): the envelope regeneration reads the manifest on
    # BOTH sides of the write so it can say what it changed. It rewrites
    # MANIFEST.sha256 in place -- the record of a scientific result --
    # and reported only the readiness gaps left behind, so a researcher
    # learned which pinned hashes moved from a git diff or not at all.
    # The comparison itself lives in manifestWriter beside the parser;
    # what is here is the before/after reading, which belongs to the
    # handler that performs the write between them.
    # 2026-09-08: +66 for committing the attestation the L3
    # verification writes. Same responsibility (this module owns
    # the verification lane end to end) and the commit belongs
    # beside the write it follows, so there is no seam to split
    # on; the candidate one is the whole lane moving out of
    # routes/, which is a larger decision than this change.
    # 2026-09-11: +166 for two things the verification lane now
    # decides at write time -- WHICH record it writes (the author's
    # attestation, or a reproduction record on a clone whose
    # attestation was committed by another identity, asked of git
    # before the copy so the confirm dialog can say so), and the
    # obtained-image facts it threads into the rerun (the origin
    # record for the shadow, the deposit re-check's vacuity, the
    # regenerate refusal). Every addition sits on the same lane
    # between the readiness gate and the commit; the seam is still
    # the one named above, and it is now the next change's job.
    # 2026-09-12: +34 for the ownership question moving AHEAD of the
    # rerun (a git that cannot answer refuses before any step runs
    # rather than after a run whose outcome could not be written)
    # and the readiness poll answering UNDETERMINED by name. Same
    # lane, same seam as above.
    # +44 (2026-09-13): the two container-fact refusals (package
    # mismatch, Dockerfile provenance) name the SWITCH to the author's
    # pinned image when the image was built while the clone pins an
    # obtainable one, and the readiness poll carries the two facts
    # that decide it. The facts are answered by
    # pinnedEnvironmentConversion; what grew here is the refusal's
    # branch and a one-call lookup. Same lane, same seam.
    # +67 (2026-09-13): Regenerate refuses to replace a manifest
    # another identity committed unless consented (a request model,
    # the refusal with its named action, and the re-pin after
    # reproduce.sh skipping a foreign manifest). The ownership
    # question is reproductionRecord's; what grew here is the HTTP
    # shape of the refusal and the consent it carries.
    # +71 (2026-09-15): asking whether the container satisfies
    # requirements.lock, where it costs one exec rather than a
    # container launch. The question the SHADOW already asked when it
    # refused a rerun -- this module is where the readiness pre-flight
    # lives, so it is where the cheap copy of that question belongs;
    # the diff itself is shared, in lockSatisfaction.py.
    # +81 (2026-09-15): the readiness route made real. The handler
    # execs twice and had no carrier at all, so it gained one
    # mode-(b) worker spanning both probes, and the payload assembly
    # split out of the handler beside it -- three functions where
    # there was one, each with the docstring that says what the other
    # two must not do. The rest is the two-field split: the honest
    # three-state MEASUREMENT of the running container, and the
    # policy boolean computed from it plus image currency. Still one
    # responsibility -- this module is the PROOF tab's L3 surface --
    # and the added lines are the reasons, not new concerns.
    # +36 the same day: the probe must not QUEUE. The dashboard fires
    # this GET on every project open, and a plain mode-(b) wait spends
    # an unpredictable amount of a request nobody made -- measured, it
    # delayed the remote badge refresh past ten seconds. The lines are
    # the paused branch and the paragraph explaining why paused is a
    # result rather than an error.
    # +68 the same day, after review: the verification POST did not
    # enforce the lock policy at all -- it lived only in the browser
    # pre-flight, which proceeds deliberately when its readiness GET
    # fails and which the agent lane never runs. The lines are the
    # measurement under the verify route's own drain, the shared
    # refusal sentence, and the paragraphs saying why a precondition
    # that reads a cache which may be cold is not a precondition.
    # NEW at 2303 (2026-09-16): per-phase timing on the readiness
    # route plus the snapshot it now evaluates its gates against. The
    # dashboard holds the Project block's first paint until this
    # request answers, so its latency is the researcher's waiting
    # time, and the phase breakdown is what named the ten seconds as
    # gate evaluation rather than the exec everyone assumed.
    #
    # The generic half was NOT kept here: fcontextTimeOnePhase moved
    # to routeContext, where the other cross-route request helpers
    # live, because timing a phase is nobody's business in
    # particular. What is left is this route's own phases. The module
    # is still genuinely large and a split along the
    # readiness/attestation/archive seam is the conversation this
    # entry keeps forcing -- it has now been deferred twice.
    # RAISED to 2322 (2026-09-16): the readiness handler takes the
    # repository snapshot as a declared read BEFORE the pausable
    # probe, and the timing line now states whether the probe RAN or
    # PAUSED and who held the carrier. Same readiness concern; the
    # third deferral of the seam split above.
    # +22 (2026-09-24): verification records and the lock verdict are
    # read and written for the project they describe, and a refusal
    # names the project whose verification holds the container.
    # 2344 -> 2350 (2026-09-30): the attestation carries the pinned-input
    # split and the pre-run deletions; the copied Dockerfile composes
    # overlays for the resolved container name.
    # 2350 -> 2368 (2026-10-12): the commit and persist warnings name
    # the record they failed on -- a reader's lane writes a
    # reproduction record and was told an "L3 attestation" failed. Log
    # wording for this module's own write; no new concern.
    # 2368 -> 2373 (2026-10-12): a reader's reproduction record is
    # never staged or committed (ruled that day); the guard sits in
    # the one function that commits a verification's files.
    # -> 2376 the same day: the attestation payload carries how the
    # last verification ENDED (dictLastSettled), the one read the
    # dashboard makes after watching a run go quiet, and the toast
    # names THIS attempt's dated manifest for author and reader alike.
    # -> 2384 the same day: the launch mints an attempt id and returns
    # it, so the tab that clicked reports an attempt that settled
    # before any poll saw it running, and never an earlier one's.
    # -> 2388 (2026-10-13): the worker puts the record kind it settles
    # before any step runs on the live status, for the same row.
    # 2388 -> 2390 (2026-10-17): the attestation payload carries the
    # server's judgement of which records are previous checks, so the
    # PROOF tab labels them without deciding what counts as one.
    # 2390 -> 2394 (2026-10-17): the declare route records the one
    # answer beside the newest execution profile it names.
    # 2394 -> 2400 (2026-10-24): the declared-vs-image check expects
    # the analysis stack every image carries.
    # 2400 -> 2404 (2026-10-27): the image-origin facts are named as
    # facts, not readiness gaps.
    # 2404 -> 2406 (2026-10-28): the exec lane import, and the
    # researcher-command declaration on the exec that runs the
    # researcher's own program (execLane holds the rule).
    "routes/reproducibilityRoutes.py": 2406,
    # NEW at 946 (2026-08-03): routeScope.py crossed the cap when the
    # carrier-mode declaration joined it (migration plan phase 1c). 130
    # of the ~145 added lines are ONE data record,
    # SET_ROUTES_AWAITING_CARRIER_MODE, and it is deliberately here
    # rather than in a module of its own for two reasons. It is read by
    # exactly one function, _fbServeOnAmbientAdmission, whose branch a
    # reader must understand together with the record — moving it away
    # costs the hop and buys nothing. And it is TEMPORARY by
    # construction: R6 makes it shrink by one on every phase-2
    # migration, and phase 4 deletes it together with the ambient
    # branch, at which point this entry goes with it. Creating a module
    # in order to delete it is churn, not a seam.
    # +6 (2026-08-18): the promote-to-host-project control-plane scope
    # entry (browser-hub) beside the convert route's, with its rationale.
    # +1 (2026-08-19, on merge): main's idle-timeout preference PUT takes
    # a browser-hub control-plane scope, one line in the same table. This
    # entry auto-merged, so nothing asked about the sum -- both sides
    # grew the module and only the module-size ratchet noticed. It is one
    # more row in DICT_CONTROL_PLANE_SCOPES, which is the table's whole
    # job, so the seam has not moved.
    # +4 (2026-08-19): the Agent Council's four container-read GET routes
    # joined SET_CONTAINER_READ_ROUTES — the frozen ratchet REQUIRES every
    # owned-container GET to be listed there, so a new read module cannot
    # avoid the four rows; the table is the module's job, not a new seam.
    # +7 (2026-08-21): the git-remote route's authorization-scope entry
    # and the reason it is browser-hub rather than container-scoped —
    # it writes the researcher's own repository and opens no container.
    # The scope table is the default-deny gate's data, so an entry
    # growing it is the table doing its job, not a module accreting a
    # second concern.
    # +9 (2026-08-21): the dependency scan's scope entry and the note
    # that it writes nothing — a POST only because its input is a
    # list, still gated because it reads the researcher's own files.
    # +1 (2026-08-22): the council's per-directory snapshot pre-flight
    # joins the container-read allowlist. One line of table data.
    # 974 -> 980 (2026-08-25): the ask-the-chairbot transcript read
    # joins the frozen container-read allowlist, with the reason it
    # counts as an owned-container read beside it.
    # +1 (2026-08-26): the plan.md read joins the frozen
    # container-read allowlist.
    # 985 (2026-08-29, on merge): MEASURED. The council's plan.md
    # container-read entry, main's declared-Zenodo-records listing, and
    # the session-cap preference route's scope row are all in the
    # merged allowlist.
    # +3 (2026-08-26): the declared-Zenodo-records listing GET
    # acknowledged in SET_CONTAINER_READ_ROUTES.
    # +3 (2026-08-28): the determinism scan joins the container-read
    # allowlist, which is a frozen ratchet that must be edited
    # explicitly to acknowledge a new owned-container read.
    # 988 (2026-09-02, on merge): MEASURED on the merged file. The
    # shadow branch recorded 975 and main 985 for changes that both
    # landed; neither number describes the file that now exists.
    # +8 on 2026-09-07: the reproduction job's two browser-hub scopes
    # and their rationale joined DICT_CONTROL_PLANE_SCOPES.
    # +1 later the same day: the discard route's scope. One line per
    # route in a map of routes.
    # +5 (2026-09-11): the acquire-image and switch-to-building scopes.
    # RAISED to 1007 (2026-09-12): one more SET_CONTAINER_READ_ROUTES
    # entry, for Admin > Environment Info, plus the sentences saying
    # why that route is an owned-container read. The module grew by a
    # row in a registry whose whole purpose is to hold rows; that is
    # the responsibility it already has, not a second one, so there is
    # no seam to split along. Worth stating because the tempting way
    # past this ratchet is to shorten the comment until the number
    # fits, which keeps the count honest and makes the file worse.
    # +2 (2026-09-13): one control-plane scope row for switching a
    # built project to the author's pinned image, beside its two
    # siblings.
    # +9 (2026-09-13): the delete-environment scope row, and why it is
    # container-lifecycle rather than lease-enforced: a container
    # nobody can claim is a common reason to want the environment
    # gone, so a scope that demanded the lease would lock the
    # researcher out of the remedy. Another row in a map of rows.
    # +6 (2026-09-14): the promotion-recovery read joins the frozen
    # container-read allowlist, with the reason it is a read.
    # +6 (2026-09-21): session renewal is browser-hub scoped, with the
    # reason it must NOT be container-scoped -- a session on the picker
    # or in a Blank Project is under the same cap, and a container
    # scope would leave exactly those researchers unable to answer the
    # warning they were shown.
    # 1030 -> 1046 (2026-09-22), MEASURED on the file: the lease may
    # be presented in the query string on the download path, because a
    # browser download is an anchor click that carries no headers and
    # can be given none -- without it the route answered 403 for a
    # lease the researcher held, and "Download to this computer" could
    # not work in any browser. The growth is the carve-out plus the
    # reasoning for it, which a security accommodation has to carry.
    # It stays in this module because this is where a lease is read;
    # the path segment itself is browserSession's, so the credential
    # and lease carve-outs cannot drift apart.
    # +8 (2026-09-25): the Prompt Record viewer's two GETs acknowledged
    # as container reads, with why they are reads.
    # 1054 -> 1060 (2026-09-29): the council credential panel and test-progress reads
    # join the container-read allowlist.
    # 1060 -> 1064 (2026-09-29): the omission page joins the container-read
    # allowlist.
    # 1064 -> 1067 (2026-10-01): the registry removal moves to the
    # container-lifecycle scope, with the reason.
    # 1067 -> 1068 (2026-10-01): the image-trust answer route's scope.
    # 1068 -> 1073 (2026-10-02): the Open in VS Code link route joins the container-read allowlist.
    # +4 (2026-09-26): committed-file-differences acknowledged as a
    # container read, with why it is one.
    # 1058 -> 1076 (2026-10-04): measured after merging the agent-free
    # environment archive branch into main; both sides' growth.
    # 1076 -> 1145 (2026-10-05): the container authority names its refusal
    # (claim-required, hub only) and logs each one; both belong with the
    # verdict.
    # 1145 -> 1150 (2026-10-06): the Files tab's free-space verdict GET
    # joins the container-read allowlist, with why it is a read.
    # 1150 -> 1154 (2026-10-08): the AI Declaration file-state GET joins
    # the container-read allowlist the same way; the module is one
    # cohesive list of route scopes.
    # 1154 -> 1158 (2026-10-08): the memory watch's GET joins the
    # container-read allowlist, with why it is a read.
    # 1158 -> 1163 (2026-10-09): the remnant panel's three routes join
    # the browser-hub control plane, with why they read host state.
    # 1163 -> 1181 (2026-10-11): a claim lost mid-request answers the
    # authority's refusal instead of a 500; it re-asks the same
    # authority this route class already runs, so it belongs here.
    # 1181 -> 1192 (2026-10-14): the pending containerization's three
    # decision routes and the way back to host mode join the
    # browser-hub control plane, with why they are pre-container hub
    # operations. Four rows in a map of rows.
    # +1 (2026-10-14): the reproduction retry's scope row, beside its
    # run and discard siblings.
    # 1193 -> 1198 (2026-10-24): the setup wizard's step route is declared browser-hub scoped, with why.
    # 1198 -> 1202 (2026-10-28): the environment rename's lifecycle scope.
    # 1202 -> 1251 (2026-10-28): every route answers a mutation 503
    # while a Quit holds the gate; Quit and its preflight are scoped.
    # 1198 -> 1203 (2026-10-29): the remote-binding read is lease-enforced.
    # 1203 -> 1208 (2026-10-29): the Zenodo token panel's read is lease-enforced.
    # 1251 + 1208 -> 1261 (2026-10-29): the two
    # lines of work above, merged.
    # 1261 -> 1265 (2026-10-29): the allow-host route's lifecycle scope.
    # 1265 -> 1266 (2026-11-04): the reach-approval route's scope.
    # 1266 -> 1277 (2026-11-07): the saved dashboard layout's three reads and the council's earlier-events read, with what each reads.
    # 1277 -> 1281 (2026-11-25): the expiry-warning report's browser-hub scope.
    # 1281 -> 1284 (2026-12-03): the environment-name restore route's container-lifecycle scope, with why.
    # 1284 -> 1288 (2026-12-08): the build-config patch route's container-lifecycle scope (merged with main, re-measured).
    # 1288 -> 1296 (2026-12-09): switch-to-rebuilt-image's and rebuild-consequences' browser-hub scopes (rebuild-and-tools-tier plan, A1); merged with main, re-measured.
    # 1296 -> 1299 (2026-12-09): build-sources' browser-hub scope (rebuild-and-tools-tier plan, A1, A2).
    # 1299 -> 1301 (2026-12-09): update-tools' browser-hub scope (rebuild-and-tools-tier plan, A1).
    "routeScope.py": 1301,
}


# Command heads vaibify must never GENERATE. Each is absent on a
# platform a researcher plausibly runs on, and each was verified
# absent on one: a stock Ubuntu ships `python3` and no `python` at
# all (there is no /usr/bin/python without python-is-python3), and a
# console script like `pytest` is on PATH only if its install
# location is -- `pip install --user` puts it in ~/.local/bin, which
# frequently is not.
#
# The trap is specifically that vaibify AUTHORS these commands from
# inside an image where both exist, so nothing is wrong until the
# workflow runs somewhere else. A researcher drove the shipped
# example on Ubuntu and every step returned exit 127 before any of
# their code ran (2026-09-04).
#
# `python3 -m pytest` is the portable form and is better in the
# container too: it guarantees pytest runs under the interpreter that
# imports the project's dependencies, rather than whichever pytest
# PATH finds first.
#
# SCOPE, and it is narrow on purpose. This governs commands vaibify
# WRITES -- shipped templates and generated test commands. A
# researcher who types `python foo.py` into a step by hand is outside
# it, and deliberately: vaibify does not rewrite a person's commands.
# That case is served by pipelineUtils.fsExplainExitCode, which names
# whatever program the shell could not find, in any language.
_T_NONPORTABLE_COMMAND_HEADS = ("python", "pytest", "pip")

def _flistShippedTemplateCommands():
    """Return (path, command) for everything a template step would RUN.

    Test commands are resolved through
    ``workflowManager.fdictResolveTestCommandGroups`` -- the single
    answer to "what would running this step's tests execute" -- rather
    than by listing keys here. A step's tests come from TWO places,
    ``dictTests[category].saCommands`` and whatever is left in the
    legacy ``saTestCommands``, and an earlier version of this scan
    read only the second. That is the narrowed-projection failure: the
    scan would have passed a template whose structured commands were
    all non-portable, because it never looked at them.

    It is not hypothetical. Applying the same one-sided fix to the
    example project changed the legacy list only, which ALSO broke the
    de-duplication between the two sources -- they are matched by exact
    string -- so every test ran twice, once in each form
    (researcher-observed, 2026-09-04). Asking the resolver is what
    keeps this scan and the runner talking about the same commands.
    """
    from vaibify.gui import workflowManager

    listFound = []
    pathTemplates = REPO_ROOT / "vaibify" / "templates"
    for pathProject in sorted(pathTemplates.rglob("project.json")):
        dictWorkflow = json.loads(
            pathProject.read_text(encoding="utf-8"))
        for dictStep in dictWorkflow.get("listSteps", []) or []:
            for sKey in ("saDataCommands", "saPlotCommands",
                         "saSetupCommands"):
                for sCommand in dictStep.get(sKey) or []:
                    listFound.append((pathProject.name, sCommand))
            dictGroups = workflowManager.fdictResolveTestCommandGroups(
                dictStep)
            for listGroup in dictGroups.values():
                for sCommand in listGroup:
                    listFound.append((pathProject.name, sCommand))
    return listFound


def _fsHeadOfCommand(sCommand):
    """Return the program a command invokes, or ""."""
    listWords = (sCommand or "").strip().split()
    return listWords[0] if listWords else ""


def testShippedTemplateCommandsUsePortableInterpreters():
    """A shipped template must run on a researcher's machine, not only ours.

    Every project vaibify creates from a template inherits these
    commands verbatim, so a bare `python` here becomes a bare `python`
    in every workflow anyone builds.
    """
    listOffenders = [
        (sName, sCommand)
        for sName, sCommand in _flistShippedTemplateCommands()
        if _fsHeadOfCommand(sCommand) in _T_NONPORTABLE_COMMAND_HEADS
    ]
    assert not listOffenders, (
        "Shipped template commands invoke a program that is absent on "
        "common platforms (use python3, or python3 -m <module> for a "
        "console script):\n"
        + "\n".join(f"  {sName}: {sCommand}"
                     for sName, sCommand in listOffenders)
    )


def testGeneratedTestCommandsUsePortableInterpreters():
    """testGenerator writes the test command into every step it touches.

    Scanned as string LITERALS rather than by calling the generator,
    because the generator's entry points need an LLM round trip. The
    literals are the thing that ships either way, and a new emission
    site added by copy-paste is exactly what this must catch.
    """
    pathGenerator = REPO_ROOT / "vaibify" / "gui" / "testGenerator.py"
    treeModule = ast.parse(pathGenerator.read_text(encoding="utf-8"))
    listOffenders = []
    for nodeAny in ast.walk(treeModule):
        listParts = []
        if isinstance(nodeAny, ast.Constant) and isinstance(
            nodeAny.value, str,
        ):
            listParts = [nodeAny.value]
        elif isinstance(nodeAny, ast.JoinedStr):
            listParts = [
                nodeValue.value
                for nodeValue in nodeAny.values
                if isinstance(nodeValue, ast.Constant)
                and isinstance(nodeValue.value, str)
            ]
        for sPart in listParts:
            if _fsHeadOfCommand(sPart) in _T_NONPORTABLE_COMMAND_HEADS:
                listOffenders.append(sPart)
    assert not listOffenders, (
        "testGenerator.py emits a command invoking a program absent "
        "on common platforms (use python3 -m pytest):\n"
        + "\n".join(f"  {sPart!r}" for sPart in listOffenders)
    )


def _fiCountFileLines(pathFile):
    """Return the number of lines in a source file."""
    with open(pathFile, "r", encoding="utf-8") as fileHandle:
        return sum(1 for _ in fileHandle)


def testModuleSizeIsBounded():
    """No new god modules; grandfathered large modules must not grow.

    A new module over the cap must be split or added to the allow-list
    with a justification; a grandfathered module that grew past its
    recorded size must be trimmed or its entry consciously updated. This
    is a smell-to-justify ratchet, not a mandate to fragment.
    """
    listOffenders = []
    for pathFile in sorted(GUI_DIR.rglob("*.py")):
        sKey = pathFile.relative_to(GUI_DIR).as_posix()
        iLines = _fiCountFileLines(pathFile)
        iAllowed = DICT_GRANDFATHERED_MODULE_LINES.get(sKey, I_MODULE_LINE_CAP)
        if iLines > iAllowed:
            listOffenders.append((sKey, iLines, iAllowed))
    assert not listOffenders, (
        "Module-size ratchet tripped (see AGENTS.md 'When to "
        "modularize'). Split the module along a real seam, or — if it is "
        "one cohesive responsibility — update its entry in "
        "DICT_GRANDFATHERED_MODULE_LINES:\n"
        + "\n".join(
            f"  {sKey}: {iLines} lines (allowed {iAllowed})"
            for sKey, iLines, iAllowed in listOffenders
        )
    )



# ----------------------------------------------------------------------
# Coroutines that are built and discarded
# ----------------------------------------------------------------------

_SET_COROUTINE_CONSUMERS = frozenset({
    "gather", "create_task", "ensure_future", "run", "wait_for", "shield",
    "wait", "as_completed", "run_until_complete",
    "run_coroutine_threadsafe", "start_soon", "iscoroutine",
})

_T_COLLECTING_NODES = (
    ast.ListComp, ast.GeneratorExp, ast.comprehension,
    ast.List, ast.Tuple, ast.Set, ast.Dict,
)


def _fsReadCalleeName(nodeCall):
    """Return the callee's bare name, or "" when the call is computed."""
    nodeFunc = nodeCall.func
    if isinstance(nodeFunc, ast.Name):
        return nodeFunc.id
    if isinstance(nodeFunc, ast.Attribute):
        return nodeFunc.attr
    return ""


def _fdictCollectDefinitionKindsByName(listParsed):
    """Map every function name to the set of kinds that define it.

    A name reaching both "sync" and "async" is defined each way
    somewhere in the package, which is the collision
    ``testCoroutineNamesDoNotCollideWithSyncNames`` bounds.
    """
    dictKinds = {}
    for _, treeAst in listParsed:
        for node in ast.walk(treeAst):
            if isinstance(node, ast.AsyncFunctionDef):
                dictKinds.setdefault(node.name, set()).add("async")
            elif isinstance(node, ast.FunctionDef):
                dictKinds.setdefault(node.name, set()).add("sync")
    return dictKinds


def _fsetCollectUnambiguousCoroutineNames(listParsed):
    """Return ``async def`` names that no sync ``def`` anywhere also claims.

    Dropping the collisions is what keeps the check from crying wolf:
    a plain method sharing a spelling with some coroutine elsewhere
    leaves the vocabulary entirely. The cost is stated in the
    invariant's docstring -- it degrades toward missing a call, never
    toward a false alarm -- and bounded by the collision budget.
    """
    dictKinds = _fdictCollectDefinitionKindsByName(listParsed)
    return {sName for sName, setKinds in dictKinds.items()
            if setKinds == {"async"}}


def _fdictMapChildToParent(treeAst):
    """Return a child-node -> parent-node map for the whole tree."""
    dictParent = {}
    for node in ast.walk(treeAst):
        for nodeChild in ast.iter_child_nodes(node):
            dictParent[nodeChild] = node
    return dictParent


def _fbCallResultIsConsumed(nodeCall, dictParent):
    """True when the coroutine a call builds is awaited, deferred or collected.

    Ascends the parent chain, because the coroutine can be reached
    through an attribute or a star-unpack before it meets whatever
    consumes it. A ``lambda`` body counts as consumed: the call has not
    run yet, and its spawner awaits what the lambda returns.
    """
    nodeCursor = nodeCall
    while True:
        nodeUp = dictParent.get(nodeCursor)
        if nodeUp is None:
            return False
        if isinstance(nodeUp, (ast.Await, ast.Lambda)):
            return True
        if isinstance(nodeUp, _T_COLLECTING_NODES):
            return True
        if isinstance(nodeUp, ast.Call):
            return _fsReadCalleeName(nodeUp) in _SET_COROUTINE_CONSUMERS
        if not isinstance(nodeUp, (ast.Attribute, ast.Starred)):
            return False
        nodeCursor = nodeUp


def _fsetCollectAsyncWithContexts(treeAst):
    """Return ids of the call nodes an ``async with`` drives.

    An ``@asynccontextmanager`` is entered, never awaited, so its call
    site is consumed without an ``await`` in front of it.
    """
    setIds = set()
    for node in ast.walk(treeAst):
        if isinstance(node, ast.AsyncWith):
            for nodeItem in node.items:
                setIds.add(id(nodeItem.context_expr))
    return setIds


def _fsetCollectVisibleNames(treeAst):
    """Return every name the module defines or imports."""
    setNames = set()
    for node in ast.walk(treeAst):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            setNames.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for nodeAlias in node.names:
                setNames.add(
                    nodeAlias.asname or nodeAlias.name.split(".")[0])
    return setNames


def _fsetCollectBoundNames(nodeScope):
    """Return names a scope binds as parameters or plain assignments."""
    setBound = set()
    nodeArguments = nodeScope.args
    for nodeArg in (list(nodeArguments.posonlyargs)
                    + list(nodeArguments.args)
                    + list(nodeArguments.kwonlyargs)
                    + [nodeArguments.vararg, nodeArguments.kwarg]):
        if nodeArg is not None:
            setBound.add(nodeArg.arg)
    for node in ast.walk(nodeScope):
        if isinstance(node, ast.Assign):
            for nodeTarget in node.targets:
                if isinstance(nodeTarget, ast.Name):
                    setBound.add(nodeTarget.id)
    return setBound


def _fbNameIsShadowedLocally(treeAst, nodeCall, sName):
    """True when a function enclosing the call binds sName itself."""
    for nodeScope in _flistFunctionLikeScopes(treeAst):
        iEnd = nodeScope.end_lineno or nodeScope.lineno
        if nodeScope.lineno <= nodeCall.lineno <= iEnd:
            if sName in _fsetCollectBoundNames(nodeScope):
                return True
    return False


def _flistFindUnconsumedCoroutineCalls(treeAst, setCoroutineNames):
    """Return (lineNumber, name) for each coroutine call that is discarded."""
    dictParent = _fdictMapChildToParent(treeAst)
    setContexts = _fsetCollectAsyncWithContexts(treeAst)
    setVisible = _fsetCollectVisibleNames(treeAst)
    listFound = []
    for node in ast.walk(treeAst):
        if not isinstance(node, ast.Call):
            continue
        sName = _fsReadCalleeName(node)
        if sName not in setCoroutineNames or id(node) in setContexts:
            continue
        bIsBareName = isinstance(node.func, ast.Name)
        if bIsBareName and sName not in setVisible:
            continue
        if _fbCallResultIsConsumed(node, dictParent):
            continue
        if bIsBareName and _fbNameIsShadowedLocally(treeAst, node, sName):
            continue
        listFound.append((node.lineno, sName))
    return listFound


_I_SYNC_ASYNC_COLLISION_BUDGET = 6

_T_SEEDED_SYNC_ASYNC_COLLISIONS = (
    "fdictAcceptPlan",
    "fdictDeleteEnvironment",
    "fdictReadReproductionReport",
    "fdictReconcilePromotion",
    "fdictRejectCandidate",
    "fiterStreamNormalizedEvents",
)


@pytest.mark.falsification
def testCoroutineNamesDoNotCollideWithSyncNames():
    """A name means one thing -- a coroutine or a plain call, never both.

    This is a naming rule that pays for a guard.
    ``testEveryCoroutineCallIsConsumed`` resolves calls by NAME and
    drops any name a sync ``def`` also claims, because matching on
    spelling alone would otherwise flag ordinary methods. Every
    collision is therefore a hole in that guard, not a cosmetic
    blemish, and this budget is what stops the holes from
    multiplying.

    The seed is one shape repeated: an async route handler named for
    the sync core it wraps. Note which name leads it --
    ``fdictDeleteEnvironment``, the very module where an un-awaited
    guard once shipped -- so the blind spot already overlaps the
    failure it was built to catch.

    The budget may only fall, and a handler is safe to rename: FastAPI
    binds a path from the decorator, never from the function name. Fix
    one and lower the constant in the same commit.

    Kills: turning the sync ``fdictDeleteEnvironment`` core into an
    ``async def``, which silently resolves one collision and leaves
    the recorded budget overstating the holes that remain.
    """
    listParsed = []
    for pathFile in sorted(PACKAGE_DIR.rglob("*.py")):
        _, treeAst = ftParseFile(pathFile)
        listParsed.append((pathFile, treeAst))
    dictKinds = _fdictCollectDefinitionKindsByName(listParsed)
    setCollisions = {
        sName for sName, setKinds in dictKinds.items() if len(setKinds) > 1
    }
    setNew = setCollisions - set(_T_SEEDED_SYNC_ASYNC_COLLISIONS)
    assert not setNew, (
        "A name is now defined both as `def` and as `async def`, which "
        "removes it from what testEveryCoroutineCallIsConsumed can "
        "see. Rename one of the two:\n"
        + "\n".join(f"  {sName}" for sName in sorted(setNew))
    )
    assert len(setCollisions) == _I_SYNC_ASYNC_COLLISION_BUDGET, (
        f"sync/async name collisions are now {len(setCollisions)}, and "
        f"the recorded budget is {_I_SYNC_ASYNC_COLLISION_BUDGET}. This "
        "budget may only fall: lower _I_SYNC_ASYNC_COLLISION_BUDGET "
        "(and drop the fixed name from "
        "_T_SEEDED_SYNC_ASYNC_COLLISIONS) in the same commit."
    )


@pytest.mark.falsification
def testEveryCoroutineCallIsConsumed():
    """A coroutine must be awaited, deferred or collected -- never dropped.

    Turning a ``def`` into an ``async def`` is the one signature change
    Python does not report at the call site. Every other mismatch
    raises TypeError; an un-awaited coroutine is a truthy object that
    runs no body and raises nothing, so a guard that stops being
    awaited stops guarding and the suite stays green. That shipped
    once: ``_fnRefuseBusyProject`` became async and the delete route's
    call was left bare, which would have let one session delete an
    environment another session held open.

    Runtime detection is NOT a substitute. Python reports the
    un-awaited coroutine through the garbage collector's unraisable
    hook, where pytest's ``filterwarnings`` cannot convert it into a
    failure -- measured against a live instance of this bug, three
    filter spellings (including the broadest, ``error::RuntimeWarning``)
    all reported the suite green.

    Scope is deliberately narrow and stated rather than implied: only
    ``vaibify/`` is scanned, and only names no sync ``def`` also
    claims, so the check degrades toward missing a call rather than
    toward a false alarm. A coroutine collected into a list that is
    then never awaited is outside what it can see.

    Kills: dropping the ``await`` from the delete route's call to
    ``_fnRefuseBusyProject``, which restores the silent-guard bug.
    """
    listParsed = []
    for pathFile in sorted(PACKAGE_DIR.rglob("*.py")):
        _, treeAst = ftParseFile(pathFile)
        listParsed.append((pathFile, treeAst))
    setCoroutineNames = _fsetCollectUnambiguousCoroutineNames(listParsed)
    listOffenders = []
    for pathFile, treeAst in listParsed:
        sRelative = pathFile.relative_to(REPO_ROOT).as_posix()
        for iLine, sName in _flistFindUnconsumedCoroutineCalls(
            treeAst, setCoroutineNames,
        ):
            listOffenders.append(f"  {sRelative}:{iLine}  {sName}()")
    assert not listOffenders, (
        "Coroutine built and discarded -- the call runs no code and "
        "raises nothing. Await it, hand it to a spawner, or collect it "
        "for gather():\n" + "\n".join(listOffenders)
    )

# ---------------------------------------------------------------------
# Falsification-test convention (see AGENTS.md "Epistemics"). A
# falsification test is a kill-confirmed test: proven to FAIL when the
# guard it defends is broken, not merely to pass. Dedicated falsification
# files must mark every test with the `falsification` marker (via a
# module-level pytestmark) and record the killed mutation on a "Kills:"
# docstring line, so the kill can be re-confirmed as the code evolves.
# ---------------------------------------------------------------------

_LIST_FALSIFICATION_FILE_NAMES = [
    "testPathValidation.py",
    "testFileStatusManagerStaleness.py",
    "testServerMiddlewareCoverage.py",
    "testConftestManagerCoverage.py",
]


def _flistFalsificationFiles():
    """Return the dedicated falsification test files that exist."""
    pathTests = REPO_ROOT / "tests"
    listGlob = sorted(pathTests.glob("test*MutationCoverage.py"))
    listNamed = [pathTests / sName for sName in _LIST_FALSIFICATION_FILE_NAMES]
    return [p for p in listGlob + listNamed if p.exists()]


def _flistTestFunctions(sSource):
    """Return all test* function/method nodes in a parsed module."""
    import ast
    tree = ast.parse(sSource)
    return [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test")
    ]


def testFalsificationFilesDeclareMarker():
    """Every dedicated falsification file marks all its tests."""
    for pathFile in _flistFalsificationFiles():
        sSource = pathFile.read_text(encoding="utf-8")
        assert "pytestmark" in sSource and "falsification" in sSource, (
            f"{pathFile.name} must declare module-level "
            "`pytestmark = pytest.mark.falsification` so every test in it "
            "is a falsification test"
        )


def testFalsificationTestsRecordTheKilledMutation():
    """Every test in a falsification file names the mutation it kills."""
    import ast
    listOffenders = []
    for pathFile in _flistFalsificationFiles():
        for node in _flistTestFunctions(pathFile.read_text(encoding="utf-8")):
            sDoc = ast.get_docstring(node) or ""
            if "Kills:" not in sDoc:
                listOffenders.append(f"{pathFile.name}::{node.name}")
    assert not listOffenders, (
        "Each falsification test must record the mutation it kills on a "
        "'Kills:' docstring line so the kill can be re-confirmed:\n  "
        + "\n  ".join(listOffenders)
    )


def testFalsificationRegistryIsWellFormed():
    """Every falsification-registry entry names a real, unique mutation site.

    Static guard (fast, runs in the suite). The dynamic kill-confirmation
    (apply the mutation, prove the test fails) lives in
    tools/reconfirmFalsification.py, which mutates source and so is run
    deliberately, not as part of `pytest tests/`.
    """
    from tests.falsificationRegistry import LIST_FALSIFICATIONS
    listOffenders = []
    setSeenNodeIds = set()
    for entry in LIST_FALSIFICATIONS:
        if entry.nodeid in setSeenNodeIds:
            listOffenders.append(f"{entry.nodeid}: duplicate nodeid")
        setSeenNodeIds.add(entry.nodeid)
        pathSource = REPO_ROOT / entry.source
        if not pathSource.exists():
            listOffenders.append(f"{entry.nodeid}: missing source {entry.source}")
            continue
        iCount = pathSource.read_text(encoding="utf-8").count(entry.old)
        # Not always 1: a guard checked at both the pre-mint layer and
        # the commit point must have EVERY copy mutated, or disabling
        # one changes nothing observable and the entry reads SURVIVED.
        # The entry states how many it expects so drift is loud.
        if iCount != entry.iExpectedOccurrences:
            listOffenders.append(
                f"{entry.nodeid}: 'old' occurs {iCount}x (entry expects "
                f"{entry.iExpectedOccurrences}x) in {entry.source}"
            )
        if entry.old == entry.new:
            listOffenders.append(f"{entry.nodeid}: old == new (no mutation)")
        sTestFile = entry.nodeid.split("::", 1)[0]
        pathTestFile = REPO_ROOT / sTestFile
        if not pathTestFile.exists():
            listOffenders.append(f"{entry.nodeid}: missing test file {sTestFile}")
            continue
        sFunction = entry.nodeid.rsplit("::", 1)[1]
        listFunctions = [
            node.name for node in
            _flistTestFunctions(pathTestFile.read_text(encoding="utf-8"))
        ]
        if sFunction not in listFunctions:
            listOffenders.append(
                f"{entry.nodeid}: test function {sFunction} not found in {sTestFile}"
            )
    assert not listOffenders, (
        "Falsification registry is malformed:\n  " + "\n  ".join(listOffenders)
    )


def _fbModuleDeclaresFalsification(tree):
    """Return True when a module-level ``pytestmark`` selects falsification."""
    import ast
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        listTargets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(
            isinstance(target, ast.Name) and target.id == "pytestmark"
            for target in listTargets
        ):
            continue
        if node.value is not None and "falsification" in ast.unparse(node.value):
            return True
    return False


def _fbNodeDecoratedFalsification(node):
    """Return True when a test function carries the falsification marker."""
    import ast
    return any(
        "falsification" in ast.unparse(decorator)
        for decorator in node.decorator_list
    )


def _flistFalsificationMarkedTests():
    """Return (relpath, function, docstring) for every falsification test.

    Covers both module-level ``pytestmark = pytest.mark.falsification`` files
    and individually ``@pytest.mark.falsification``-decorated tests in the
    interleaved tier-1 files, so the registry bijection is enforced uniformly.
    """
    import ast
    listMarked = []
    for pathFile in sorted((REPO_ROOT / "tests").glob("test*.py")):
        sSource = pathFile.read_text(encoding="utf-8")
        bModuleMarked = _fbModuleDeclaresFalsification(ast.parse(sSource))
        sRelative = str(pathFile.relative_to(REPO_ROOT))
        for node in _flistTestFunctions(sSource):
            if bModuleMarked or _fbNodeDecoratedFalsification(node):
                listMarked.append(
                    (sRelative, node.name, ast.get_docstring(node) or "")
                )
    return listMarked


def testFalsificationMarkedTestsAreRegistered():
    """Every falsification-marked test is documented and re-confirmable.

    Reverse direction of testFalsificationRegistryIsWellFormed: a test that
    carries the ``falsification`` marker (module-level or per-test) must name
    the mutation it kills on a ``Kills:`` docstring line AND have exactly one
    matching entry in LIST_FALSIFICATIONS, so it cannot silently drift out of
    the re-confirmation harness. This closes the gap for the interleaved
    tier-1 files, whose per-test markers are otherwise unenforced.
    """
    from tests.falsificationRegistry import LIST_FALSIFICATIONS
    listOffenders = []
    for sRelative, sFunction, sDocstring in _flistFalsificationMarkedTests():
        if "Kills:" not in sDocstring:
            listOffenders.append(f"{sRelative}::{sFunction}: missing 'Kills:' docstring")
        listMatches = [
            entry for entry in LIST_FALSIFICATIONS
            if entry.nodeid.split("::", 1)[0] == sRelative
            and entry.nodeid.rsplit("::", 1)[1] == sFunction
        ]
        if len(listMatches) != 1:
            listOffenders.append(
                f"{sRelative}::{sFunction}: {len(listMatches)} registry "
                "entries (need exactly 1)"
            )
    assert not listOffenders, (
        "Falsification-marked tests must each carry a 'Kills:' docstring and "
        "exactly one registry entry:\n  " + "\n  ".join(listOffenders)
    )


# Vendored third-party bundles carry their authors' contact details;
# only first-party frontend source is governed.
SET_EMAIL_SCAN_EXEMPT_DIRECTORIES = {"vendor"}


def testShippedFrontendCarriesNoPersonalContactDetails():
    """No email address appears in first-party frontend source.

    Placeholder attributes in ``index.html`` shipped the maintainer's
    real name and university email to every user, alongside their
    research area, until 2026-07-27. The science-identifier scan cannot
    catch that class: a personal name is not a mission designation, and
    ``testNoScienceSpecificIdentifiersInSource`` only knows the terms in
    its list.

    An address-shaped string is the tractable half of that problem --
    names cannot be enumerated, but a contact address in shipped UI is
    almost always someone's real one leaking out of an example. Use a
    reserved-example domain in placeholders instead (RFC 2606).

    Kills: replace the placeholder on #inputGitIdentityEmail with a
    real-looking address such as "e.g. someone@university.edu".
    """
    regexEmail = re.compile(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    )
    listOffenders = []
    for sGlob in ("**/*.html", "**/*.js", "**/*.css"):
        for pathFile in STATIC_DIR.rglob(sGlob):
            if SET_EMAIL_SCAN_EXEMPT_DIRECTORIES & set(pathFile.parts):
                continue
            for iLine, sLine in enumerate(
                pathFile.read_text(encoding="utf-8").splitlines(), 1
            ):
                for sMatch in regexEmail.findall(sLine):
                    # example.org / .com / .net are reserved for docs.
                    if sMatch.split("@")[-1].startswith("example."):
                        continue
                    listOffenders.append(
                        f"{pathFile.relative_to(REPO_ROOT)}:{iLine}: {sMatch}"
                    )
    assert listOffenders == [], (
        "Personal contact details in shipped frontend source:\n  "
        + "\n  ".join(listOffenders)
    )


# A temp-then-rename whose temp name is derived from the TARGET alone
# assumes there is only ever one writer. Where two overlap, the first
# to rename consumes the file the second is about to rename, and the
# second's install fails against a path that no longer exists. That
# shipped: two savers of ``state.json`` — a step edit under the drain,
# the file poll on the event loop, the run on its own thread — and the
# loser's OSError poisoned a journal record and quarantined the whole
# project (fixed 2026-08-12, `pipelineUtils.fsBuildUniqueTemporaryPath`).
#
# The budget is the remaining unaudited sites and MAY ONLY FALL. It is
# not a to-do list to clear mechanically: each one needs its own
# judgement about whether two writers can overlap there, and
# ``mtimeCache``'s two are documented as deliberately benign (a cache
# whose racing writers each leave a valid file, with the failure
# swallowed). What the budget forbids is a NEW one appearing unnoticed.
I_FIXED_TEMPORARY_NAME_BUDGET = 7

_REGEX_FIXED_TEMPORARY_NAME = re.compile(r'\+\s*"\.tmp"')


@pytest.mark.falsification
def testFixedTemporaryNamesDoNotSpread():
    """Count the temp names derived from their target alone.

    THE CLASS, which has now bitten twice in different clothes: a name
    that is unique at the wrong GRANULARITY for whoever keys on it.
    ``state.json.tmp`` was unique per TARGET where temp-then-rename
    needs one per WRITER, and two savers destroyed each other's file.
    The falsification harness built every disposable worktree at
    ``<mkdtemp>/tree``: unique per PARENT, while git names its
    bookkeeping entry after the LEAF, so four concurrent workers all
    asked for ``tree`` and raced on git's non-atomic disambiguation.

    Both are invisible to a reading that stops at "this path is
    unique" -- the question is unique TO WHOM. And both were invisible
    to running the code: the worktree race did not reproduce here in
    eight concurrent threads or eight concurrent processes with the
    defect present, only on a Linux runner. So the guard that works is
    the one that reads the NAME, which is why this is a name check and
    not a concurrency test.

    Deliberately a COUNT and not a ban. Banning would force six edits
    in modules whose concurrency nobody has examined, and an unexamined
    edit to an atomic-write path is a worse trade than a documented
    ratchet — three of these are in ``config`` and cannot import the
    shared helper without inverting the layering.

    Fixing one lowers the constant in the same commit, which is the
    same contract the style and mutation inventories carry.

    Kills: introducing a NEW fixed temporary name. The mutation adds
    one rather than breaking a counted site, because that is the only
    thing that distinguishes a class guard from a list of seeds -- an
    instance guard proves one line is defended, and this has to be
    shown catching a member it has never seen.
    """
    listSites = []
    for pathFile in sorted(PACKAGE_DIR.rglob("*.py")):
        for iLine, sLine in enumerate(
            fsReadSource(pathFile).splitlines(), 1
        ):
            if _REGEX_FIXED_TEMPORARY_NAME.search(sLine):
                listSites.append(
                    f"{pathFile.relative_to(REPO_ROOT)}:{iLine}"
                )
    assert len(listSites) <= I_FIXED_TEMPORARY_NAME_BUDGET, (
        "A new fixed-name temp file appeared. Derive it with "
        "pipelineUtils.fsBuildUniqueTemporaryPath, or lower "
        "I_FIXED_TEMPORARY_NAME_BUDGET if you removed one:\n  "
        + "\n  ".join(listSites)
    )


_REGEX_PROVIDER_CLIENT_CONSTRUCTION = re.compile(
    r"\b(?:AsyncAnthropic|Anthropic|AsyncOpenAI|OpenAI)\s*\("
)


def testProviderClientConstructionOnlyInProviderApiTransport():
    """Provider API clients are constructed only in the transport authority.

    Agent-council design 8.3: one narrow low-level provider transport
    (``vaibify/gui/providerApiTransport.py``) owns lazy SDK loading,
    fixed official-endpoint client construction, and credential-safe
    error wrapping. A second construction site would be a second
    independent broker whose endpoint and error text nobody audits —
    the exact defect the council design forbids. High-level callers
    (``llmInvoker`` today, council adapters later) keep their own
    prompt/response contracts and delegate the client to the transport.
    """
    listOffenders = []
    for pathFile in sorted(PACKAGE_DIR.rglob("*.py")):
        if pathFile.name == "providerApiTransport.py":
            continue
        if _fbIsExcludedScanPath(pathFile):
            continue
        for iLine, sLine in enumerate(
            fsReadSource(pathFile).splitlines(), 1
        ):
            if _REGEX_PROVIDER_CLIENT_CONSTRUCTION.search(sLine):
                listOffenders.append(
                    f"{pathFile.relative_to(REPO_ROOT)}:{iLine}"
                    f"  {sLine.strip()}"
                )
    assert listOffenders == [], (
        "Provider API client construction outside "
        "vaibify/gui/providerApiTransport.py. Delegate to the "
        "transport authority instead of constructing a second "
        "client:\n  " + "\n  ".join(listOffenders)
    )


# ---------------------------------------------------------------------------
# Every store under ~/.vaibify is redirected for tests, or says why not
# ---------------------------------------------------------------------------

_S_HOME_STATE_FRAGMENT = ".vaibify"

_S_REASON_PER_LANE = (
    "the hub reads it at request time, so each lane that boots a hub "
    "redirects it at its own scope (see fnIsolateVaibifyStateDirectories)"
)
_S_REASON_FOLLOWS_HOME = (
    "resolved from HOME at call time and predates the declared tuple; "
    "the tests that reach it set HOME themselves, and the session "
    "sentinel in tests/conftest.py reports any write that reaches the "
    "real home"
)

# Sites the scan below finds that tests/conftest.py's
# T_REDIRECTED_STATE_STORES deliberately does not list, keyed by
# (dotted module, function or module-level name), each with its reason.
DICT_HOME_STATE_EXEMPTIONS = {
    ("vaibify.config.registryManager", "_S_REGISTRY_DIRECTORY"):
        _S_REASON_PER_LANE,
    ("vaibify.config.preferencesStore", "_S_PREFERENCES_DIRECTORY"):
        _S_REASON_PER_LANE,
    ("vaibify.install.shellSetup", "_MARKER_DIR"): (
        "redirected when tests/conftest.py is imported, before collection, "
        "by _fnKeepFirstTimeSetupOffTheResearchersShellConfiguration"
    ),
    ("vaibify.cli.main", "_fnConfigureErrorLogging"): (
        "redirected for the session by fnRedirectVaibifyLogFileForTests"
    ),
    ("vaibify.gui.agentCouncilStore", "fsResolveDurableStoreRoot"): (
        "redirected per test by fnKeepEveryTestOutOfTheRealCouncilStore, "
        "which a test opts out of only with the realCouncilStoreRoot marker"
    ),
    ("vaibify.gui.agentCouncilContext", "_fsCreateSnapshotDirectory"): (
        "a default for a caller that passes no store root; the one "
        "production caller (councilRoutes) passes the durable store root, "
        "which fnKeepEveryTestOutOfTheRealCouncilStore redirects"
    ),
    ("vaibify.reproducibility.overleafSync", "_fsEphemeralRoot"): (
        "its expanduser branch runs only when vaibify.config cannot be "
        "imported (script mode); otherwise it asks ephemeralStore, which "
        "fnKeepSecretFilesOutOfTheResearchersHome redirects for the session"
    ),
    ("vaibify.config.bindMountValidator", "_fnRejectDeniedPrefix"): (
        "reads only: it refuses a bind mount under the state directory"
    ),
    ("vaibify.cli.commandInit", "_fnApplyInstallerAgentDefaults"): (
        "reads only: the installer's agent-defaults file"
    ),
    ("vaibify.cli.doctorHostChecks", "flistCheckDepositScratchSpace"): (
        "reads only: the free space where deposits stage their tarball"
    ),
    ("vaibify.gui.routes.pipelineRoutes", "_fsResolveHostLogPath"): (
        "reads only: the log file, whose writer the session fixture redirects"
    ),
    ("vaibify.reproducibility.imageDeposit",
     "fsResolveDepositScratchDirectory"): _S_REASON_FOLLOWS_HOME,
    ("vaibify.reproducibility.scheduledReverify", "fsArxivCacheDir"):
        _S_REASON_FOLLOWS_HOME,
    ("vaibify.reproducibility.overleafMirror", "fsGetMirrorRoot"): (
        "resolved from HOME at call time, which the mirror's own tests set "
        "and assert on; tests/testSyncRoutesCoverage.py, whose push tests "
        "ran a real git fetch into the researcher's mirror before "
        "2026-11-24, points it into the isolated test home for every test, "
        "and the session sentinel reports any write that reaches the real "
        "home"
    ),
}


def _fbIsHomeResolution(nodeCall):
    """Return True for ``os.path.expanduser("~…")`` or ``Path.home()``."""
    if not isinstance(nodeCall, ast.Call):
        return False
    nodeFunction = nodeCall.func
    sCalled = (
        nodeFunction.attr if isinstance(nodeFunction, ast.Attribute)
        else getattr(nodeFunction, "id", "")
    )
    if sCalled == "home" and isinstance(nodeFunction, ast.Attribute):
        nodeOwner = nodeFunction.value
        return "Path" in (
            nodeOwner.attr if isinstance(nodeOwner, ast.Attribute)
            else getattr(nodeOwner, "id", "")
        )
    if sCalled != "expanduser" or not nodeCall.args:
        return False
    return any(
        isinstance(nodeInner, ast.Constant)
        and isinstance(nodeInner.value, str)
        and nodeInner.value.startswith("~")
        for nodeInner in ast.walk(nodeCall.args[0])
    )


def _flistModuleBindings(treeModule):
    """Return ``(sName, nodeValue)`` for each module-level name bound to a value.

    A bare annotation (``version: str``, as in the generated
    ``_version.py``) binds no value and is left out.
    """
    listBindings = []
    for nodeStatement in treeModule.body:
        if not isinstance(nodeStatement, (ast.Assign, ast.AnnAssign)):
            continue
        if nodeStatement.value is None:
            continue
        listTargets = (
            nodeStatement.targets if isinstance(nodeStatement, ast.Assign)
            else [nodeStatement.target]
        )
        listBindings.extend(
            (nodeTarget.id, nodeStatement.value)
            for nodeTarget in listTargets if isinstance(nodeTarget, ast.Name)
        )
    return listBindings


def _fsetStateDirectoryConstants(treeModule):
    """Return the module-level names whose value spells the state directory."""
    return {
        sName for sName, nodeValue in _flistModuleBindings(treeModule)
        if _fbMentionsStateDirectory(nodeValue, set())
    }


def _fbMentionsStateDirectory(nodeScope, setConstantNames):
    """Return True when the scope spells ``.vaibify`` or names a constant that does."""
    for nodeInner in ast.walk(nodeScope):
        if isinstance(nodeInner, ast.Constant) and isinstance(
            nodeInner.value, str,
        ) and _S_HOME_STATE_FRAGMENT in nodeInner.value:
            return True
        if isinstance(nodeInner, ast.Name) and nodeInner.id in setConstantNames:
            return True
    return False


def _flistScopesOfModule(treeModule):
    """Return ``(sName, node)`` for each module-level binding and function."""
    listScopes = _flistModuleBindings(treeModule)
    for nodeStatement in treeModule.body:
        if isinstance(nodeStatement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            listScopes.append((nodeStatement.name, nodeStatement))
        elif isinstance(nodeStatement, ast.ClassDef):
            listScopes.extend(
                (f"{nodeStatement.name}.{nodeMethod.name}", nodeMethod)
                for nodeMethod in nodeStatement.body
                if isinstance(nodeMethod, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
    return listScopes


def fsetHomeStateResolvers():
    """Return ``(sModule, sName)`` for every scope resolving a path under ~/.vaibify.

    A scope resolves one when it both reaches the home directory
    (``os.path.expanduser`` of a ``~`` string, or ``Path.home()``) and
    spells ``.vaibify``, directly or through a module-level constant.
    """
    setFound = set()
    for pathFile in sorted(PACKAGE_DIR.rglob("*.py")):
        if _fbIsExcludedScanPath(pathFile):
            continue
        treeModule = ast.parse(fsReadSource(pathFile))
        setConstantNames = _fsetStateDirectoryConstants(treeModule)
        sModule = ".".join(pathFile.relative_to(REPO_ROOT).with_suffix("").parts)
        for sName, nodeScope in _flistScopesOfModule(treeModule):
            if any(
                _fbIsHomeResolution(nodeInner) for nodeInner in ast.walk(nodeScope)
            ) and _fbMentionsStateDirectory(nodeScope, setConstantNames):
                setFound.add((sModule, sName))
    return setFound


@pytest.mark.falsification
def testEveryHomeStateStoreIsRedirectedForTestsOrExempted():
    """A store under ~/.vaibify is declared for the test home, or says why not.

    The suite once wrote over a thousand Zenodo migration journals into
    the researcher's real ~/.vaibify, because a store added after the
    isolation fixture was written was never added to it. Every scope in
    vaibify/ that resolves a path under ~/.vaibify must now be listed in
    tests/conftest.py's T_REDIRECTED_STATE_STORES or in
    DICT_HOME_STATE_EXEMPTIONS above with its reason, and neither list
    may name a site that no longer exists.

    Kills: deleting the migrations entry from T_REDIRECTED_STATE_STORES.
    """
    from tests.conftest import T_REDIRECTED_STATE_STORES
    setFound = fsetHomeStateResolvers()
    setDeclared = {
        (tStore.sModule, tStore.sAttribute)
        for tStore in T_REDIRECTED_STATE_STORES
    }
    setUndeclared = setFound - setDeclared - set(DICT_HOME_STATE_EXEMPTIONS)
    assert not setUndeclared, (
        "These resolve a path under ~/.vaibify, so a test that reaches "
        "them writes into the researcher's real home. Add each to "
        "T_REDIRECTED_STATE_STORES in tests/conftest.py, or to "
        "DICT_HOME_STATE_EXEMPTIONS with the reason it is safe:\n  "
        + "\n  ".join(f"{sModule}.{sName}" for sModule, sName in sorted(setUndeclared))
    )
    setStaleExemptions = set(DICT_HOME_STATE_EXEMPTIONS) - setFound
    assert not setStaleExemptions, (
        f"exemptions that no longer match a resolver: {sorted(setStaleExemptions)}"
    )
    for tStore in T_REDIRECTED_STATE_STORES:
        assert hasattr(importlib.import_module(tStore.sModule), tStore.sAttribute), (
            f"T_REDIRECTED_STATE_STORES names {tStore.sModule}.{tStore.sAttribute}, "
            f"which does not exist"
        )
