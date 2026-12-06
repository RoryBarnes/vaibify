#!/usr/bin/env python3
"""Assert an *installed* vaibify can actually do its first-run job.

The release workflow used to test a distribution with ``import
vaibify; print(__version__)``. That passes for a wheel containing no
templates and no Docker build context, which is exactly what every
wheel contained: ``vaibify init`` on a fresh ``pip install vaibify``
printed "No templates found" and exited 0, and the container-context
lookup landed on the Docker SDK's own source directory.

An import is not a smoke test. This script drives the paths a new user
takes in their first five minutes, against whatever ``vaibify`` the
running interpreter resolves.

    python tools/checkInstalledDistribution.py

Run it with the *interpreter of the environment under test* -- in CI,
the venv the distribution was installed into -- and from a directory
that is not a vaibify checkout, so the repository cannot stand in for
the installed package.
"""

import hashlib
import os
import pathlib
import subprocess
import sys


def fnFailWith(sMessage):
    """Print a failure and exit non-zero."""
    print(f"FAIL: {sMessage}")
    sys.exit(1)


def fnCheckPackageIsNotTheCheckout():
    """Refuse to certify the repository standing in for the install."""
    import vaibify
    pathPackage = pathlib.Path(vaibify.__file__).resolve().parent
    if (pathPackage.parent / "pyproject.toml").is_file():
        fnFailWith(
            f"'vaibify' resolved to the source checkout at "
            f"'{pathPackage}', not to an installed distribution. Run "
            f"this from a directory outside the repository, using the "
            f"target environment's interpreter."
        )
    print(f"  package under test: {pathPackage}")


def fnCheckTemplatesAreUsable():
    """Every shipped template must exist and carry a container.conf."""
    from vaibify.resources import fpathTemplatesRoot
    pathTemplates = fpathTemplatesRoot()
    listTemplates = sorted(
        p.name for p in pathTemplates.iterdir() if p.is_dir()
    )
    if not listTemplates:
        fnFailWith(f"no templates shipped in '{pathTemplates}'")
    for sName in listTemplates:
        if not (pathTemplates / sName / "container.conf").is_file():
            fnFailWith(f"template '{sName}' has no container.conf")
    print(f"  templates: {', '.join(listTemplates)}")


def fnCheckContainerContextIsUsable():
    """The build context must be present and be vaibify's own."""
    from vaibify.resources import fpathContainerImageRoot
    pathContext = fpathContainerImageRoot()
    for sRequired in ("Dockerfile", "entrypoint.sh", "vaibifyDo.py"):
        if not (pathContext / sRequired).is_file():
            fnFailWith(
                f"build context '{pathContext}' is missing "
                f"{sRequired}"
            )
    print(f"  container context: {pathContext}")


def fnCheckClientDigestResolves():
    """The hub must hash the vaibify-do this distribution ships.

    A stale in-container client is detected by comparing its digest
    with this one, so an empty or foreign digest would either warn
    every agent or none.
    """
    import hashlib
    from vaibify.gui import agentClientFreshness
    from vaibify.resources import fpathContainerImageRoot
    sDigest = agentClientFreshness.fsShippedClientDigest()
    sExpected = hashlib.sha256(
        (fpathContainerImageRoot() / "vaibifyDo.py").read_bytes(),
    ).hexdigest()
    if sDigest != sExpected:
        fnFailWith(
            f"the hub's vaibify-do digest '{sDigest}' is not the sha256 "
            f"of the packaged vaibifyDo.py ('{sExpected}')"
        )
    print(f"  vaibify-do digest: {sDigest}")


def fnCheckPreparedContextIsComplete(pathScratch):
    """Assemble a real build context and check nothing staged is absent.

    Spot-checking three files in the shipped tree is not enough: the
    context the daemon receives is *assembled*, and the first version
    of this script passed a distribution whose assembled context was
    missing five of six agent documents. The only way to see that is
    to run the assembly.

    Every source that ``COPY`` names in a Dockerfile must exist in the
    result, and every curated doc must have been staged rather than
    skipped with a warning.
    """
    from vaibify.cli import commandBuild
    from vaibify.cli.configLoader import fsDockerDir
    from vaibify.config.projectConfig import ProjectConfig

    commandBuild._S_BUILD_STAGING_DIRECTORY = str(pathScratch / "build")
    configProject = ProjectConfig(sProjectName="distributionCheck")
    sStagedDir = commandBuild.fsStageBuildContext(
        configProject, fsDockerDir(),
    )
    commandBuild.fnPrepareBuildContext(configProject, sStagedDir)
    pathStaged = pathlib.Path(sStagedDir)

    listMissingDocs = [
        sDestName for _sSource, sDestName in commandBuild.T_STAGED_DOCS
        if not (pathStaged / "docs-staged" / sDestName).is_file()
    ]
    if listMissingDocs:
        fnFailWith(
            f"the assembled build context is missing curated docs "
            f"{listMissingDocs}; a container built from this "
            f"distribution would ship a doc-map skill pointing at "
            f"files that are not there"
        )

    listMissingCopy = sorted({
        sSource
        for pathDockerfile in sorted(pathStaged.glob("Dockerfile*"))
        for sSource in _flistCopySources(pathDockerfile.read_text())
        if not (pathStaged / sSource).exists()
    })
    if listMissingCopy:
        fnFailWith(
            f"Dockerfile COPY sources absent from the assembled "
            f"context: {listMissingCopy}"
        )
    print(
        f"  build context assembles: "
        f"{len(commandBuild.T_STAGED_DOCS)} curated docs, every COPY "
        f"source present"
    )


def _flistCopySources(sDockerfile):
    """Return the literal COPY source paths named in a Dockerfile."""
    import re

    listSources = []
    for sLine in sDockerfile.splitlines():
        matchCopy = re.match(r"\s*COPY\s+(?!--from)(.*)", sLine)
        if not matchCopy:
            continue
        saTokens = [
            sToken for sToken in matchCopy.group(1).split()
            if not sToken.startswith("--")
        ]
        listSources.extend(
            sToken for sToken in saTokens[:-1]
            if "*" not in sToken and "$" not in sToken
        )
    return listSources


def fnCheckShellCompletionsResolve():
    """Tab completion must find its scripts in the installation.

    ``_fsCompletionsDirectory`` reads ``<package>/completions``. The
    scripts sat at the repository root instead, so this returned a
    path that existed in no installation *and no checkout* — shell
    completion had never worked for anyone, and first-run setup wrote
    a permanent marker saying it had.
    """
    from vaibify.install.shellSetup import (
        _fsCompletionPathForShell, _fsCompletionsDirectory,
    )
    sDirectory = _fsCompletionsDirectory()
    if not pathlib.Path(sDirectory).is_dir():
        fnFailWith(f"completions directory missing: {sDirectory}")
    for sShellName in ("bash", "zsh"):
        if not _fsCompletionPathForShell(sShellName):
            fnFailWith(
                f"no completion script resolved for {sShellName} in "
                f"{sDirectory}"
            )
    print(f"  shell completions: {sDirectory}")


def fnCheckDashboardAssetsArePresent():
    """The GUI cannot render without its static assets."""
    from importlib import resources
    pathStatic = (
        pathlib.Path(str(resources.files("vaibify"))) / "gui" / "static"
    )
    for sRequired in ("index.html", "vendor/xterm.min.js"):
        if not (pathStatic / sRequired).is_file():
            fnFailWith(f"static asset missing: {sRequired}")
    print(f"  dashboard assets: {pathStatic}")



def fnCheckThirdPartyNotices(pathSourceRoot=None):
    """Require shipped notices and the exact selected source inventory."""
    from importlib import resources
    try:
        baNotice = resources.files("vaibify").joinpath("docs").joinpath(
            "thirdPartyNotices.md").read_bytes()
    except OSError as errorNotice:
        fnFailWith(f"third-party notices are missing or unreadable: {errorNotice}")
    tRequiredText = (b"# Third-party notices for the Rust journal helper\n",
                  b"Cargo.lock SHA-256:", b"Apache-2.0", b"MIT", b"Unlicense", b"Unicode-3.0")
    if not all(baText in baNotice for baText in tRequiredText):
        fnFailWith("third-party notices lack the locked inventory or required license texts")
    if pathSourceRoot is not None:
        try:
            baExpected = (pathSourceRoot / "vaibify" / "docs" / "thirdPartyNotices.md").read_bytes()
        except OSError as errorNotice:
            fnFailWith(f"the selected source notice is missing or unreadable: {errorNotice}")
        if baNotice != baExpected:
            fnFailWith("installed third-party notices differ from the selected source inventory")
    print("  third-party notices SHA-256: " + hashlib.sha256(baNotice).hexdigest())


def fnCheckConsoleScriptRuns():
    """``vaibify`` and ``vaib`` must be on PATH and answer --version."""
    for sCommand in ("vaibify", "vaib"):
        resultProcess = subprocess.run(
            [sCommand, "--version"], capture_output=True, text=True,
        )
        if resultProcess.returncode != 0:
            fnFailWith(
                f"'{sCommand} --version' exited "
                f"{resultProcess.returncode}: {resultProcess.stderr}"
            )
    print(f"  console scripts: {resultProcess.stdout.strip()}")


def fnCheckInitScaffoldsAProject(pathScratch):
    """``vaibify init --template`` must produce a usable project."""
    pathProject = pathScratch / "installCheckProject"
    pathProject.mkdir(parents=True, exist_ok=True)
    resultProcess = subprocess.run(
        ["vaibify", "init", "--template", "sandbox"],
        cwd=str(pathProject), capture_output=True, text=True,
    )
    if resultProcess.returncode != 0:
        fnFailWith(
            f"'vaibify init --template sandbox' exited "
            f"{resultProcess.returncode}:\n{resultProcess.stdout}\n"
            f"{resultProcess.stderr}"
        )
    if not (pathProject / "vaibify.yml").is_file():
        fnFailWith("'vaibify init' wrote no vaibify.yml")
    print(f"  init scaffolded: {pathProject / 'vaibify.yml'}")


def fnCheckWorkflowTemplateRuns(pathScratch):
    """The shipped example workflow must execute and draw its figure.

    A template whose steps cannot run is worse than no template: it is
    the first thing a new user clicks Run on. The shipped one declared
    two scripts that did not exist and two step directories the slug
    contract forbids, and no check noticed because nothing ever
    executed a template.
    """
    import json

    pathProject = pathScratch / "workflowRun"
    pathProject.mkdir(parents=True, exist_ok=True)
    resultProcess = subprocess.run(
        ["vaibify", "init", "--template", "workflow"],
        cwd=str(pathProject), capture_output=True, text=True,
    )
    if resultProcess.returncode != 0:
        fnFailWith(
            f"'vaibify init --template workflow' exited "
            f"{resultProcess.returncode}: {resultProcess.stderr}"
        )
    fnCheckNoBytecodeLeaksIntoNewProjects(pathProject)
    pathProjectFile = fpathRequireDiscoverableProjectFile(pathProject)
    dictWorkflow = json.loads(pathProjectFile.read_text())
    fnRunEveryStep(pathProject, dictWorkflow)


def fpathRequireDiscoverableProjectFile(pathProject):
    """Return the scaffolded Project file, or fail if nothing can open it.

    Reading the file init wrote proves only that init wrote a file.
    Discovery scans ``.vaibify/projects`` (and the legacy
    ``.vaibify/workflows``); a Project anywhere else is one the
    dashboard cannot list and ``vaibify run`` cannot resolve, which is
    exactly what every scaffold was until 2026-07-28.
    """
    listCandidates = sorted(
        list((pathProject / ".vaibify" / "projects").glob("*.json"))
        + list((pathProject / ".vaibify" / "workflows").glob("*.json"))
    )
    if not listCandidates:
        listWritten = sorted(
            str(pathItem.relative_to(pathProject))
            for pathItem in pathProject.rglob("*.json")
        )
        fnFailWith(
            "'vaibify init --template workflow' scaffolded no Project "
            "where discovery looks (.vaibify/projects/*.json); it "
            f"wrote: {listWritten or 'no JSON at all'}"
        )
    print("  scaffolded Project is where discovery looks")
    return listCandidates[0]


def fnRunEveryStep(pathProject, dictWorkflow):
    """Execute each step's commands in order, resolving its tokens."""
    sPlotDirectory = str(
        pathProject / dictWorkflow.get("sPlotDirectory", "Plot")
    )
    dictTokens = {
        "{sPlotDirectory}": sPlotDirectory,
        "{sFigureType}": dictWorkflow.get("sFigureType", "pdf"),
    }
    for dictStep in dictWorkflow["listSteps"]:
        pathStep = pathProject / dictStep["sDirectory"]
        for sCommand in (
            dictStep["saDataCommands"] + dictStep["saPlotCommands"]
        ):
            fnRunStepCommand(sCommand, dictTokens, pathStep)
        for sOutput in dictStep["saOutputDataFiles"]:
            sStem = pathlib.Path(sOutput).stem
            sToken = "{step:%s.%s}" % (dictStep["sStepId"], sStem)
            dictTokens[sToken] = str(pathStep / sOutput)
    sFigure = sPlotDirectory + "/histogram." + dictTokens["{sFigureType}"]
    if not pathlib.Path(sFigure).is_file():
        fnFailWith(f"the example workflow drew no figure at {sFigure}")
    print(f"  example workflow ran: {sFigure}")


def fnRunStepCommand(sCommand, dictTokens, pathStep):
    """Resolve a command's tokens and run it in its step directory."""
    for sToken, sValue in dictTokens.items():
        sCommand = sCommand.replace(sToken, sValue)
    saCommand = [sys.executable] + sCommand.split()[1:]
    resultProcess = subprocess.run(
        saCommand, cwd=str(pathStep), capture_output=True, text=True,
    )
    if resultProcess.returncode != 0:
        fnFailWith(
            f"step command failed in '{pathStep.name}': {sCommand}\n"
            f"{resultProcess.stdout}\n{resultProcess.stderr}"
        )


def fnCheckNoBytecodeLeaksIntoNewProjects(pathProject):
    """A scaffolded project must not inherit site-packages bytecode.

    pip byte-compiles the shipped template scripts at install time, so
    a verbatim copy seeds every new project with ``__pycache__``
    directories full of ``.pyc`` files stamped with site-packages
    paths.
    """
    listStray = sorted(
        str(p.relative_to(pathProject))
        for p in pathProject.rglob("__pycache__")
    )
    if listStray:
        fnFailWith(
            f"scaffolded projects contain copied bytecode: {listStray}"
        )
    print("  no bytecode copied into scaffolded projects")


def fnIsolateRegistryHome(pathScratch):
    """Point HOME at the scratch tree so the checks cannot share state.

    ``vaibify init`` registers the project it scaffolds in
    ``~/.vaibify/registry.json``. The release lane installs the sdist and
    the wheel as two steps of ONE job, so both ran against the same real
    registry: the first registered a project named `sandbox`, the second
    scaffolded that same name somewhere else, and the duplicate-name
    guard correctly refused it. Every one of the 24 test cells failed and
    the wheel was never at fault -- the check was contaminating itself,
    and reversing the two steps would have moved the failure to the sdist.

    Nothing caught it for five weeks: the guard landed the day after the
    last release, and this lane runs only on a release.

    Isolating here rather than in the workflow also stops a developer who
    runs this locally from registering a `sandbox` project into their own
    registry, pointing at a temporary directory deleted moments later.
    """
    pathHome = pathScratch / "isolatedHome"
    pathHome.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(pathHome)


def main():
    """Run every check, or exit non-zero at the first failure."""
    import argparse
    import tempfile
    import checkInstalledJournal
    parserArguments = argparse.ArgumentParser(description=__doc__)
    parserArguments.add_argument("--journal-wheel", type=pathlib.Path)
    parserArguments.add_argument("--journal-source-root", type=pathlib.Path)
    parserArguments.add_argument("--journal-latency", action="store_true")
    namespaceArguments = parserArguments.parse_args()
    if bool(namespaceArguments.journal_wheel) != bool(namespaceArguments.journal_source_root):
        parserArguments.error("--journal-wheel and --journal-source-root must be supplied together")
    if namespaceArguments.journal_latency and namespaceArguments.journal_source_root is None:
        parserArguments.error("--journal-latency requires the exact --journal-source-root and --journal-wheel")
    print("Checking the installed vaibify distribution ...")
    fnCheckPackageIsNotTheCheckout()
    fnCheckTemplatesAreUsable()
    fnCheckContainerContextIsUsable()
    fnCheckClientDigestResolves()
    fnCheckDashboardAssetsArePresent()
    fnCheckThirdPartyNotices(namespaceArguments.journal_source_root)
    fnCheckShellCompletionsResolve()
    fnCheckConsoleScriptRuns()
    with tempfile.TemporaryDirectory() as sScratch:
        pathScratch = pathlib.Path(sScratch)
        fnIsolateRegistryHome(pathScratch)
        if namespaceArguments.journal_latency:
            checkInstalledJournal.fnCheckJournalLatency(pathScratch, namespaceArguments.journal_source_root.resolve(),
                namespaceArguments.journal_wheel.resolve())
        checkInstalledJournal.fnCheckSelectedJournalProtocol()
        if namespaceArguments.journal_wheel is not None:
            checkInstalledJournal.fnCheckInstallationModes(pathScratch,
                namespaceArguments.journal_wheel.resolve(), namespaceArguments.journal_source_root.resolve())
            checkInstalledJournal.fnCheckInstalledBoundaryControls(pathScratch,
                namespaceArguments.journal_wheel.resolve(), namespaceArguments.journal_source_root.resolve())
        fnCheckInitScaffoldsAProject(pathScratch)
        fnCheckNoBytecodeLeaksIntoNewProjects(pathScratch / "installCheckProject")
        fnCheckWorkflowTemplateRuns(pathScratch)
        fnCheckPreparedContextIsComplete(pathScratch)
    print(
        "OK: every checked first-run path works in this "
        "distribution.\n"
        "    Not checked here: a real `docker build` against a live "
        "daemon.\n"
        "    That is the container-acceptance lane's job."
    )


if __name__ == "__main__":
    main()
