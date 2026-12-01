import argparse
import os
import signal
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import Mock

import pytest
from botocore.client import BaseClient
from botocore.stub import Stubber

from ssm_tools.resolver import InstanceResolver


@pytest.fixture(autouse=True)
def aws_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Isolate every test from the real AWS config, credentials and caches."""
    for var in list(os.environ):
        if var.startswith("AWS_"):
            monkeypatch.delenv(var)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Windows' ~
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "aws-config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "aws-credentials"))
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-southeast-2")


@pytest.fixture(autouse=True)
def signal_handlers() -> Iterator[None]:
    """Undo the handlers that the code under test installs."""
    signums = [signal.SIGINT, signal.SIGTERM] + ([signal.SIGHUP] if os.name == "posix" else [])
    handlers = {signum: signal.getsignal(signum) for signum in signums}
    yield
    for signum, handler in handlers.items():
        signal.signal(signum, handler)


@pytest.fixture
def cli_args() -> Callable[..., argparse.Namespace]:
    """Build the minimal argparse.Namespace the resolvers need."""

    def _make(**kwargs: Any) -> argparse.Namespace:
        return argparse.Namespace(**{"profile": None, "region": None, "cluster": None, **kwargs})

    return _make


@pytest.fixture
def web_instance(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Expose one instance to the real resolver and record AWS calls with the client's region."""
    web = {"InstanceId": "i-0123456789abcdef0", "InstanceName": "web", "HostName": "web.prod", "Addresses": []}
    monkeypatch.setattr(InstanceResolver, "get_list", lambda _: {web["InstanceId"]: web})
    calls = Mock()

    def api_call(client: BaseClient, operation: str, parameters: dict[str, Any]) -> Any:
        calls(client.meta.region_name, operation, parameters)
        return {"StartSession": {"SessionId": "s-1"}, "SendSSHPublicKey": {"Success": True}}[operation]

    monkeypatch.setattr(BaseClient, "_make_api_call", api_call)
    return calls


@pytest.fixture
def stub() -> Iterator[Callable[[Any], Stubber]]:
    """Activate a botocore Stubber on a client and assert all queued responses were consumed."""
    stubbers: list[Stubber] = []

    def _stub(client: Any) -> Stubber:
        stubber = Stubber(client)
        stubber.activate()
        stubbers.append(stubber)
        return stubber

    yield _stub

    for stubber in stubbers:
        stubber.assert_no_pending_responses()
        stubber.deactivate()
