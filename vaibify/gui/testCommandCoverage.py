"""Whether a step's declared test commands run each test file in its folder.

A test category counts every category-named file present in the step's
``tests/`` folder, so a file no declared command runs holds its category
at untested for good: its recorded results go out of date and nothing
the dashboard runs renews them. Saying so needs proof, and a command
line is only proof when it is one this module fully understands.

Coverage is therefore three-valued, per present test file:

* ``declared`` -- a pytest command names the file, a ``file::test``
  selector of it, a directory that contains it, or no path at all;
* ``not-declared`` -- every test command is a pytest invocation
  understood here, and none of them covers the file;
* ``unknown`` -- some test command is something else (a script,
  ``make``, a shell pipeline, a pytest option that selects or excludes
  tests), or names a path this module cannot place.

A command is understood only when the words in it are the arguments
pytest receives. The shell is not emulated: a word it would rewrite (a
glob, a brace list, a variable, a tilde), a second line, a comment, an
arguments file (``@file``), a ``PYTEST_`` assignment before the
command, and an option that can add arguments or load code (``-o``,
``-c``, ``--rootdir``, ``-p name``) each make the command one this
module does not understand, so its files read ``unknown``.

Only ``not-declared`` earns the definite sentence, and that sentence
says what was checked: none of the step's test commands NAMES the
file. Commands are all this module reads. A pytest configuration file,
a plugin, or a ``PYTEST_ADDOPTS`` already in the environment can run a
file no command names, and nothing here sees them. ``unknown`` earns
the uncertain sentence. Commands are split with ``shlex``, so a quoted
absolute path is one argument, and a path is placed from the step
directory, where every test command runs. Placing is by spelling:
``../StepOne/tests`` is the step's own tests folder when the step
directory is ``StepOne``, and a symbolic link is not followed.
"""

import posixpath
import re
import shlex

from vaibify.reproducibility import stepPredicates

from . import workflowManager


__all__ = [
    "S_COVERAGE_DECLARED",
    "S_COVERAGE_NOT_DECLARED",
    "S_COVERAGE_UNKNOWN",
    "S_UNRUN_FILES_KEY",
    "S_UNDECLARED_FILES_KEY",
    "S_COVERAGE_UNKNOWN_FILES_KEY",
    "S_UNDECLARED_PASSING_FILES_KEY",
    "S_UNNEEDED_TIER_FILES_KEY",
    "fdictCoverageOfTestFiles",
    "fdictUnrunFilesByCategory",
    "fsDescribeUndeclaredPassingFiles",
    "fsDescribeUnneededTierFiles",
    "fsDescribeUnrunFiles",
    "fsetTestFilesCommandsName",
    "ftMovableCommandOfCategory",
]

S_COVERAGE_DECLARED = "declared"
S_COVERAGE_NOT_DECLARED = "not-declared"
S_COVERAGE_UNKNOWN = "unknown"

# The transient step annotation the Level 1 gate reads its hint from:
# ``{category: {listUndeclaredFiles, listCoverageUnknownFiles}}``.
S_UNRUN_FILES_KEY = "dictUnrunTestFiles"
S_UNDECLARED_FILES_KEY = "listUndeclaredFiles"
S_COVERAGE_UNKNOWN_FILES_KEY = "listCoverageUnknownFiles"
# A category state's list of files no command names whose last results
# still pass. Never part of the annotation above: such a file holds
# nothing back, so the gate has no hint to read about it.
S_UNDECLARED_PASSING_FILES_KEY = "listUndeclaredPassingFiles"
# A category state's list of files no command names, in a category the
# step declares not applicable. Information, never a warning: the tier
# counts for nothing, so its files can hold nothing back.
S_UNNEEDED_TIER_FILES_KEY = "listUnneededTierFiles"

# A word holding any of these means the shell does more than run one
# program, or hands pytest other words than the command spells, which
# is past what this module reads.
_T_SHELL_MARKS = (
    ";", "|", "&", "`", "$", ">", "<", "*", "?", "[", "{", "~", "#")
# ``shlex`` reads these as spaces; the shell ends the command at one.
_S_LINE_BREAKS = "\n\r"

# An assignment before the command is read past, unless pytest itself
# reads the variable: ``PYTEST_ADDOPTS`` is more arguments.
_S_ASSIGNMENT_PATTERN = r"[A-Za-z_][A-Za-z0-9_]*=.*"
_S_PYTEST_VARIABLE_PREFIX = "PYTEST_"

# Options that neither select nor exclude tests, and cannot add a path
# or load code that does. Anything outside these two sets makes a
# command one this module does not fully understand.
_SET_OPTIONS_WITHOUT_VALUE = frozenset({
    "-v", "-vv", "-vvv", "-q", "-qq", "-x", "-s", "-l", "--verbose",
    "--quiet", "--exitfirst", "--showlocals", "--no-header",
    "--no-summary", "--strict-markers", "--strict-config",
    "--disable-warnings",
})
_SET_OPTIONS_WITH_VALUE = frozenset({
    "--tb", "--color", "--durations", "--maxfail", "--capture", "-W",
    "--junitxml", "--basetemp", "--import-mode", "--log-level",
    "--log-cli-level",
})
# ``-p no:name`` switches a plugin off; ``-p name`` loads one.
_S_PLUGIN_OPTION = "-p"
_S_PLUGIN_SWITCHED_OFF = "no:"

_S_COVERS = "covers"
_S_MAYBE = "maybe"


# ---------------------------------------------------------------------------
# Reading one command
# ---------------------------------------------------------------------------


def _flistSplitCommand(sCommand):
    """Return the command's words; [] when the shell would do more."""
    try:
        listWords = shlex.split(sCommand or "")
    except ValueError:
        return []
    if any(sBreak in (sCommand or "") for sBreak in _S_LINE_BREAKS):
        return []
    if any(sMark in sWord for sWord in listWords
           for sMark in _T_SHELL_MARKS):
        return []
    while listWords and re.fullmatch(_S_ASSIGNMENT_PATTERN, listWords[0]):
        if listWords[0].startswith(_S_PYTEST_VARIABLE_PREFIX):
            return []
        listWords = listWords[1:]
    return listWords


def _fiPytestArgumentsStart(listWords):
    """Return where pytest's own arguments begin, or -1 when it is not pytest."""
    if not listWords:
        return -1
    sProgram = posixpath.basename(listWords[0])
    if sProgram in ("pytest", "py.test"):
        return 1
    if re.fullmatch(r"python[0-9.]*", sProgram) and listWords[1:3] in (
            ["-m", "pytest"], ["-m", "py.test"]):
        return 3
    return -1


def _fbOptionIsHarmless(sWord):
    """True for an option that neither selects nor excludes tests."""
    return (sWord in _SET_OPTIONS_WITHOUT_VALUE
            or re.fullmatch(r"-r[A-Za-z]+", sWord) is not None
            or ("=" in sWord
                and sWord.split("=", 1)[0] in _SET_OPTIONS_WITH_VALUE))


def _fbSwitchesPluginOff(sWord, listValue):
    """True for ``-p no:name``; ``-p name`` loads code that may collect."""
    return sWord == _S_PLUGIN_OPTION and "".join(listValue).startswith(
        _S_PLUGIN_SWITCHED_OFF)


def _ftSeparatePathsFromOptions(listArguments):
    """Return ``(bUnderstood, listPaths)`` for pytest's own arguments.

    A ``file::test`` selector counts as its file. One option outside
    the harmless vocabulary, or one ``@file`` of further arguments, and
    the command is not understood.
    """
    listPaths = []
    iWord = 0
    while iWord < len(listArguments):
        sWord = listArguments[iWord]
        iWord += 1
        if sWord.startswith("@"):
            return (False, [])
        if not sWord.startswith("-"):
            listPaths.append(sWord.split("::", 1)[0])
        elif sWord in _SET_OPTIONS_WITH_VALUE or _fbSwitchesPluginOff(
                sWord, listArguments[iWord:iWord + 1]):
            iWord += 1
        elif not _fbOptionIsHarmless(sWord):
            return (False, [])
    return (True, listPaths)


def _ftPytestPathsOfCommand(sCommand):
    """Return ``(bUnderstood, listPaths)`` for one declared test command."""
    listWords = _flistSplitCommand(sCommand)
    iArguments = _fiPytestArgumentsStart(listWords)
    if iArguments < 0:
        return (False, [])
    return _ftSeparatePathsFromOptions(listWords[iArguments:])


def _flistParseTestCommands(dictStep):
    """Return ``[(bUnderstood, listPaths)]`` over the step's test commands."""
    return [
        _ftPytestPathsOfCommand(sCommand)
        for sCommand in workflowManager.flistResolveTestCommands(dictStep)]


# ---------------------------------------------------------------------------
# Placing a path against a test file
# ---------------------------------------------------------------------------


def _fsAbsoluteStepDirectory(dictStep, sProjectRepoPath):
    """Return the step's absolute directory, or "" when it cannot be known."""
    sDirectory = (dictStep or {}).get("sDirectory", "") or ""
    if "{" in sDirectory:
        return ""
    if posixpath.isabs(sDirectory):
        return posixpath.normpath(sDirectory)
    if sDirectory and posixpath.isabs(sProjectRepoPath or ""):
        return posixpath.normpath(
            posixpath.join(sProjectRepoPath, sDirectory))
    return ""


def _fbClimbsOutOfStep(sNormalPath):
    """True for a relative path that leaves the step and names something."""
    return sNormalPath.startswith("../") and not re.fullmatch(
        r"\.\.(/\.\.)*", sNormalPath)


def _fsRelationOfUnplacedPath(sNormalPath, sFileName):
    """Return the relation of a path no step directory can place."""
    sBaseName = posixpath.basename(sNormalPath)
    if sBaseName.endswith(".py") and sBaseName != sFileName:
        return ""
    return _S_MAYBE


def _fsRelationOfPathToFile(sPath, sFileName, sStepDirectory):
    """Return ``covers``, ``maybe`` or "" for one path a command names.

    The path is read from the step directory, where the command runs.
    A directory covers what lies under it; a bare file name that
    matches, or a path that cannot be placed, is only a maybe. An
    absolute path, and one that climbs out of the step, need the step
    directory to be placed at all.
    """
    sNormalPath = posixpath.normpath(sPath)
    if posixpath.isabs(sNormalPath) or _fbClimbsOutOfStep(sNormalPath):
        if not sStepDirectory:
            return _fsRelationOfUnplacedPath(sNormalPath, sFileName)
        sNormalPath = posixpath.relpath(
            posixpath.join(sStepDirectory, sNormalPath), sStepDirectory)
    sTarget = posixpath.join("tests", sFileName)
    if (sNormalPath in (".", sTarget)
            or sTarget.startswith(sNormalPath + "/")
            or re.fullmatch(r"\.\.(/\.\.)*", sNormalPath)):
        return _S_COVERS
    return _S_MAYBE if sNormalPath == sFileName else ""


def _fsCoverageOfFile(sFileName, listParsedCommands, sStepDirectory):
    """Return one present test file's coverage by the parsed commands."""
    bUncertain = False
    for bUnderstood, listPaths in listParsedCommands:
        if not bUnderstood:
            bUncertain = True
            continue
        if not listPaths:
            return S_COVERAGE_DECLARED
        for sPath in listPaths:
            sRelation = _fsRelationOfPathToFile(
                sPath, sFileName, sStepDirectory)
            if sRelation == _S_COVERS:
                return S_COVERAGE_DECLARED
            bUncertain = bUncertain or sRelation == _S_MAYBE
    return S_COVERAGE_UNKNOWN if bUncertain else S_COVERAGE_NOT_DECLARED


def fdictCoverageOfTestFiles(dictStep, listPresentFiles, sProjectRepoPath=""):
    """Return ``{file name: coverage}`` for the files in a step's tests folder.

    ``listPresentFiles`` are bare names inside ``<step>/tests/``.
    ``sProjectRepoPath`` lets an absolute path in a command be placed;
    without it such a path is a maybe, never a definite miss.
    """
    listParsedCommands = _flistParseTestCommands(dictStep)
    sStepDirectory = _fsAbsoluteStepDirectory(dictStep, sProjectRepoPath)
    return {
        sFileName: _fsCoverageOfFile(
            sFileName, listParsedCommands, sStepDirectory)
        for sFileName in listPresentFiles or []}


def fsetTestFilesCommandsName(dictStep):
    """Return the Python file names the step's pytest commands name outright."""
    setNames = set()
    for bUnderstood, listPaths in _flistParseTestCommands(dictStep):
        if not bUnderstood:
            continue
        setNames.update(
            posixpath.basename(sPath) for sPath in listPaths
            if sPath.endswith(".py"))
    return setNames


# ---------------------------------------------------------------------------
# What the category states say, for the gate and for the row
# ---------------------------------------------------------------------------


def fdictUnrunFilesByCategory(dictCategoryStates):
    """Return ``{category: {the two file lists}}`` for categories that name one.

    The shape of the step's transient annotation: only a category whose
    state names a file no command is known to run appears in it.
    """
    dictResult = {}
    for sCategory, dictState in (dictCategoryStates or {}).items():
        dictNamed = {
            sKey: list((dictState or {}).get(sKey) or [])
            for sKey in (S_UNDECLARED_FILES_KEY, S_COVERAGE_UNKNOWN_FILES_KEY)}
        if any(dictNamed.values()):
            dictResult[sCategory] = dictNamed
    return dictResult


def _fsJoinNames(listNames):
    """Return ``a``, ``a and b`` or ``a, b and c``."""
    if len(listNames) < 2:
        return "".join(listNames)
    return ", ".join(listNames[:-1]) + " and " + listNames[-1]


def _fsDescribeUndeclared(sCategory, listFiles):
    """Return the definite sentence: no test command names these files.

    It says "names", not "runs": commands are all that was read.
    """
    bOne = len(listFiles) == 1
    return (
        _fsJoinNames(listFiles) + (" is" if bOne else " are")
        + " in this step's tests folder but none of the step's test "
        "commands names " + ("it" if bOne else "them")
        + ", so the " + sCategory
        + " tests cannot pass. Delete " + ("it if it is" if bOne
                                           else "them if they are")
        + " obsolete, or add " + ("it" if bOne else "them")
        + " to the step's test commands.")


def _fsDescribeCoverageUnknown(sCategory, listFiles):
    """Return the uncertain sentence: vaibify cannot tell what runs these."""
    bOne = len(listFiles) == 1
    return (
        _fsJoinNames(listFiles) + (" has" if bOne else " have")
        + " no current result, and vaibify cannot tell whether a test "
        "command runs " + ("it" if bOne else "them")
        + ". Run the step's tests; if the " + sCategory
        + " tests stay untested, delete "
        + ("the file if it is" if bOne else "the files if they are")
        + " obsolete or add " + ("it" if bOne else "them")
        + " to the step's test commands.")


def fsDescribeUnrunFiles(sCategory, dictUnrunFiles):
    """Return the sentences for one category's unrun files, or "".

    ``dictUnrunFiles`` is the category's entry of the step annotation.
    The definite sentence is only ever said of a file proven
    undeclared; a file whose coverage is unknown gets the uncertain one.
    """
    listUndeclared = (dictUnrunFiles or {}).get(S_UNDECLARED_FILES_KEY) or []
    listUnknown = (dictUnrunFiles or {}).get(
        S_COVERAGE_UNKNOWN_FILES_KEY) or []
    listSentences = []
    if listUndeclared:
        listSentences.append(_fsDescribeUndeclared(sCategory, listUndeclared))
    if listUnknown:
        listSentences.append(
            _fsDescribeCoverageUnknown(sCategory, listUnknown))
    return " ".join(listSentences)


def fsDescribeUndeclaredPassingFiles(sCategory, listFiles):
    """Return the warning for files no command names that still pass, or "".

    A warning, not a verdict: the category passes and nothing is held
    back. It says what was checked ("names"), what follows from it, and
    the same two remedies the definite sentence gives. The caller
    decides whether the category is one the step counts at all.
    """
    if not listFiles:
        return ""
    bOne = len(listFiles) == 1
    sThem = "it" if bOne else "them"
    return (
        _fsJoinNames(listFiles) + (" is" if bOne else " are")
        + " in this step's tests folder but none of the step's test "
        "commands names " + sThem + ". " + ("Its" if bOne else "Their")
        + " last results still pass, but the step's test commands will "
        "not run " + sThem + " again, so when this step's outputs change "
        + ("its" if bOne else "their") + " results will go out of date "
        "and the " + sCategory + " tests will stop being current. Delete "
        + ("it if it is" if bOne else "them if they are")
        + " obsolete, or add " + sThem + " to the step's test commands.")


def fsDescribeUnneededTierFiles(sCategory, listFiles):
    """Return the note for files left in a tier the step does not need, or "".

    Information, not a warning: the step declares the tier not
    applicable, so its files change no verdict. The note says where the
    files are and that nothing runs them, so a leftover is not left
    invisible.
    """
    if not listFiles:
        return ""
    bOne = len(listFiles) == 1
    return (
        _fsJoinNames(listFiles) + (" is" if bOne else " are")
        + " in this step's tests folder, but this step does not need "
        + sCategory + " tests and none of its test commands names "
        + ("it" if bOne else "them") + ". Delete "
        + ("it if it is" if bOne else "them if they are") + " left over.")


# ---------------------------------------------------------------------------
# A test command that runs outside the categories, named for one of them
# ---------------------------------------------------------------------------


_RE_PLAIN_TEST_FILE_COMMAND = re.compile(
    r"(?:pytest|python3? -m pytest) (?:\./)?"
    r"(tests/[A-Za-z0-9_][A-Za-z0-9_.-]*\.py)")


def _fsOnlyTestFileOfCommand(sCommand):
    """Return ``tests/<file>.py`` when the command only runs that file, or "".

    The offer shows the researcher a file name and nothing else, so
    the command may do nothing the name does not say. Only the three
    plain spellings count (``pytest``, ``python -m pytest``,
    ``python3 -m pytest``) followed by one file directly inside the
    step's own ``tests`` folder: no option, no environment assignment,
    no other program path, no node id. A reader that accepted any
    command it could parse offered ``LD_PRELOAD=... pytest <file>`` and
    ``pytest <file> --basetemp=<a data directory>`` under the file's
    name alone.
    """
    if not isinstance(sCommand, str):
        return ""
    matchPlain = _RE_PLAIN_TEST_FILE_COMMAND.fullmatch(sCommand)
    return matchPlain.group(1) if matchPlain else ""


def ftMovableCommandOfCategory(dictStep, sCategory):
    """Return ``(sCommand, sFilePath)`` the hub offers to move, or ("", "").

    A step's test command outside the three categories is offered to a
    category that has neither commands nor a stated reason when its one
    test file, in the step's ``tests`` folder, is named
    ``test_<category>...``. The name only decides what is OFFERED:
    nothing is attributed to a category until the move is made, which
    is an explicit act. A category that states a reason is offered
    nothing: the move would replace the statement, and the route once
    accepted for such a category what the dashboard never offered. The
    first such command is offered; the file path is relative to the
    step directory.
    """
    dictCategory = stepPredicates.fdictGetTestCategory(
        dictStep, "dict" + sCategory.capitalize())
    if stepPredicates.flistExtractTestCommands(dictCategory) or (
            stepPredicates.fsExtractStatedReason(dictCategory)):
        return ("", "")
    listOutside = workflowManager.fdictResolveTestCommandGroups(
        dictStep).get(workflowManager.S_LEGACY_TEST_GROUP, [])
    for sCommand in listOutside:
        sFilePath = _fsOnlyTestFileOfCommand(sCommand)
        if posixpath.basename(sFilePath).startswith("test_" + sCategory):
            return (sCommand, sFilePath)
    return ("", "")
