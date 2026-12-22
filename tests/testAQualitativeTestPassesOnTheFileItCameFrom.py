"""A generated qualitative test passes on the file it was generated from.

The qualitative test asks whether a step's outputs still carry the
names they carried when the tests were generated. Two programs have to
agree for that to mean anything: the introspection that records the
names, and the generated test that reads them back. They agreed for
three formats. For every other format the test looked for the names
among the tokens of the file's first line, so a test generated from a
file failed on that same file:

* a key-value report, whose names are the keys of its ``key = value``
  lines -- and whose ruler line of ``=`` characters was recorded as an
  EMPTY name;
* a whitespace table whose header sits below a comment line;
* a JSON-lines file, whose names are the keys of its first record;
* formats whose names are not text in the file at all (a BED file's
  conventional column names, a binary table), which no reader in the
  generated test can find.

Each test here runs the real introspection program over a real file,
builds the standards with the generator's own function, writes the real
template beside them, and runs the generated test with real pytest.
Pytest's verdict is the oracle; the expected names are read off the
fixture text by eye.
"""

import json
import os
import subprocess
import sys

import pytest

from vaibify.gui import deterministicTestWriter, testGenerator
from vaibify.gui.introspectionScript import (
    _flistParseIntrospectionOutput,
    _fsBuildIntrospectionScript,
)


S_KEYVALUE_REPORT = (
    "Fit summary\n"
    "==============================\n"
    "\n"
    "alpha = 1.5\n"
    "beta = 2.5e-03 (reference: 2.4e-03)\n"
    "label = converged\n")
S_COMMENTED_TABLE = (
    "# written by the demo step\n"
    "\n"
    "time flux\n"
    "0.0 1.0\n"
    "1.0 2.0\n")
S_JSON_LINES = (
    '{"time": 0.0, "flux": 1.0}\n'
    '{"time": 1.0, "flux": 2.0}\n')
S_BED_REGIONS = "chr1\t0\t10\nchr1\t20\t30\n"
S_FASTA_SEQUENCES = ">first sequence\nACGT\n>second\nACGTAC\n"
S_CSV_TABLE = "time,flux\n0.0,1.0\n1.0,2.0\n"


def _fsBuildStep(tmp_path, dictFiles):
    """Write a step directory holding the given output files."""
    pathStep = tmp_path / "DemoStep"
    (pathStep / "tests").mkdir(parents=True)
    for sFileName, sText in dictFiles.items():
        (pathStep / sFileName).write_text(sText, encoding="utf-8")
    return str(pathStep)


def _flistIntrospect(sStep, listFileNames):
    """Run the real introspection program over the step's files."""
    processRun = subprocess.run(
        [sys.executable, "-c",
         _fsBuildIntrospectionScript(listFileNames, sStep)],
        capture_output=True, text=True, timeout=120)
    assert processRun.returncode == 0, processRun.stderr
    return _flistParseIntrospectionOutput(processRun.stdout)


def _fdictGenerateQualitative(sStep, listFileNames):
    """Write the standards and the real template; return the standards."""
    dictStandards = testGenerator._fdictBuildQualitativeStandards(
        _flistIntrospect(sStep, listFileNames))
    sTests = os.path.join(sStep, "tests")
    with open(os.path.join(sTests, "qualitative_standards_demo.json"),
              "w", encoding="utf-8") as fileOut:
        json.dump(dictStandards, fileOut)
    with open(os.path.join(sTests, "test_qualitative_demo.py"),
              "w", encoding="utf-8") as fileOut:
        fileOut.write(testGenerator.fsBuildQualitativeTestCode())
    return dictStandards


def _fsRunGeneratedTest(sStep):
    """Run the generated test with real pytest; return its last line."""
    dictEnvironment = {
        sKey: sValue for sKey, sValue in os.environ.items()
        if not sKey.startswith("PYTEST_")}
    dictEnvironment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    processRun = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_qualitative_demo.py",
         "-q", "-p", "no:cacheprovider"],
        cwd=sStep, capture_output=True, text=True, env=dictEnvironment,
        timeout=300)
    return (processRun.stdout.strip().splitlines() or [processRun.stderr])[-1]


def _flistExpectedNames(dictStandards):
    return [dictStandard["listExpectedColumns"]
            for dictStandard in dictStandards["listStandards"]]


@pytest.mark.falsification
def testAKeyValueTestPassesOnTheFileItCameFrom(tmp_path):
    """The keys of a report are found among its keys, not its title.

    Kills: reading a key-value file's names from its first line.
    """
    sStep = _fsBuildStep(tmp_path, {"summary.txt": S_KEYVALUE_REPORT})
    dictStandards = _fdictGenerateQualitative(sStep, ["summary.txt"])
    assert dictStandards["listStandards"][0]["sFormat"] == "keyvalue"
    assert _fsRunGeneratedTest(sStep).startswith("1 passed")
    with open(os.path.join(sStep, "summary.txt"), "w",
              encoding="utf-8") as fileOut:
        fileOut.write(S_KEYVALUE_REPORT.replace("label = ", "status = "))
    assert _fsRunGeneratedTest(sStep).startswith("1 failed")


@pytest.mark.falsification
def testARulerLineAddsNoEmptyName(tmp_path):
    """A line of ``=`` characters is a ruler, and names nothing.

    ``alpha`` holds a number and is pinned by value in the quantitative
    standards, so the names expected here are the two whose values are
    not plain numbers.

    Kills: recording the empty text before a ruler line's first ``=``
    as a name the file must keep.
    """
    sStep = _fsBuildStep(tmp_path, {"summary.txt": S_KEYVALUE_REPORT})
    dictStandards = _fdictGenerateQualitative(sStep, ["summary.txt"])
    assert _flistExpectedNames(dictStandards) == [["beta", "label"]]


@pytest.mark.falsification
def testAWhitespaceHeaderBelowACommentIsFound(tmp_path):
    """The header is the first line that is neither blank nor a comment.

    Kills: reading a table's names from the file's first line whatever
    that line holds.
    """
    sStep = _fsBuildStep(tmp_path, {"table.dat": S_COMMENTED_TABLE})
    dictStandards = _fdictGenerateQualitative(sStep, ["table.dat"])
    assert _flistExpectedNames(dictStandards) == [["time", "flux"]]
    assert _fsRunGeneratedTest(sStep).startswith("1 passed")


@pytest.mark.falsification
def testAJsonLinesTestPassesOnTheFileItCameFrom(tmp_path):
    """The names of a JSON-lines file are the keys of its first record.

    Kills: reading a JSON-lines file's names by splitting its first
    line on spaces.
    """
    sStep = _fsBuildStep(tmp_path, {"records.jsonl": S_JSON_LINES})
    dictStandards = _fdictGenerateQualitative(sStep, ["records.jsonl"])
    assert _flistExpectedNames(dictStandards) == [["time", "flux"]]
    assert _fsRunGeneratedTest(sStep).startswith("1 passed")


@pytest.mark.falsification
def testAFormatTheTestCannotReadGetsNoExpectedNames(tmp_path):
    """Names the generated test cannot find are not asked of the file.

    A BED file's column names are a convention, written nowhere in it,
    and a FASTA file's sequence names follow a ``>``. The table beside
    them keeps its names, and the generated test passes.

    Kills: writing every introspected name as expected, whatever the
    format the generated test would have to read it from.
    """
    sStep = _fsBuildStep(tmp_path, {
        "regions.bed": S_BED_REGIONS, "sequences.fasta": S_FASTA_SEQUENCES,
        "table.csv": S_CSV_TABLE})
    dictStandards = _fdictGenerateQualitative(
        sStep, ["regions.bed", "sequences.fasta", "table.csv"])
    assert [dictStandard["sFileName"]
            for dictStandard in dictStandards["listStandards"]] == [
        "table.csv"]
    assert _fsRunGeneratedTest(sStep).startswith("1 passed")


@pytest.mark.falsification
def testNamesTheTestCannotReadAreNotCalledAbsent(tmp_path):
    """A step whose only names are unreadable is told so, by file.

    Kills: saying the outputs have no column names when they have names
    the generated test cannot read.
    """
    sStep = _fsBuildStep(tmp_path, {"regions.bed": S_BED_REGIONS})
    listReports = _flistIntrospect(sStep, ["regions.bed"])
    dictStandards = testGenerator._fdictBuildQualitativeStandards(listReports)
    assert dictStandards["listStandards"] == []
    sReason = deterministicTestWriter._fsQualitativeNotApplicableReason(
        listReports, dictStandards)
    assert sReason == (
        "The generated qualitative test cannot read the names in these "
        "outputs: regions.bed (bed).")


def testEveryFormatWhoseNamesAreExpectedHasAFixtureHere():
    """A format added to the readable set must be exercised above."""
    assert set(testGenerator.T_QUALITATIVE_NAME_FORMATS) == {
        "npz", "csv", "whitespace", "keyvalue", "jsonl"}


def testAnArchiveOfArraysStillPassesOnTheFileItCameFrom(tmp_path):
    import numpy as np
    sStep = _fsBuildStep(tmp_path, {})
    np.savez(os.path.join(sStep, "arrays.npz"),
             daTime=np.arange(3.0), daFlux=np.ones(3))
    dictStandards = _fdictGenerateQualitative(sStep, ["arrays.npz"])
    assert _flistExpectedNames(dictStandards) == [["daTime", "daFlux"]]
    assert _fsRunGeneratedTest(sStep).startswith("1 passed")
