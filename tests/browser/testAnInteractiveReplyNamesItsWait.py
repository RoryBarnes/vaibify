"""A reply from the page names the run and the wait it answers.

A dialog can stay open in a second tab after its step was answered. Its
Skip used to say only "skip", so the next interactive step took it.
"""

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow

pytestmark = pytest.mark.browser

_S_ANSWER_THREE_WAYS = """() => {
    const fnSendReal = VaibifyWebSocket.fnSendDirect;
    const listSent = [];
    const dictWait = {sRunId: 'run-1', iPauseSequence: 7,
                      iStepIndex: 0, sStepName: 'Inspect'};
    VaibifyWebSocket.fnSendDirect = (dictFrame) => listSent.push(
        JSON.parse(JSON.stringify(dictFrame)));
    try {
        VaibifyPipelineRunner.fnShowInteractivePauseDialog(dictWait);
        document.getElementById('btnConfirmOk').click();
        VaibifyPipelineRunner.fnShowInteractivePauseDialog(dictWait);
        document.getElementById('btnConfirmCancel').click();
        VaibifyPipelineRunner.fnRunInteractiveInTerminal(
            Object.assign({dictStep: {}}, dictWait));
    } finally {
        VaibifyWebSocket.fnSendDirect = fnSendReal;
    }
    return listSent;
}"""


@pytest.mark.falsification
def testEveryReplyNamesTheRunAndTheWait(pageDashboard, serverHub):
    """Kills: leaving the wait's number out of the page's replies."""
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    dictWait = {"sRunId": "run-1", "iPauseSequence": 7}
    assert pageDashboard.evaluate(_S_ANSWER_THREE_WAYS) == [
        {"sAction": "interactiveResume", **dictWait},
        {"sAction": "interactiveSkip", **dictWait},
        {"sAction": "interactiveComplete", "iExitCode": 0, **dictWait}]


_S_OPEN_TWO_TABS = """() => {
    const listUrls = [];
    const wsReal = window.WebSocket;
    function WebSocketFake(sUrl) {
        listUrls.push(sUrl);
        this.readyState = 0;
        this.close = () => {};
        this.send = () => {};
        this.addEventListener = () => {};
    }
    WebSocketFake.CONNECTING = 0;
    WebSocketFake.OPEN = 1;
    WebSocketFake.CLOSING = 2;
    WebSocketFake.CLOSED = 3;
    window.WebSocket = WebSocketFake;
    try {
        VaibifyPipelineRunner.fnRunInteractiveInTerminal({
            sRunId: 'run 1', iPauseSequence: 7, iStepIndex: 0,
            dictStep: {sDirectory: '.', saDataCommands: ['true']}});
        VaibifyTerminal.fbSendCommandInFreshTab('true');
    } finally {
        window.WebSocket = wsReal;
    }
    return listUrls.filter((sUrl) => sUrl.includes('/ws/terminal/')).map(
        (sUrl) => {
            const dictQuery = new URL(sUrl).searchParams;
            return [dictQuery.get('sRunId'), dictQuery.get('iPauseSequence')];
        });
}"""


@pytest.mark.falsification
def testOnlyTheStepsOwnTabNamesTheWait(pageDashboard, serverHub):
    """Kills: opening the step's terminal without saying which wait it is"""
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    assert pageDashboard.evaluate(_S_OPEN_TWO_TABS) == [
        ["run 1", "7"], [None, None]]
