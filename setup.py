"""Register native wheel commands before Rust build hooks extend them."""

import importlib.util as moduleImportUtilities
from pathlib import Path
import sys as moduleSystem

import setuptools as moduleSetuptools


genericSpecification = moduleImportUtilities.spec_from_file_location(
    "buildWheel", Path(__file__).with_name("buildWheel.py"),
)
if genericSpecification is None or genericSpecification.loader is None:
    raise RuntimeError("Native wheel commands have no Python source loader.")
moduleWheelCommands = moduleImportUtilities.module_from_spec(genericSpecification)
moduleSystem.modules[genericSpecification.name] = moduleWheelCommands
try:
    genericSpecification.loader.exec_module(moduleWheelCommands)
except Exception as error:
    raise RuntimeError("Cannot load native wheel commands from buildWheel.py.") from error

moduleSetuptools.setup(cmdclass={
    "bdist_wheel": moduleWheelCommands.NativeWheel,
    "editable_wheel": moduleWheelCommands.NativeEditableWheel,
})
