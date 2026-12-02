"""Collect license files from the build environment for the downloadable Mac bundle."""
from importlib.metadata import distributions
from pathlib import Path
import shutil


def collect(destination):
    destination.mkdir(parents=True, exist_ok=True)
    for package in distributions():
        name = package.metadata["Name"]
        for item in package.files or ():
            words = {part.lower() for part in item.parts}
            if not (item.name.lower().startswith(("license", "copying", "notice")) or "licenses" in words):
                continue
            if ".." in item.parts or item.is_absolute() or item.suffix in (".py", ".pyc", ".so"):
                continue
            source = Path(package.locate_file(item))
            if source.is_file():
                target = destination / name / item
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)


if __name__ == "__main__":
    import sys
    collect(Path(sys.argv[1]))
