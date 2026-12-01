import os

import pytest


@pytest.fixture(autouse=True)
def private_installer_test_umask(request):
    if request.path.name not in {'test_bashrc.py', 'test_bashrc_recovery.py', 'test_cli.py'}:
        yield
        return
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)
