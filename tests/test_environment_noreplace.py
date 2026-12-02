from pathlib import PurePosixPath as P

from marshalyard.config import parse_config
from marshalyard.environment import check_environment
from marshalyard.memoryfs import MemoryFileSystem
from marshalyard.models import Flavor

TEXT = (
    "version = 1\n[settings]\nroots = ['/base']\n"
    "[[rule]]\nname = 'r'\nsource = '/base/in'\nextensions = ['pdf']\n"
    "destination = '/base/out/{ext}'\n"
)


def setup(supported):
    result = parse_config(TEXT, Flavor.POSIX, P("/home/u"))
    assert result.config is not None, result.issues
    fs = MemoryFileSystem()
    fs.add_dir(P("/base/in"))
    fs.supports_no_replace = supported
    return fs, result.config


def test_missing_no_replace_support_is_an_environment_error():
    fs, config = setup(False)
    assert "ENV_NOREPLACE_UNAVAILABLE" in [issue.code for issue in check_environment(fs, config)]


def test_normal_environment_has_no_such_issue():
    fs, config = setup(True)
    assert "ENV_NOREPLACE_UNAVAILABLE" not in [issue.code for issue in check_environment(fs, config)]
