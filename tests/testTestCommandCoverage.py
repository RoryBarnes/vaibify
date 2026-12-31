"""Whether a declared test command runs a test file: proven, or not claimed.

A file no declared command runs holds its category at untested for
good, and the dashboard says so in a definite sentence. That sentence
is only honest when the commands were read correctly. The reader this
replaced split on spaces and kept words that began ``test_`` or
``tests/test_``, so ``pytest tests/`` covered nothing, a quoted absolute
path (which vaibify itself writes when a test is saved and run) matched
no file, and a ``file.py::test`` selector was kept whole and matched no
file either: three ways to call a file unrun while a command ran it.

The first version of the present reader took every word in a command
as the argument pytest receives, so a glob, ``$PWD``,
``PYTEST_ADDOPTS=``, ``-o addopts=`` and ``@file`` each called a file
undeclared that pytest collected.

Coverage is three-valued. Every case below states the command, the
file, and which of the three it must read, and the expected value is
what pytest does with that command line, not what the parser returns.
Where a form is one the shell or pytest rewrites, real pytest is run
as the hub runs a test command and asked what it collects.
"""

import os
import shutil
import subprocess
import sys

import pytest

from vaibify.gui.testCommandCoverage import (
    S_COVERAGE_DECLARED,
    S_COVERAGE_NOT_DECLARED,
    S_COVERAGE_UNKNOWN,
    fdictCoverageOfTestFiles,
    fsDescribeUnrunFiles,
    fsetTestFilesCommandsName,
)

S_REPOSITORY = "/workspace/DemoRepository"
S_FILE = "test_quantitative_stepOne.py"
S_OTHER = "test_quantitative.py"
S_INTEGRITY = "test_integrity_stepOne.py"


def _fsCoverage(sCommand, sFileName=S_FILE, sRepository=S_REPOSITORY):
    dictStep = {"sDirectory": "StepOne", "saTestCommands": [sCommand]}
    return fdictCoverageOfTestFiles(
        dictStep, [sFileName], sRepository)[sFileName]


# The independent oracle: real pytest, run as the hub runs a test
# command (``cd <step> && <command>`` under bash), collecting only.
_S_COLLECT_AS_THE_HUB_RUNS = (
    'pytest() { "$S_ORACLE_PYTHON" -m pytest --collect-only -q '
    '-p no:cacheprovider "$@"; }\n'
    'python() { shift 2; pytest "$@"; }\n'
    'cd "$S_ORACLE_STEP" && ')
_S_PASSING_TEST = "def test_ok():\n    assert True\n"


def _fsBuildStepOnDisk(tmp_path):
    """Write a real step holding both test files; return its directory."""
    pathStep = tmp_path / "DemoRepository" / "StepOne"
    (pathStep / "tests").mkdir(parents=True)
    for sName in (S_FILE, S_INTEGRITY):
        (pathStep / "tests" / sName).write_text(_S_PASSING_TEST)
    (pathStep / "more.txt").write_text("tests/" + S_FILE + "\n")
    (pathStep / "extra.ini").write_text(
        "[pytest]\naddopts = tests/" + S_FILE + "\n")
    (pathStep / "runTests.sh").write_text(
        '"$S_ORACLE_PYTHON" -m pytest --collect-only -q '
        "-p no:cacheprovider tests/" + S_FILE + "\n")
    return str(pathStep)


def _fbPytestCollects(sStepDirectory, sCommand, sFileName=S_FILE):
    """True when real pytest, given this command, collects the file."""
    dictEnvironment = {
        sKey: sValue for sKey, sValue in os.environ.items()
        if not sKey.startswith("PYTEST_")}
    dictEnvironment.update(
        S_ORACLE_PYTHON=sys.executable, S_ORACLE_STEP=sStepDirectory,
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    resultRun = subprocess.run(
        [shutil.which("bash") or "/bin/bash", "-c",
         _S_COLLECT_AS_THE_HUB_RUNS + sCommand],
        capture_output=True, text=True, env=dictEnvironment, timeout=300)
    return sFileName + "::test_ok" in resultRun.stdout


@pytest.mark.falsification
def testADirectoryCoversEveryFileUnderIt():
    """``pytest tests/`` runs every test file in the folder.

    Kills: comparing a command's path with the file alone, so a
    directory covered nothing.
    """
    assert _fsCoverage("pytest tests/") == S_COVERAGE_DECLARED
    assert _fsCoverage("python3 -m pytest tests -q") == S_COVERAGE_DECLARED
    assert _fsCoverage("pytest .") == S_COVERAGE_DECLARED


@pytest.mark.falsification
def testACommandThatNamesNoPathCoversEveryFile():
    """A bare ``pytest`` collects from the step directory downward.

    Kills: reading a command with no path as covering nothing.
    """
    assert _fsCoverage("pytest") == S_COVERAGE_DECLARED
    assert _fsCoverage("python -m pytest -q") == S_COVERAGE_DECLARED


@pytest.mark.falsification
def testAQuotedAbsolutePathIsOneArgument():
    """The command vaibify writes after save-and-run names its file.

    Kills: splitting a command on spaces, which leaves the quotes on
    the path.
    """
    sCommand = (
        "python -m pytest '" + S_REPOSITORY + "/StepOne/tests/" + S_FILE
        + "' -v")
    assert _fsCoverage(sCommand) == S_COVERAGE_DECLARED
    assert _fsCoverage(sCommand, S_OTHER) == S_COVERAGE_NOT_DECLARED


@pytest.mark.falsification
def testASelectorCountsAsItsFile():
    """``file.py::test`` runs part of that file, so a command does run it.

    Kills: keeping the selector on the path, which then matches no file.
    """
    assert _fsCoverage(
        "pytest tests/" + S_FILE + "::test_benchmark") == S_COVERAGE_DECLARED


@pytest.mark.falsification
def testACommandVaibifyCannotReadIsUnknownNeverNotDeclared():
    """A script, a build tool or a shell pipeline proves nothing either way.

    Kills: treating a command that was not understood as covering
    nothing, which earns a file the definite sentence.
    """
    for sCommand in ("bash runTests.sh", "make test",
                     "cd tests && pytest", "python tests/" + S_FILE,
                     "pytest tests/ | tee log.txt", "pytest 'unclosed"):
        assert _fsCoverage(sCommand) == S_COVERAGE_UNKNOWN, sCommand


@pytest.mark.falsification
def testAnOptionThatSelectsTestsMakesTheCommandUnknown():
    """``-k``, ``-m`` and ``--deselect`` may run a file, part of it, or none.

    Kills: skipping over an option outside the harmless vocabulary.
    """
    for sOption in ("-k benchmark", "-m slow", "--deselect tests/x.py",
                    "--ignore=tests/" + S_FILE, "--collect-only"):
        assert _fsCoverage(
            "pytest " + sOption + " tests/") == S_COVERAGE_UNKNOWN, sOption


@pytest.mark.falsification
def testAShellExpansionIsNeverReadAsALiteralPath(tmp_path):
    """A glob, a brace list, a variable or a tilde is what the shell makes it.

    The shell rewrites these words before pytest starts, so the words
    in the command are not the paths pytest is given. Real pytest
    collects the file under every form below.

    Kills: reading an expansion character as part of a literal path,
    which matched no file and earned the definite sentence.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    for sCommand in (
            "python -m pytest tests/test_*.py",
            "pytest tests/test_quant*.py tests/test_integ*.py",
            "pytest tests/test_quantitative_step?ne.py",
            "pytest tests/test_quantitative_step[O]ne.py",
            "pytest tests/test_{integrity,quantitative}_stepOne.py",
            "pytest $PWD/tests", "pytest ~+/tests"):
        assert _fbPytestCollects(sStep, sCommand), sCommand
        assert _fsCoverage(sCommand) == S_COVERAGE_UNKNOWN, sCommand


@pytest.mark.falsification
def testARelativePathIsPlacedFromTheStepDirectory(tmp_path):
    """``../StepOne/tests``, read from the step directory, is its tests folder.

    Kills: comparing a path that climbs out of the step and back in
    without placing it, so it covered nothing.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    for sCommand in ("pytest ../StepOne/tests", "pytest tests/../tests",
                     "pytest ../StepOne/tests/" + S_FILE):
        assert _fbPytestCollects(sStep, sCommand), sCommand
        assert _fsCoverage(sCommand) == S_COVERAGE_DECLARED, sCommand
    sElsewhere = "pytest ../StepOne/tests/" + S_INTEGRITY
    assert not _fbPytestCollects(sStep, sElsewhere)
    assert _fsCoverage(sElsewhere) == S_COVERAGE_NOT_DECLARED
    assert _fsCoverage(
        "pytest ../StepOne/tests", sRepository="") == S_COVERAGE_UNKNOWN


@pytest.mark.falsification
def testAnEnvironmentPrefixThatAddsArgumentsIsNotReadPast(tmp_path):
    """``PYTEST_ADDOPTS=`` before the command hands pytest more arguments.

    Kills: reading every assignment before the command as harmless.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    sCommand = (
        "PYTEST_ADDOPTS=tests/" + S_FILE + " pytest tests/" + S_INTEGRITY)
    assert _fbPytestCollects(sStep, sCommand)
    assert _fsCoverage(sCommand) == S_COVERAGE_UNKNOWN


@pytest.mark.falsification
def testAnOptionThatAddsArgumentsMakesTheCommandUnknown(tmp_path):
    """``-o``, ``-c`` and ``--rootdir`` can change what pytest is told to run.

    Whether one does depends on the pytest that reads it: an
    ``addopts`` given by ``-o`` is applied from pytest 9.0 on and
    ignored before, and vaibify cannot know which pytest a container
    holds. The command is unknown either way; real pytest is asked
    only where it applies the option.

    Kills: listing an option that can add paths among the harmless ones.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    bOverrideAddsArguments = getattr(
        pytest, "version_tuple", (0, 0))[:2] >= (9, 0)
    for sOption, bPytestAddsThePath in (
            ("-o addopts=tests", bOverrideAddsArguments),
            ("-c extra.ini", True)):
        sCommand = "pytest " + sOption + " tests/" + S_INTEGRITY
        if bPytestAddsThePath:
            assert _fbPytestCollects(sStep, sCommand), sCommand
        assert _fsCoverage(sCommand) == S_COVERAGE_UNKNOWN, sCommand
    for sOption in ("--rootdir .", "--rootdir=.", "--pyargs",
                    "--override-ini addopts=tests"):
        assert _fsCoverage(
            "pytest " + sOption + " tests/" + S_INTEGRITY) == (
            S_COVERAGE_UNKNOWN), sOption


@pytest.mark.falsification
def testOnlyAPluginSwitchedOffIsReadPast():
    """``-p no:name`` removes a plugin; ``-p name`` loads code that may collect.

    Kills: reading every ``-p`` value as harmless.
    """
    assert _fsCoverage(
        "pytest -p no:cacheprovider tests/" + S_INTEGRITY) == (
        S_COVERAGE_NOT_DECLARED)
    assert _fsCoverage(
        "pytest -p extraPlugin tests/" + S_INTEGRITY) == S_COVERAGE_UNKNOWN


@pytest.mark.falsification
def testAnArgumentsFileMakesTheCommandUnknown(tmp_path):
    """``@file`` makes pytest read more arguments from that file.

    Kills: reading ``@file`` as one more path that names no test file.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    sCommand = "pytest tests/" + S_INTEGRITY + " @more.txt"
    if getattr(pytest, "version_tuple", (0, 0))[:2] >= (8, 2):
        assert _fbPytestCollects(sStep, sCommand)
    assert _fsCoverage(sCommand) == S_COVERAGE_UNKNOWN


@pytest.mark.falsification
def testASecondLineIsAnotherCommandAndACommentIsNoArgument(tmp_path):
    """A newline starts another command, and ``#`` ends the one it is in.

    Kills: letting ``shlex`` fold a second line into the first
    command's arguments, where a script reads as a path covering
    nothing.
    """
    sStep = _fsBuildStepOnDisk(tmp_path)
    sTwoLines = "pytest tests/" + S_INTEGRITY + "\nbash runTests.sh"
    assert _fbPytestCollects(sStep, sTwoLines)
    assert _fsCoverage(sTwoLines) == S_COVERAGE_UNKNOWN
    sCommented = "pytest tests/" + S_INTEGRITY + " # tests/" + S_FILE
    assert not _fbPytestCollects(sStep, sCommented)
    assert _fsCoverage(sCommented) == S_COVERAGE_UNKNOWN


def testHarmlessOptionsAndTheirValuesAreReadPast():
    assert _fsCoverage(
        "pytest -q -x --tb short -p no:cacheprovider -rA --maxfail=2 "
        "tests/" + S_FILE) == S_COVERAGE_DECLARED
    assert _fsCoverage(
        "pytest -q --tb short tests/test_other.py") == (
        S_COVERAGE_NOT_DECLARED)


def testEnvironmentAssignmentsBeforeTheCommandAreReadPast():
    assert _fsCoverage(
        "SEED=7 python3 -m pytest tests/" + S_FILE) == S_COVERAGE_DECLARED


def testAFileNoUnderstoodCommandCoversIsNotDeclared():
    """The definite answer needs every command understood and none covering."""
    assert _fsCoverage(
        "python3 -m pytest tests/" + S_FILE, S_OTHER) == (
        S_COVERAGE_NOT_DECLARED)
    dictStep = {"sDirectory": "StepOne", "saTestCommands": []}
    assert fdictCoverageOfTestFiles(dictStep, [S_OTHER], S_REPOSITORY) == {
        S_OTHER: S_COVERAGE_NOT_DECLARED}


def testACoveringCommandWinsOverOneThatCannotBeRead():
    dictStep = {"sDirectory": "StepOne", "saTestCommands": [
        "bash runTests.sh", "pytest tests/" + S_FILE]}
    assert fdictCoverageOfTestFiles(
        dictStep, [S_FILE, S_OTHER], S_REPOSITORY) == {
            S_FILE: S_COVERAGE_DECLARED, S_OTHER: S_COVERAGE_UNKNOWN}


def testAPathThatCannotBePlacedIsOnlyAMaybe():
    """A bare name, or an absolute path with no known repository, proves nothing."""
    assert _fsCoverage("pytest " + S_FILE) == S_COVERAGE_UNKNOWN
    sAbsolute = "pytest " + S_REPOSITORY + "/StepOne/tests/" + S_FILE
    assert _fsCoverage(sAbsolute, sRepository="") == S_COVERAGE_UNKNOWN
    assert _fsCoverage(sAbsolute, S_OTHER, sRepository="") == (
        S_COVERAGE_NOT_DECLARED)
    assert _fsCoverage(
        "pytest " + S_REPOSITORY, sRepository="") == S_COVERAGE_UNKNOWN


def testAPathElsewhereCoversNothingHere():
    assert _fsCoverage(
        "pytest /elsewhere/tests/" + S_FILE) == S_COVERAGE_NOT_DECLARED
    assert _fsCoverage("pytest ../OtherStep/tests") == S_COVERAGE_NOT_DECLARED
    assert _fsCoverage("pytest " + S_REPOSITORY) == S_COVERAGE_DECLARED


def testATemplatedStepDirectoryPlacesNoAbsolutePath():
    dictStep = {"sDirectory": "{sRunDirectory}/StepOne", "saTestCommands": [
        "pytest " + S_REPOSITORY + "/StepOne/tests/" + S_FILE]}
    assert fdictCoverageOfTestFiles(dictStep, [S_FILE], S_REPOSITORY) == {
        S_FILE: S_COVERAGE_UNKNOWN}


def testTheNamedFilesAreThoseUnderstoodCommandsNameOutright():
    dictStep = {"dictTests": {
        "dictIntegrity": {"saCommands": ["pytest tests/test_integrity.py -v"]},
        "dictQualitative": {"saCommands": [
            "pytest 'tests/test_qualitative.py::test_shape'",
            "bash tests/test_wrapper.py"]},
    }}
    assert fsetTestFilesCommandsName(dictStep) == {
        "test_integrity.py", "test_qualitative.py"}
    assert fsetTestFilesCommandsName({}) == set()


def testTheSentencesAgreeInNumberAndNeverMixTheirClaims():
    assert fsDescribeUnrunFiles("integrity", None) == ""
    assert fsDescribeUnrunFiles("integrity", {
        "listUndeclaredFiles": ["test_integrity.py", "test_integrity_b.py"],
        "listCoverageUnknownFiles": []}) == (
        "test_integrity.py and test_integrity_b.py are in this step's "
        "tests folder but none of the step's test commands names them, "
        "so the integrity tests cannot pass. Delete them if they are "
        "obsolete, or add them to the step's test commands.")
    sBoth = fsDescribeUnrunFiles("integrity", {
        "listUndeclaredFiles": ["test_integrity.py"],
        "listCoverageUnknownFiles": ["test_integrity_b.py"]})
    assert sBoth.startswith("test_integrity.py is in this step's tests folder")
    assert "test_integrity_b.py has no current result, and vaibify cannot" in (
        sBoth)
