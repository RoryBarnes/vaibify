"""Every reader of a step's JSON output agrees on a doubly-encoded file.

Some programs write JSON whose top-level value is a string that holds
JSON (``json.dumps(json.dumps(...))``). Three readers meet such a file,
and they disagreed about whether it can be read at all:

* the generated test's loader (``dataLoaders._ffLoadJsonValue``) and
  ``vaibify/testing/standards.py`` parse the string a second time;
* the container-side introspection program
  (``introspectionScript._fnBenchmarkJson``) did not: it loaded the
  file, found no object, and recorded nothing -- no benchmarks and no
  error -- so test generation could not say why it had derived nothing.

The introspection program is an f-string executed inside containers and
cannot import host code, so its copy of the rule is deliberate. These
tests run the real generated script over a real file, and bind the three
readers to the same answer. The expected keys and values come from the
fixture written here, never from a reader.
"""

import json
import subprocess
import sys

import pytest

from vaibify.gui.dataLoaders import ffLoadValue
from vaibify.gui.introspectionScript import (
    _flistParseIntrospectionOutput,
    _fsBuildIntrospectionScript,
)
from vaibify.testing import standards


S_DOUBLY_ENCODED_FILE = "summary.json"
DICT_FIXTURE_VALUES = {"alpha": 1.5, "beta": -2.25, "gamma": 3.0}


def _fnWriteDoublyEncodedFile(pathDirectory):
    sInner = json.dumps(DICT_FIXTURE_VALUES)
    (pathDirectory / S_DOUBLY_ENCODED_FILE).write_text(
        json.dumps(sInner), encoding="utf-8")


def _fdictIntrospect(pathDirectory):
    sScript = _fsBuildIntrospectionScript(
        [S_DOUBLY_ENCODED_FILE], str(pathDirectory))
    processRun = subprocess.run(
        [sys.executable, "-c", sScript], capture_output=True, text=True,
        timeout=120,
    )
    assert processRun.returncode == 0, processRun.stderr
    listReports = _flistParseIntrospectionOutput(processRun.stdout)
    assert len(listReports) == 1
    return listReports[0]


def _fdictValuesByKeyFromBenchmarks(listBenchmarks):
    return {
        dictBenchmark["sAccessPath"][len("key:"):]: dictBenchmark["fValue"]
        for dictBenchmark in listBenchmarks
    }


@pytest.mark.falsification
def testTheIntrospectorReadsADoublyEncodedJsonFile(tmp_path):
    """Kills: removing the introspector's second parse.

    One benchmark per key of the inner object, each with the value the
    fixture wrote, and the file's top-level keys reported.
    """
    _fnWriteDoublyEncodedFile(tmp_path)
    dictReport = _fdictIntrospect(tmp_path)
    assert dictReport["sError"] == ""
    assert dictReport["bLoadable"] is True
    assert sorted(dictReport["listJsonTopKeys"]) == sorted(DICT_FIXTURE_VALUES)
    assert _fdictValuesByKeyFromBenchmarks(
        dictReport["listBenchmarks"]) == DICT_FIXTURE_VALUES


def testAStringThatIsNotJsonIsAnErrorNotSilence(tmp_path):
    (tmp_path / S_DOUBLY_ENCODED_FILE).write_text(
        json.dumps("plain words"), encoding="utf-8")
    dictReport = _fdictIntrospect(tmp_path)
    assert dictReport["sError"], dictReport
    assert dictReport["listBenchmarks"] == []


def testTheThreeJsonReadersAgreeOnADoublyEncodedFile(tmp_path, capsys):
    """Same file, same answer, from every reader vaibify has."""
    _fnWriteDoublyEncodedFile(tmp_path)
    dictFromIntrospector = _fdictValuesByKeyFromBenchmarks(
        _fdictIntrospect(tmp_path)["listBenchmarks"])
    dictFromTestLoader = {
        sKey: ffLoadValue(
            S_DOUBLY_ENCODED_FILE, "key:" + sKey, str(tmp_path), "json")
        for sKey in DICT_FIXTURE_VALUES
    }
    dictFromStandards = {
        dictStandard["sAccessPath"][len("key:"):]: dictStandard["fValue"]
        for dictStandard in standards._flistStandardsFromFile(
            str(tmp_path), S_DOUBLY_ENCODED_FILE)
    }
    capsys.readouterr()
    assert dictFromIntrospector == DICT_FIXTURE_VALUES
    assert dictFromTestLoader == DICT_FIXTURE_VALUES
    assert dictFromStandards == DICT_FIXTURE_VALUES
