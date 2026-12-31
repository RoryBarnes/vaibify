"""Vaibify builds tests from JSON that was encoded twice, and they pass.

Some tools write their JSON output as ``json.dumps(json.dumps(...))``:
the file holds one JSON string whose text is the real object. The
quantitative tests' loader already decoded that second layer, but the
generator and the qualitative template did not. To them the file was
a bare string, so the generator found no values and no keys and fell
through to the language-model fallback (researcher-reported). Vaibify
could test such a file but could not create the tests.

Each test here runs the real introspection program over a real
doubly encoded file, builds the standards with the generator's own
functions, writes the real templates beside them, and runs the
generated tests with real pytest, whose verdict is the oracle. The
expected values are read off the fixture by eye.
"""

import json
import os
import subprocess
import sys

import pytest

from vaibify.gui import testGenerator
from vaibify.gui.introspectionScript import (
    _flistParseIntrospectionOutput,
    _fsBuildIntrospectionScript,
)


DICT_RESULT = {"fMeanFlux": 2.5, "iSamples": 400, "sStatus": "converged"}
S_FILE_NAME = "results.json"


def _fsDoublyEncoded(dictValue):
    return json.dumps(json.dumps(dictValue))


def _fsBuildStep(tmp_path, sText):
    pathStep = tmp_path / "DemoStep"
    (pathStep / "tests").mkdir(parents=True)
    (pathStep / S_FILE_NAME).write_text(sText, encoding="utf-8")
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


@pytest.mark.falsification
def testTheGeneratorReadsTheValuesAndKeysUnderTheSecondLayer(tmp_path):
    """Kills: the introspection reading a doubly encoded file as one string."""
    sStep = _fsBuildStep(tmp_path, _fsDoublyEncoded(DICT_RESULT))
    dictReport = _flistIntrospect(sStep)[0]
    assert dictReport["listJsonTopKeys"] == [
        "fMeanFlux", "iSamples", "sStatus"]
    dictValues = {dictBenchmark["sAccessPath"]: dictBenchmark["fValue"]
                  for dictBenchmark in dictReport["listBenchmarks"]}
    assert dictValues == {"key:fMeanFlux": 2.5, "key:iSamples": 400.0}


def testTheGeneratedQuantitativeTestsPassOnTheFile(tmp_path):
    sStep = _fsBuildStep(tmp_path, _fsDoublyEncoded(DICT_RESULT))
    dictStandards = testGenerator._fdictBuildQuantitativeStandards(
        _flistIntrospect(sStep), 1e-6)
    assert len(dictStandards["listStandards"]) == 2
    sTests = os.path.join(sStep, "tests")
    _fnWrite(os.path.join(sTests, "quantitative_standards_demo.json"),
             json.dumps(dictStandards))
    _fnWrite(os.path.join(sTests, "test_quantitative_demo.py"),
             testGenerator.fsBuildQuantitativeTestCode())
    assert _fsRunPytest(sStep, "test_quantitative_demo.py").startswith(
        "2 passed")


@pytest.mark.falsification
def testTheGeneratedQualitativeTestPassesAndNoticesALostKey(tmp_path):
    """Kills: the qualitative template reading the file as one string."""
    sStep = _fsBuildStep(tmp_path, _fsDoublyEncoded(DICT_RESULT))
    dictStandards = testGenerator._fdictBuildQualitativeStandards(
        _flistIntrospect(sStep))
    assert dictStandards["listStandards"][0]["listExpectedJsonKeys"] == [
        "fMeanFlux", "iSamples", "sStatus"]
    sTests = os.path.join(sStep, "tests")
    _fnWrite(os.path.join(sTests, "qualitative_standards_demo.json"),
             json.dumps(dictStandards))
    _fnWrite(os.path.join(sTests, "test_qualitative_demo.py"),
             testGenerator.fsBuildQualitativeTestCode())
    assert _fsRunPytest(sStep, "test_qualitative_demo.py").startswith(
        "1 passed")
    dictLost = {k: v for k, v in DICT_RESULT.items() if k != "sStatus"}
    _fnWrite(os.path.join(sStep, S_FILE_NAME), _fsDoublyEncoded(dictLost))
    assert _fsRunPytest(sStep, "test_qualitative_demo.py").startswith(
        "1 failed")


def testOrdinaryJsonIsReadAsBefore(tmp_path):
    sStep = _fsBuildStep(tmp_path, json.dumps(DICT_RESULT))
    dictReport = _flistIntrospect(sStep)[0]
    assert dictReport["listJsonTopKeys"] == [
        "fMeanFlux", "iSamples", "sStatus"]


def testAJsonStringThatIsNotJsonStaysAString(tmp_path):
    sStep = _fsBuildStep(tmp_path, json.dumps("just a sentence"))
    dictReport = _flistIntrospect(sStep)[0]
    assert dictReport["listJsonTopKeys"] == []
    assert dictReport["listBenchmarks"] == []
