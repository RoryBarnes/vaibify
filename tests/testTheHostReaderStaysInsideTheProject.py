"""The host reader never opens a file outside the project.

A project can declare any path as a script, and the determinism scan
reads what is declared. The host reader once joined that path to the
project folder and opened the result, so ``../elsewhere.py``, or a link
pointing out of the project, was read. Hashing already refused both.
"""

import pytest

from vaibify.reproducibility.repoFiles import HostRepoFiles

pytestmark = pytest.mark.falsification


@pytest.fixture
def filesProject(tmp_path):
    pathRepo = tmp_path / "repo"
    (pathRepo / "stepOne").mkdir(parents=True)
    (pathRepo / "stepOne" / "run.py").write_text("inside")
    pathOutside = tmp_path / "repoSibling"
    pathOutside.mkdir()
    (pathOutside / "run.py").write_text("outside")
    (pathRepo / "fileLink.py").symlink_to(pathOutside / "run.py")
    (pathRepo / "folderLink").symlink_to(pathOutside)
    (pathRepo / "insideLink.py").symlink_to(pathRepo / "stepOne" / "run.py")
    return HostRepoFiles(str(pathRepo))


@pytest.mark.parametrize("sPath", [
    "../repoSibling/run.py", "stepOne/../../repoSibling/run.py",
    "fileLink.py", "folderLink/run.py",
])
def test_a_path_that_leaves_the_project_is_refused(filesProject, sPath):
    """By name or by link, as text or as bytes, with an OSError.

    Callers already treat an OSError as "could not read this file".

    Kills: opening the joined path without comparing it with the root
    """
    with pytest.raises(OSError, match="outside the project"):
        filesProject.fsReadText(sPath)
    with pytest.raises(OSError, match="outside the project"):
        filesProject.fbaReadBytes(sPath)


@pytest.mark.parametrize("sPath", [
    "stepOne/run.py", "insideLink.py", "stepOne/../stepOne/run.py",
])
def test_a_path_that_stays_inside_is_still_read(filesProject, sPath):
    """A link to another file of the same project keeps working.

    Kills: refusing every path
    """
    assert filesProject.fsReadText(sPath) == "inside"
    assert filesProject.fbaReadBytes(sPath) == b"inside"


def test_a_missing_file_still_says_it_is_missing(filesProject):
    """The callers that tell "gone" from "unreadable" still can.

    Kills: refusing every path
    """
    with pytest.raises(FileNotFoundError):
        filesProject.fsReadText("stepOne/gone.py")


def test_an_absolute_path_is_never_a_project_path(filesProject, tmp_path):
    """The check and the open once read a leading slash differently.

    The check took the path as absolute, and passed one inside the
    project; the open put it under the project, where a link waited.

    Kills: checking an absolute path instead of refusing it
    """
    pathRepo = tmp_path / "repo"
    sAbsolute = str(pathRepo / "bait")
    pathBait = pathRepo / sAbsolute.lstrip("/")
    pathBait.parent.mkdir(parents=True)
    pathBait.symlink_to(tmp_path / "repoSibling" / "run.py")
    with pytest.raises(OSError, match="outside the project"):
        filesProject.fsReadText(sAbsolute)


def test_with_no_project_folder_nothing_is_read(tmp_path, monkeypatch):
    """An unset folder must not turn into the hub's current folder.

    Kills: resolving an empty root
    """
    (tmp_path / "here.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    filesNowhere = HostRepoFiles(None)
    with pytest.raises(OSError, match="outside the project"):
        filesNowhere.fsReadText("here.json")
    assert not filesNowhere.fbIsFile("here.json")
    assert filesNowhere.flistListJsonFilenames("") == []
    assert filesNowhere.fdictStatMtimes(["here.json"]) == {}


@pytest.mark.parametrize("sFolder", ["../repoSibling", "folderLink"])
def test_nothing_outside_is_seen_listed_or_timed(
    filesProject, tmp_path, sFolder,
):
    """That a file exists, its name and its time are also outside facts.

    Kills: asking the disk about a path that leaves the project
    """
    (tmp_path / "repoSibling" / "notes.json").write_text("{}")
    assert not filesProject.fbIsDir(sFolder)
    assert not filesProject.fbIsFile(sFolder + "/run.py")
    assert filesProject.flistListJsonFilenames(sFolder) == []
    assert filesProject.fdictStatMtimes([sFolder + "/run.py"]) == {}
    assert filesProject.fbIsDir("stepOne")
    assert filesProject.fbIsDir("")
    assert filesProject.fbIsFile("insideLink.py")
    assert list(filesProject.fdictStatMtimes(["insideLink.py"])) == [
        "insideLink.py"]
