"""Check the committed finite coordinator model and its four fixed negatives.

This hosted-CI check supplies no Native confinement, chair authority or live
activation evidence. Its artifact retains literal incomplete/failed results.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sys
import time

PATH_ROOT = Path(__file__).resolve().parents[1]
PATH_OUTPUT = Path(os.environ['RUNNER_TEMP']) / 'vaibify-coordinator-proof'
PATH_MODEL = PATH_ROOT / 'verification/campaignCoordinator'
S_JAR_SHA256 = '936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88'
I_JAR_BYTES = 2274532
S_JAVA_RELEASE = '21.0.13.1+2'
T_INVARIANTS = ('TypeOK', 'LeaseExclusive', 'IntentBeforeEffect', 'NoBlindReplay',
                'ExactPhaseBarrier', 'PhaseLineageSound', 'HasEntryAuthority',
                'ActivationOneShot', 'FreshDecision')
T_NEGATIVES = (
    ('lease-exclusion-removed', 'LeaseExclusive'),
    ('durable-intent-guard-removed', 'IntentBeforeEffect'),
    ('indeterminate-replay-guard-removed', 'NoBlindReplay'),
    ('exact-phase-exit-guard-removed', 'ExactPhaseBarrier'),
)


def fnRequire(bCondition, sReason):
    if not bCondition:
        raise ValueError(sReason)


def fdictPinSources(dictHarness):
    dictPins = {}
    for sName, (sRelative, _) in dictHarness['DICT_STATIC_SOURCES'].items():
        baContent = dictHarness['_fbaRead'](PATH_ROOT / sRelative)
        dictPins[sName] = {'sRepositoryPath': sRelative, 'iBytes': len(baContent),
                          'sSha256': hashlib.sha256(baContent).hexdigest()}
    for sRelative in ('tools/checkCoordinatorModel.py', 'tests/falsificationRegistry.py',
                      '.github/workflows/coordinatorProof.yml'):
        baContent = dictHarness['_fbaRead'](PATH_ROOT / sRelative)
        dictPins[sRelative] = {'sRepositoryPath': sRelative, 'iBytes': len(baContent),
                             'sSha256': hashlib.sha256(baContent).hexdigest()}
    return dictPins


def fdictRunVariant(dictHarness, dictVariant, baModel, baConfiguration, pathJava, pathJar, fDeadline):
    sVariant = dictVariant['sId']
    pathRun = PATH_OUTPUT / 'results' / sVariant
    pathRun.mkdir(mode=0o700)
    if sVariant != 'baseline':
        baOld = dictVariant['sOld'].encode()
        fnRequire(baOld and baModel.count(baOld) == 1, 'model mutation must replace exactly one predicate')
        baModel = baModel.replace(baOld, dictVariant['sNew'].encode(), 1)
    dictHarness['_fnSaveNew'](pathRun / 'Coordinator.tla', baModel)
    dictHarness['_fnSaveNew'](pathRun / 'Coordinator.cfg', baConfiguration)
    iSeconds = 300 if sVariant == 'baseline' else 45
    fRemaining = fDeadline - time.monotonic() - 20
    if fRemaining <= 0:
        return {'sVariant': sVariant, 'sStatus': 'INDETERMINATE', 'sReason': 'whole-model-check-deadline'}
    saCommand = [str(pathJava), '-Xmx256m', '-XX:ActiveProcessorCount=2', '-Djava.awt.headless=true',
        '-Duser.home=' + str(pathRun), '-Djava.io.tmpdir=' + str(pathRun), '-cp', str(pathJar),
        'tlc2.TLC', '-workers', '1', '-dfid', '1000', '-metadir', str(pathRun / 'states'),
        '-config', 'Coordinator.cfg', 'Coordinator']
    dictCapture = dictHarness['_fdictCaptureTool'](
        saCommand, pathRun, time.monotonic() + min(iSeconds, fRemaining))
    sOutput = dictCapture.pop('sStdout') + dictCapture.pop('sStderr')
    listCounts = re.findall(r'([0-9,]+) states generated, ([0-9,]+) distinct states found', sOutput)
    bComplete = (not dictCapture['sStop'] and dictCapture['iExitCode'] == 0
                 and 'Model checking completed. No error has been found.' in sOutput)
    bKilled = (not dictCapture['sStop'] and dictCapture['iExitCode'] == 12
        and 'Invariant ' + dictVariant['sInvariant'] + ' is violated.' in sOutput
        and 'State 1:' in sOutput and 'State 2:' in sOutput)
    bExpected = bComplete if sVariant == 'baseline' else bKilled
    bWrong = (not dictCapture['sStop'] and bool(listCounts)
        and ((sVariant == 'baseline' and dictCapture['iExitCode'] == 12 and ' is violated.' in sOutput)
             or (sVariant != 'baseline' and bComplete)))
    dictResult = {'sVariant': sVariant,
        'sStatus': 'PASS' if bExpected and listCounts else 'FAIL' if bWrong else 'INDETERMINATE',
        'bCompleteBaseline': bComplete, 'bNamedCounterexample': bKilled,
        'sInvariant': dictVariant['sInvariant'], 'dictCapture': dictCapture, 'saCommand': saCommand,
        'sModelSha256': hashlib.sha256(baModel).hexdigest(),
        'sConfigurationSha256': hashlib.sha256(baConfiguration).hexdigest(),
        'listStateCounts': listCounts, 'iMaximumCaptureSeconds': iSeconds,
        'sExplorationMode': 'DFID_FINITE_SAFETY_ONLY', 'iMaximumDepth': 1000,
        'bSuccessRequiresExhaustionBanner': True, 'bLivenessChecked': False}
    dictHarness['_fnSaveNew'](pathRun / 'result.json', dictHarness['_fbaJson'](dictResult))
    return dictResult


def fiMain():
    fnRequire(len(sys.argv) == 1, 'this fixed CI check accepts no command or path selectors')
    dictHarness = runpy.run_path(str(PATH_ROOT / 'tools/w2FunctionalHarness.py'),
                                run_name='_fixed_coordinator_model_ci')
    fnRequire(PATH_OUTPUT.is_absolute() and PATH_OUTPUT.parent.resolve(strict=True) == PATH_OUTPUT.parent,
              'CI-owned output root must be absolute without an aliased parent')
    (PATH_OUTPUT / 'results').mkdir(mode=0o700)
    dictSources = fdictPinSources(dictHarness)
    dictHarness['_fnSaveNew'](PATH_OUTPUT / 'results/preflight.json', dictHarness['_fbaJson']({
        'sState': 'HOSTED_CI_EXACT_SOURCE_PREFLIGHT_NOT_MODEL_COMPLETION', 'dictSourcePins': dictSources,
        'bNativeConfinementOrRootActivationClaimed': False}))
    pathJar = PATH_OUTPUT / 'tool/tla2tools.jar'
    baJar = dictHarness['_fbaRead'](pathJar)
    fnRequire(len(baJar) == I_JAR_BYTES and hashlib.sha256(baJar).hexdigest() == S_JAR_SHA256,
              'fixed TLC1.7.4 jar checksum or byte count differs')
    pathJava = (Path(os.environ['JAVA_HOME']) / 'bin/java').resolve(strict=True)
    baJava = dictHarness['_fbaRead'](pathJava)
    pathVersion = PATH_OUTPUT / 'results/java-version'
    pathVersion.mkdir(mode=0o700)
    dictVersion = dictHarness['_fdictCaptureTool']([str(pathJava), '-version'], pathVersion,
                                                 time.monotonic() + 5)
    sVersion = dictVersion.pop('sStdout') + dictVersion.pop('sStderr')
    fnRequire(dictVersion['iExitCode'] == 0 and not dictVersion['sStop']
        and re.search(r'(?<![0-9])' + re.escape(S_JAVA_RELEASE) + r'(?:-LTS)?(?![0-9+])', sVersion) is not None,
        'fixed Java release/build was not actually observed')
    baModel = dictHarness['_fbaRead'](PATH_MODEL / 'Coordinator.tla')
    baConfiguration = dictHarness['_fbaRead'](PATH_MODEL / 'Coordinator.cfg')
    listInvariantBlocks = re.findall(r'(?ms)^INVARIANTS\s*\n(.*?)^CHECK_DEADLOCK\s+FALSE\s*$',
                                     baConfiguration.decode())
    fnRequire(len(listInvariantBlocks) == 1 and tuple(listInvariantBlocks[0].split()) == T_INVARIANTS
        and re.search(r'(?m)^SPECIFICATION\s+Spec\s*$', baConfiguration.decode()) is not None
        and re.search(r'(?m)^SYMMETRY\s+IndependentSymmetry\s*$', baConfiguration.decode()) is not None,
        'required safety properties, specification or symmetry discovery differs')
    dictTraces = dictHarness['_fdictDecode'](dictHarness['_fbaRead'](PATH_MODEL / 'expectedTraces.json'))
    json.dumps(dictTraces, allow_nan=False)
    listBroken = dictTraces['listBrokenVariants']
    fnRequire([(dictVariant['sId'], dictVariant['sInvariant']) for dictVariant in listBroken]
        == list(T_NEGATIVES) and all(dictVariant['sSourcePath'] ==
        'verification/campaignCoordinator/Coordinator.tla' for dictVariant in listBroken),
        'the four fixed counterexample subjects differ')
    listVariants = [{'sId': 'baseline', 'sOld': '', 'sNew': '', 'sInvariant': ''}] + listBroken
    fDeadline = time.monotonic() + 600
    listResults = []
    for dictVariant in listVariants:
        listResults.append(fdictRunVariant(dictHarness, dictVariant, baModel, baConfiguration,
                                          pathJava, pathJar, fDeadline))
    fnRequire(fdictPinSources(dictHarness) == dictSources
        and dictHarness['_fbaRead'](pathJar) == baJar
        and dictHarness['_fbaRead'](pathJava) == baJava, 'source or proof tool bytes changed')
    dictResult = {'sState': 'ACTUAL_HOSTED_CI_FINITE_COORDINATOR_MODEL_RESULTS',
        'sStatus': 'PASS' if all(dictVariant['sStatus'] == 'PASS' for dictVariant in listResults)
                   else 'FAIL' if any(dictVariant['sStatus'] == 'FAIL' for dictVariant in listResults)
                   else 'INDETERMINATE',
        'dictSourcePins': dictSources, 'listVariants': listResults,
        'sJavaSha256': hashlib.sha256(baJava).hexdigest(), 'sJavaVersionObserved': sVersion,
        'dictJavaVersionCapture': dictVersion, 'sTlcSha256': S_JAR_SHA256,
        'iWholeModelCheckSeconds': 600, 'bNativeConfinementOrRootActivationClaimed': False}
    dictHarness['_fnSaveNew'](PATH_OUTPUT / 'results/result.json', dictHarness['_fbaJson'](dictResult))
    print(json.dumps({'sStatus': dictResult['sStatus'], 'iActualVariants': len(listResults)}))
    return 0 if dictResult['sStatus'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(fiMain())
