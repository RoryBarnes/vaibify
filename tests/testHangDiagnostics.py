"""A hung test prints its stacks before any CI step's timeout kills it.

pytest's ``faulthandler_timeout`` dumps every thread's stack when a test
outlives it. That only helps if the dump comes first: a CI step that
times out sooner ends the job with no trace of where the test was
stuck. A workflow edit that shortens a pytest step must therefore keep
the dump inside it, and this test fails if it does not.
"""

import configparser
from pathlib import Path

import pytest
import yaml

PATH_REPOSITORY = Path(__file__).resolve().parent.parent
PATH_WORKFLOWS = PATH_REPOSITORY / ".github" / "workflows"
I_GITHUB_DEFAULT_JOB_MINUTES = 360


def _fiReadDumpSeconds():
    parserIni = configparser.ConfigParser()
    parserIni.read(PATH_REPOSITORY / "pytest.ini")
    return int(parserIni["pytest"]["faulthandler_timeout"])


def _flistPytestStepLimits():
    """Return ``(sWhere, iMinutes)`` for every workflow step that runs pytest."""
    listLimits = []
    for pathWorkflow in sorted(PATH_WORKFLOWS.glob("*.yml")):
        dictWorkflow = yaml.safe_load(pathWorkflow.read_text("utf-8")) or {}
        for sJob, dictJob in (dictWorkflow.get("jobs") or {}).items():
            iJobMinutes = dictJob.get(
                "timeout-minutes", I_GITHUB_DEFAULT_JOB_MINUTES)
            for dictStep in dictJob.get("steps") or []:
                if "pytest" not in str(dictStep.get("run", "")):
                    continue
                listLimits.append((
                    f"{pathWorkflow.name}:{sJob}:{dictStep.get('name', '')}",
                    min(dictStep.get("timeout-minutes", iJobMinutes),
                        iJobMinutes)))
    return listLimits


@pytest.mark.falsification
def testTheHangDumpComesBeforeEveryPytestStepTimesOut():
    """The dump fires inside the shortest pytest step's time limit.

    Kills: a dump set longer than the shortest step, which would end
    that job with no trace of where a hung test was stuck.
    """
    iDumpSeconds = _fiReadDumpSeconds()
    listLimits = _flistPytestStepLimits()
    assert listLimits, "no workflow step runs pytest; the scan is broken"
    listTooShort = [
        (sWhere, iMinutes) for sWhere, iMinutes in listLimits
        if not isinstance(iMinutes, int) or iMinutes * 60 <= iDumpSeconds]
    assert iDumpSeconds > 0
    assert listTooShort == [], (
        f"these pytest steps time out at or before the {iDumpSeconds} s "
        f"stack dump, so a hang there would leave no trace: {listTooShort}")
