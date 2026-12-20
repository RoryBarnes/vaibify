"""Whether a declared test command runs a test file: proven, or not claimed.

A file no declared command runs holds its category at untested for
good, and the dashboard says so in a definite sentence. That sentence
is only honest when the commands were read correctly. The reader this
replaced split on spaces and kept words that began ``test_`` or
``tests/test_``, so ``pytest tests/`` covered nothing, a quoted absolute
path (which vaibify itself writes when a test is saved and run) matched
no file, and a ``file.py::test`` selector was kept whole and matched no
file either: three ways to call a file unrun while a command ran it.

Coverage is three-valued. Every case below states the command, the
file, and which of the three it must read, and the expected value is
what pytest does with that command line, not what the parser returns.
"""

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


def _fsCoverage(sCommand, sFileName=S_FILE, sRepository=S_REPOSITORY):
    dictStep = {"sDirectory": "StepOne", "saTestCommands": [sCommand]}
    return fdictCoverageOfTestFiles(
        dictStep, [sFileName], sRepository)[sFileName]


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
    nothing, which earns a file the definite "no test command runs it".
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
        "tests folder but no test command runs them, so the integrity "
        "tests cannot pass. Delete them if they are obsolete, or add "
        "them to the step's test commands.")
    sBoth = fsDescribeUnrunFiles("integrity", {
        "listUndeclaredFiles": ["test_integrity.py"],
        "listCoverageUnknownFiles": ["test_integrity_b.py"]})
    assert sBoth.startswith("test_integrity.py is in this step's tests folder")
    assert "test_integrity_b.py has no current result, and vaibify cannot" in (
        sBoth)
