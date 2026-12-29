"""Vaibify builds tests from a JSON file whose top level is a list.

The generator read a JSON file only when its top level was an object.
A file holding a list of records was loaded and then not read at all,
so the generator found no keys and no numbers in it. It stated "The
outputs have no column names or JSON keys to check" as its reason for
the qualitative category, which was false of every record in the file,
and the Level 1 gate counted that sentence as the category's answer
(researcher-reported).

Two things are held here. A list at the top of the file is read as the
same list under a key already was: the keys every record carries are
its names, and every number in every record is compared. And keys in a
layout the generator still cannot read are never called absent: the
category gets a named error and no reason, so it stays unanswered.

Each test runs the real introspection program over a real file, builds
the standards with the generator's own functions, and where a
generated test is involved runs it with real pytest, whose verdict is
the oracle. The expected values are read off the fixtures by eye.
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


S_FILE_NAME = "records.json"
S_NO_KEYS_REASON = "The outputs have no column names or JSON keys to check."
LIST_RECORDS = [
    {"sLabel": "first", "fValue": 1.5, "dictError": {"fLower": 0.25}},
    {"sLabel": "second", "fValue": 2.5, "dictError": {"fLower": 0.5},
     "sNote": "only this record has a note"},
    {"sLabel": "third", "fValue": 4.0, "dictError": {"fLower": 1.0}},
]
LIST_COMMON_KEYS = ["sLabel", "fValue", "dictError"]
DICT_RECORD_VALUES = {
    "key:0.fValue": 1.5, "key:0.dictError.fLower": 0.25,
    "key:1.fValue": 2.5, "key:1.dictError.fLower": 0.5,
    "key:2.fValue": 4.0, "key:2.dictError.fLower": 1.0,
}
LIST_NUMBERS = [1.5, 2.5, 4.0]
LIST_NESTED_RECORDS = [[{"sLabel": "first"}], [{"sLabel": "second"}]]


def _fsBuildStep(tmp_path, jsonValue):
    pathStep = tmp_path / "DemoStep"
    (pathStep / "tests").mkdir(parents=True)
    (pathStep / S_FILE_NAME).write_text(
        json.dumps(jsonValue), encoding="utf-8")
    return str(pathStep)


def _flistIntrospect(sStep):
    processRun = subprocess.run(
        [sys.executable, "-c",
         _fsBuildIntrospectionScript([S_FILE_NAME], sStep)],
        capture_output=True, text=True, timeout=120)
    assert processRun.returncode == 0, processRun.stderr
    return _flistParseIntrospectionOutput(processRun.stdout)


def _fnWrite(sPath, sText):
    with open(sPath, "w", encoding="utf-8") as fileOut:
        fileOut.write(sText)


def _fsRunPytest(sStep, sTestFile):
    dictEnvironment = {
        sKey: sValue for sKey, sValue in os.environ.items()
        if not sKey.startswith("PYTEST_")}
    dictEnvironment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    processRun = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/" + sTestFile, "-q",
         "-p", "no:cacheprovider"],
        cwd=sStep, capture_output=True, text=True, env=dictEnvironment,
        timeout=300)
    return (processRun.stdout.strip().splitlines() or [processRun.stderr])[-1]


def _fnWriteQuantitativeTest(sStep):
    """Write the generated quantitative test and its standards; return the count."""
    dictStandards = testGenerator._fdictBuildQuantitativeStandards(
        _flistIntrospect(sStep), 1e-6)
    sTests = os.path.join(sStep, "tests")
    _fnWrite(os.path.join(sTests, "quantitative_standards_demo.json"),
             json.dumps(dictStandards))
    _fnWrite(os.path.join(sTests, "test_quantitative_demo.py"),
             testGenerator.fsBuildQuantitativeTestCode())
    return len(dictStandards["listStandards"])


def _fnWriteQualitativeTest(sStep):
    dictStandards = testGenerator._fdictBuildQualitativeStandards(
        _flistIntrospect(sStep))
    sTests = os.path.join(sStep, "tests")
    _fnWrite(os.path.join(sTests, "qualitative_standards_demo.json"),
             json.dumps(dictStandards))
    _fnWrite(os.path.join(sTests, "test_qualitative_demo.py"),
             testGenerator.fsBuildQualitativeTestCode())
    return dictStandards


def _fdictValuesByAccessPath(dictReport):
    return {dictBenchmark["sAccessPath"]: dictBenchmark["fValue"]
            for dictBenchmark in dictReport["listBenchmarks"]}


# ------------------------------------------------- a list of records


@pytest.mark.falsification
def testTheGeneratorReadsTheKeysAndNumbersOfEveryRecord(tmp_path):
    """Kills: the introspection reading only a JSON file that is an object."""
    dictReport = _flistIntrospect(_fsBuildStep(tmp_path, LIST_RECORDS))[0]
    assert dictReport["listJsonTopKeys"] == LIST_COMMON_KEYS
    assert _fdictValuesByAccessPath(dictReport) == DICT_RECORD_VALUES
    assert dictReport["bHoldsUnreadNames"] is False


@pytest.mark.falsification
def testTheGeneratedQuantitativeTestPassesAndNoticesOneChangedNumber(tmp_path):
    """Kills: a record's path in a top-level list beginning with a dot."""
    sStep = _fsBuildStep(tmp_path, LIST_RECORDS)
    assert _fnWriteQuantitativeTest(sStep) == 6
    assert _fsRunPytest(sStep, "test_quantitative_demo.py").startswith(
        "6 passed")
    listChanged = json.loads(json.dumps(LIST_RECORDS))
    listChanged[1]["dictError"]["fLower"] = 0.5005
    _fnWrite(os.path.join(sStep, S_FILE_NAME), json.dumps(listChanged))
    assert _fsRunPytest(sStep, "test_quantitative_demo.py").startswith(
        "1 failed, 5 passed")


@pytest.mark.falsification
def testTheGeneratedQualitativeTestNoticesAKeyOneRecordLost(tmp_path):
    """Kills: the qualitative template reading only the first record's keys."""
    sStep = _fsBuildStep(tmp_path, LIST_RECORDS)
    dictStandards = _fnWriteQualitativeTest(sStep)
    assert dictStandards["listStandards"][0]["listExpectedJsonKeys"] == (
        LIST_COMMON_KEYS)
    assert _fsRunPytest(sStep, "test_qualitative_demo.py").startswith(
        "1 passed")
    listLost = json.loads(json.dumps(LIST_RECORDS))
    del listLost[2]["dictError"]
    _fnWrite(os.path.join(sStep, S_FILE_NAME), json.dumps(listLost))
    assert _fsRunPytest(sStep, "test_qualitative_demo.py").startswith(
        "1 failed")


# ------------------------------------------------- a list of numbers


@pytest.mark.falsification
def testAListOfNumbersIsReadWithNoKeyInItsPath(tmp_path):
    """Kills: a top-level list of numbers being addressed by an empty key."""
    sStep = _fsBuildStep(tmp_path, LIST_NUMBERS)
    dictValues = _fdictValuesByAccessPath(_flistIntrospect(sStep)[0])
    assert dictValues["index:0"] == 1.5
    assert dictValues["index:-1"] == 4.0
    assert dictValues["index:max"] == 4.0
    assert not [sPath for sPath in dictValues if sPath.startswith("key:")]
    iStandards = _fnWriteQuantitativeTest(sStep)
    assert _fsRunPytest(sStep, "test_quantitative_demo.py").startswith(
        f"{iStandards} passed")


def testAListThatHoldsNoRecordTrulyHasNoKeys(tmp_path):
    dictReport = _flistIntrospect(_fsBuildStep(tmp_path, LIST_NUMBERS))[0]
    assert dictReport["listJsonTopKeys"] == []
    assert dictReport["bHoldsUnreadNames"] is False
    dictPlan = deterministicTestWriter._fdictPlanQualitative(
        [dictReport], "/project/DemoStep")
    assert dictPlan["sNotApplicableReason"] == S_NO_KEYS_REASON
    assert dictPlan["sError"] == ""


# ------------------------------------- keys the generator cannot read


@pytest.mark.falsification
def testKeysInALayoutTheGeneratorCannotReadAreReportedUnread(tmp_path):
    """Kills: the introspection never saying a file holds keys it left unread."""
    dictReport = _flistIntrospect(
        _fsBuildStep(tmp_path, LIST_NESTED_RECORDS))[0]
    assert dictReport["listJsonTopKeys"] == []
    assert dictReport["bHoldsUnreadNames"] is True


@pytest.mark.falsification
def testKeysTheGeneratorCannotReadAreNeverCalledAbsent(tmp_path):
    """Kills: the generator stating "no keys" of a file whose keys it left unread."""
    listReports = _flistIntrospect(
        _fsBuildStep(tmp_path, LIST_NESTED_RECORDS))
    dictPlan = deterministicTestWriter._fdictPlanQualitative(
        listReports, "/project/DemoStep")
    assert dictPlan["sNotApplicableReason"] == ""


@pytest.mark.falsification
def testUnreadKeysLeaveANamedErrorAndNothingWritten(tmp_path):
    """Kills: unread keys yielding no error, so a placeholder test is written."""
    listReports = _flistIntrospect(
        _fsBuildStep(tmp_path, LIST_NESTED_RECORDS))
    # A bare object has no write or read method, so any use of the
    # connection raises: an errored category touches nothing.
    dictResult = deterministicTestWriter.fdictWriteAllDeterministicTests(
        object(), "container", "/project/DemoStep", listReports, 1e-6,
        False, "/project", "deterministic", {"qualitative"})
    dictCategory = dictResult["dictQualitative"]
    assert S_FILE_NAME in dictCategory["sError"]
    assert "cannot read the layout" in dictCategory["sError"]
    assert dictCategory["saCommands"] == []
    assert "sNotApplicableReason" not in dictCategory
