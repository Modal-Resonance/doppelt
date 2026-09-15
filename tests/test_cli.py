from tests.conftest import invoke


def test_version_command_exits_successfully() -> None:
    result = invoke(["version"])
    assert result.exit_code == 0
