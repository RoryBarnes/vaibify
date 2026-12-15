"""Matching-install control-tool unit cases; no native build/cleanup claim.

These literal reports and controlled subprocess-timeout buffers test the
harness classifier/abort path. They are not observations of a Rust helper,
a live setup process or CI. The actual classifier and abort functions are exercised in owned fixtures.
"""

import contextlib
import hashlib
import json
import pathlib
import subprocess
from types import SimpleNamespace

import pytest

from tests.testReconfirmFalsificationJudgesKills import moduleToolInTemporaryTree


@pytest.mark.parametrize("sReport,listSelected,listCollected,setExpected", [
    ('<testsuites><testsuite><testcase classname="testAlpha" name="testOne"/>'
     '<testcase classname="testBeta" name="testTwo"><failure/></testcase></testsuite></testsuites>',
     ['testAlpha.py::testOne', 'testBeta.py::testTwo', 'testGamma.py::testThree'],
     ['testAlpha.py::testOne', 'testBeta.py::testTwo', 'testGamma.py::testThree'],
     {'testBeta.py::testTwo', 'testGamma.py::testThree'}),
    ('<testsuites><testsuite><testcase classname="testParam" name="testRows[left::value]"/></testsuite></testsuites>',
     ['testParam.py::testRows'],
     ['testParam.py::testRows[left::value]', 'testParam.py::testRows[right]'], {'testParam.py::testRows'}),
    ('<testsuites><testsuite><testcase classname="testAlpha" name="testOne"><failure/></testcase>'
     '<testcase classname="" name="conftest"><error/></testcase></testsuite></testsuites>',
     ['testAlpha.py::testOne'], ['testAlpha.py::testOne'], set()),
    ('not XML', ['testAlpha.py::testOne'], ['testAlpha.py::testOne'], set()),
])
def testPartialCleanReportsNeverTrustMissingRows(
    moduleToolInTemporaryTree, tmp_path, sReport, listSelected, listCollected, setExpected,
):
    pathReport = tmp_path / 'partial.xml'
    pathReport.write_text(sReport)
    assert moduleToolInTemporaryTree._fsetReadUnpassedNodeIds(
        str(pathReport), listSelected, listCollected) == setExpected


def testExactParameterIdsAndCollectedRowsDefineTheCleanProof(moduleToolInTemporaryTree, tmp_path):
    pathReport = tmp_path / 'parameters.xml'
    pathReport.write_text('<testsuites><testsuite>'
        '<testcase classname="testParam.TestGroup" name="testRows[left::value]"/>'
        '</testsuite></testsuites>')
    moduleTool = moduleToolInTemporaryTree
    assert moduleTool._ftJunitCaseOfNodeId('testParam.py::TestGroup::testRows[left::value]') == (
        'testParam.TestGroup', 'testRows[left::value]')
    assert moduleTool._fbJunitShowsSelectedPasses(str(pathReport), [
        'testParam.py::TestGroup::testRows[left::value]'])
    assert not moduleTool._fbJunitShowsSelectedPasses(str(pathReport), [
        'testParam.py::TestGroup::testRows[left::value]', 'testParam.py::TestGroup::testRows[right]'])
    assert not moduleTool._fbJunitShowsSelectedPasses(str(pathReport), [
        'testParam.py::TestGroup::testRows[right]'])


def testUnsettledSetupRetainsExactPartialBytesAndUnknownFacts(
    moduleToolInTemporaryTree, monkeypatch, tmp_path, capsys,
):
    """A declared subprocess stand-in; it launches and signals nothing."""
    moduleTool = moduleToolInTemporaryTree
    baOutput = b'partial\r\nline\r\xff'
    baError = b'error\r\n\xfe'
    listSignals = []

    class PendingSetupProcess:
        def __init__(self):
            self.pid = 19003
            self.returncode = None

        def communicate(self, timeout):
            raise subprocess.TimeoutExpired(['controlled-setup'], timeout, output=baOutput, stderr=baError)

        def poll(self):
            return None

    monkeypatch.setattr(moduleTool.subprocess, 'Popen', lambda *args, **kwargs: PendingSetupProcess())
    monkeypatch.setattr(moduleTool.os, 'getpgid', lambda iPid: 19003)
    monkeypatch.setattr(moduleTool.os, 'killpg', lambda iPid, iSignal: listSignals.append((iPid, iSignal)))
    monkeypatch.setattr(moduleTool, '_dictMatchingInstall', {
        'sRoot': str(tmp_path / 'worker'), 'dictEnvironment': {}, 'bSettlementUnknown': False})
    with pytest.raises(moduleTool.MatchingInstallSettlementError):
        moduleTool._fsRunInstallPreparation(['controlled-setup'], {
            'CARGO_HOME': str(tmp_path / 'cargo'), 'CARGO_TARGET_DIR': str(tmp_path / 'target')},
            moduleTool.time.monotonic() + 10)
    dictRecord = json.loads(capsys.readouterr().out)
    assert dictRecord['sStdout'].encode('utf-8', 'surrogateescape') == baOutput
    assert dictRecord['sStderr'].encode('utf-8', 'surrogateescape') == baError
    assert dictRecord['sStdoutSha256'] == hashlib.sha256(baOutput).hexdigest()
    assert dictRecord['sStderrSha256'] == hashlib.sha256(baError).hexdigest()
    assert dictRecord['iPid'] == 19003 and dictRecord['iObservedProcessGroup'] == 19003
    assert dictRecord['iExitCode'] is None and dictRecord['bDirectChildSettled'] is False
    assert dictRecord['bOutputComplete'] is False
    assert dictRecord['bStdoutEofKnown'] is False and dictRecord['bStderrEofKnown'] is False
    assert dictRecord['sSettlementScope'] == 'OWNED_SETUP_SETTLEMENT_UNKNOWN'
    assert len(listSignals) == 1 and moduleTool._dictMatchingInstall['bSettlementUnknown'] is True


def testUnknownSetupStopsBeforeNextEntryOrSourceRestore(moduleToolInTemporaryTree, monkeypatch, tmp_path):
    """Controlled unknown-setup seam tests actual harness abort/restore flow."""
    moduleTool = moduleToolInTemporaryTree
    pathRust = tmp_path / 'rust'
    pathRust.mkdir()
    sOriginal = 'fn fiReadValue() -> u8 { 1 }\n'
    for sName in ('first.rs', 'second.rs'):
        (pathRust / sName).write_text(sOriginal)
    listEntries = [SimpleNamespace(source='rust/' + sName, nodeid='testGuard.py::test' + sName.removesuffix('.rs'),
        old='{ 1 }', new='{ 2 }', iExpectedOccurrences=1) for sName in ('first.rs', 'second.rs')]
    dictOriginal = {entry.source: sOriginal for entry in listEntries}
    listStarted = []
    listRestored = []
    monkeypatch.setattr(moduleTool, '_dictMatchingInstall', {
        'sRoot': str(tmp_path), 'dictEnvironment': {}, 'bSettlementUnknown': False})

    @contextlib.contextmanager
    def contextUnsettledSetup(pathSource, fTimeout):
        listStarted.append(pathSource.name)
        moduleTool._dictMatchingInstall['bSettlementUnknown'] = True
        raise moduleTool.MatchingInstallSettlementError('controlled unresolved setup')
        yield fTimeout

    monkeypatch.setattr(moduleTool, '_contextUseNativeMutantInstall', contextUnsettledSetup)
    monkeypatch.setattr(moduleTool, '_tPartitionRegistryForThisHost', lambda: (listEntries, []))
    monkeypatch.setattr(moduleTool, '_fdictCaptureOriginals', lambda: dictOriginal)
    monkeypatch.setattr(moduleTool, '_fsetSelectPreconditionSuspects', lambda listSelected: set())
    monkeypatch.setattr(moduleTool, '_contextShareOneBytecodeCache', lambda: contextlib.nullcontext('controlled-cache'))
    monkeypatch.setattr(moduleTool, '_fnRestoreOriginals', lambda dictSources: listRestored.append(dictSources))
    with pytest.raises(moduleTool.MatchingInstallSettlementError):
        moduleTool.fnReconfirmAll()
    assert listStarted == ['first.rs'] and listRestored == []
    assert (pathRust / 'first.rs').read_text() == 'fn fiReadValue() -> u8 { 2 }\n'
    assert (pathRust / 'second.rs').read_text() == sOriginal


@pytest.mark.parametrize("bKillSettles,bInitialTimeout", [(True, True), (False, True), (False, False)])
def testFailedKillRequestAndCommunicationNeverPermitUnsafeCleanup(
    moduleToolInTemporaryTree, monkeypatch, tmp_path, capsys, bKillSettles, bInitialTimeout,
):
    """Controlled OS errors only; no process, signal or native cleanup proof."""
    moduleTool = moduleToolInTemporaryTree
    baPartial = b"available\r\npartial\r\xff"

    class FailedSignalProcess:
        def __init__(self):
            self.pid = 19007
            self.returncode = None
            self.iCalls = 0

        def communicate(self, timeout):
            self.iCalls += 1
            if self.iCalls == 1:
                if bInitialTimeout:
                    raise subprocess.TimeoutExpired(['controlled-setup'], timeout, output=baPartial)
                raise OSError(5, 'controlled initial communication failure')
            if bKillSettles:
                self.returncode = 0
                return baPartial, b"settled-error\r\n"
            raise OSError(5, 'controlled settlement communication failure')

    def fnRefuseSignal(iPid, iSignal):
        raise PermissionError(1, 'controlled signal refusal')

    monkeypatch.setattr(moduleTool.subprocess, 'Popen', lambda *args, **kwargs: FailedSignalProcess())
    monkeypatch.setattr(moduleTool.os, 'getpgid', lambda iPid: 19007)
    monkeypatch.setattr(moduleTool.os, 'killpg', fnRefuseSignal)
    monkeypatch.setattr(moduleTool, '_dictMatchingInstall', {
        'sRoot': str(tmp_path), 'dictEnvironment': {}, 'bSettlementUnknown': False})
    with pytest.raises(moduleTool.MatchingInstallError) as errorCaptured:
        moduleTool._fsRunInstallPreparation(['controlled-setup'], {}, moduleTool.time.monotonic() + 10)
    dictRecord = json.loads(capsys.readouterr().out)
    assert any(dictError['sStage'] == 'kill-request' and dictError['iErrno'] == 1
               for dictError in dictRecord['listErrors'])
    assert dictRecord['bKillRequested'] and not dictRecord['bKillRequestSucceeded']
    if bKillSettles:
        assert type(errorCaptured.value) is moduleTool.MatchingInstallError
        assert dictRecord['bOutputComplete'] and dictRecord['bDirectChildSettled']
        assert moduleTool._dictMatchingInstall['bSettlementUnknown'] is False
    else:
        assert type(errorCaptured.value) is moduleTool.MatchingInstallSettlementError
        assert not dictRecord['bOutputComplete'] and not dictRecord['bDirectChildSettled']
        assert moduleTool._dictMatchingInstall['bSettlementUnknown'] is True
        if bInitialTimeout:
            assert dictRecord['sStdout'].encode('utf-8', 'surrogateescape') == baPartial
        else:
            assert dictRecord['bStdoutAvailable'] is False


@pytest.mark.parametrize("genericStopType", [KeyboardInterrupt, SystemExit, GeneratorExit])
@pytest.mark.parametrize("bSettled", [True, False])
def testStopPropagatesAfterEvidenceUnlessSetupSettlementIsUnknown(
    moduleToolInTemporaryTree, monkeypatch, tmp_path, capsys, genericStopType, bSettled,
):
    """A controlled process stand-in; no child or signal is created."""
    moduleTool = moduleToolInTemporaryTree
    errorStop = genericStopType()

    class StoppedSetupProcess:
        def __init__(self):
            self.pid = 19011
            self.returncode = None
            self.iCalls = 0

        def communicate(self, timeout):
            self.iCalls += 1
            if self.iCalls == 1:
                raise errorStop
            if not bSettled:
                raise subprocess.TimeoutExpired(['controlled-stop'], timeout, output=b'partial')
            self.returncode = -9
            return b'complete', b''

    monkeypatch.setattr(moduleTool.subprocess, 'Popen', lambda *args, **kwargs: StoppedSetupProcess())
    monkeypatch.setattr(moduleTool.os, 'getpgid', lambda iPid: 19011)
    monkeypatch.setattr(moduleTool.os, 'killpg', lambda iPid, iSignal: None)
    monkeypatch.setattr(moduleTool, '_dictMatchingInstall', {
        'sRoot': str(tmp_path), 'dictEnvironment': {}, 'bSettlementUnknown': False})
    genericExpectedType = genericStopType if bSettled else moduleTool.MatchingInstallSettlementError
    with pytest.raises(genericExpectedType) as errorCaptured:
        moduleTool._fsRunInstallPreparation(['controlled-stop'], {}, moduleTool.time.monotonic() + 10)
    dictRecord = json.loads(capsys.readouterr().out)
    assert dictRecord['listErrors'][0]['sErrorType'] == genericStopType.__name__
    assert dictRecord['bDirectChildSettled'] is bSettled
    assert dictRecord['bOutputComplete'] is bSettled
    assert moduleTool._dictMatchingInstall['bSettlementUnknown'] is (not bSettled)
    if bSettled:
        assert errorCaptured.value is errorStop
        assert dictRecord['sStdout'] == 'complete'
    else:
        assert dictRecord['sStdout'] == 'partial'
