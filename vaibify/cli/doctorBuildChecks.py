"""The checks `vaibify doctor --build` adds so it predicts the build's refusals.

A build refuses for its own reasons -- a vaibify.yml field, a package
name, a branch, a full disk, a chain only buildx can build -- and until
these joined doctor, the first anyone heard of them was the build
itself. Each check here calls the authority the build calls, so doctor
and the build cannot disagree. The memory check says whether a Rebuild
will run beside the running container or stop it first, which is the
dashboard's own decision (``commandBuild.fdictAssessBuildBesideContainer``).
The build-sources probe is ``--online`` only (``buildSourcesProbe``).
"""

from .preflightResult import (
    S_LEVEL_FAIL, S_LEVEL_NOT_CHECKED, S_LEVEL_OK,
    S_LEVEL_WARN, S_SCOPE_HOST, S_SCOPE_PROJECT, PreflightResult,
)


__all__ = [
    "flistCheckBuildConfiguration", "flistCheckBuildxForTheChain",
    "flistCheckBuildBesideTheContainer", "flistCheckBuildSources",
]


def flistCheckBuildConfiguration(config):
    """Run the build's own configuration checks; one ok line when all pass."""
    from .commandBuild import T_CONFIGURATION_PREFLIGHTS
    listFindings = []
    for fnPreflight in T_CONFIGURATION_PREFLIGHTS:
        preflightResult = fnPreflight(config)
        if preflightResult is not None:
            preflightResult.sScope = S_SCOPE_PROJECT
            listFindings.append(preflightResult)
    if listFindings:
        return listFindings
    return [PreflightResult(
        sName="build-configuration", sLevel=S_LEVEL_OK, sScope=S_SCOPE_PROJECT,
        sMessage=(
            "vaibify.yml's fields, base image, system and Python package "
            "names and repository branches pass the build's own checks."),
        sMechanism=(
            "Runs commandBuild.T_CONFIGURATION_PREFLIGHTS, the checks the "
            "build and the dashboard's Rebuild run before they start."))]


def flistCheckBuildxForTheChain(config):
    """Say whether every Dockerfile the build reads can be built here."""
    from vaibify.cli.configLoader import fsDockerDir
    from vaibify.docker.buildKitRequirement import BuildKitRequiredError
    from vaibify.docker.imageBuilder import fnRefuseWhenChainNeedsBuildKit
    sMechanism = (
        "Reads every Dockerfile in the project's chain for syntax only "
        "BuildKit understands, and asks `docker buildx version` only when "
        "one has it.")
    try:
        fnRefuseWhenChainNeedsBuildKit(config, fsDockerDir())
    except BuildKitRequiredError as error:
        return [PreflightResult(
            sName="buildx-for-the-chain", sLevel=S_LEVEL_FAIL,
            sMessage=str(error), sCommand="vaibify setup-docker",
            sMechanism=sMechanism)]
    return [PreflightResult(
        sName="buildx-for-the-chain", sLevel=S_LEVEL_OK,
        sMessage="This machine can build every stage of the project's image.",
        sMechanism=sMechanism)]


def flistCheckBuildBesideTheContainer(config):
    """Say whether a Rebuild will build beside the container or stop it first."""
    from .commandBuild import fdictAssessBuildBesideContainer
    dictDecision = fdictAssessBuildBesideContainer(config.sProjectName)
    sMechanism = (
        "The Docker daemon's total memory, less the running container's "
        "memory cap, must leave the 4 GB a build is assumed to need.")
    bBeside = dictDecision["bBeside"]
    if bBeside is None:
        return [PreflightResult(
            sName="build-beside-container", sLevel=S_LEVEL_NOT_CHECKED,
            sMessage=dictDecision["sMessage"], sMechanism=sMechanism)]
    if bBeside:
        return [PreflightResult(
            sName="build-beside-container", sLevel=S_LEVEL_OK,
            sMessage="A Rebuild can build beside the running container. "
            + dictDecision["sMessage"], sMechanism=sMechanism)]
    return [PreflightResult(
        sName="build-beside-container", sLevel=S_LEVEL_WARN,
        sMessage="A Rebuild will stop the container first. "
        + dictDecision["sMessage"], sRemediation=dictDecision["sRemedy"],
        sCommand=dictDecision["sCommand"], sMechanism=sMechanism)]


def flistCheckBuildSources(config, fnOpen=None):
    """Report how each server the build downloads from is answering."""
    from .buildSourcesProbe import (
        S_STATE_ANSWERING, S_STATE_ERRORS, flistProbeBuildSources,
    )
    listResults = []
    for dictAnswer in flistProbeBuildSources(config, fnOpen):
        sLevel = (S_LEVEL_OK if dictAnswer["sState"] == S_STATE_ANSWERING
                  else S_LEVEL_WARN)
        listResults.append(PreflightResult(
            sName=f"build-source:{dictAnswer['sHost']}", sLevel=sLevel,
            sScope=S_SCOPE_HOST,
            sMessage=_fsDescribeSource(dictAnswer, S_STATE_ERRORS),
            sMechanism=(
                "An anonymous HEAD of " + dictAnswer["sUrl"] + ", sent only "
                "under --online.")))
    return listResults


def _fsDescribeSource(dictAnswer, sStateErrors):
    """Return one sentence on how a build source answered."""
    sHost = dictAnswer["sHost"]
    if dictAnswer["sState"] == sStateErrors:
        return (f"{sHost} is answering with errors ({dictAnswer['iStatus']}); "
                "builds will fail until it recovers.")
    if dictAnswer["iStatus"]:
        return f"{sHost} is answering (HTTP {dictAnswer['iStatus']})."
    return (f"{sHost} could not be reached from this computer: "
            f"{dictAnswer.get('sReason', 'no answer')}.")
