"""Exercise the complete CLI API surface through the real SDK
transport.
"""

import json as jsonlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, TypeGuard, override

import httpx
import pytest
import respx
from click.testing import CliRunner
from hackerrank.api import api_operations, parse_api_object
from hackerrank.transports import Transport, TransportResponse
from hackerrank.types import JSONValue

from hackerrank_cli import create_cli


def _is_json_array(value: object, /) -> TypeGuard[Sequence[object]]:
    """Check whether the JSON decoder returned an array."""
    return isinstance(value, list)


def _is_json_object(value: object, /) -> TypeGuard[Mapping[object, object]]:
    """Check whether the JSON decoder returned an object."""
    return isinstance(value, dict)


def test_template_list_and_selected_detail() -> None:
    """Default SDK transport preserves template identity and full JSON."""
    base = "https://www.hackerrank.com/x/api/v3/interview_templates"
    templates = [
        {"id": "101", "name": "First", "questions": [201]},
        {"id": "102", "name": "Selected", "questions": [202, 203]},
    ]
    page = {
        "data": templates,
        "next": f"{base}?offset=2&limit=2",
        "total": 3,
        "page_total": 2,
        "offset": 0,
        "extra": {"preserved": True},
    }
    cli = create_cli(transport=None)
    with respx.mock(assert_all_called=True) as router:
        _ = router.get(url=base, params={"limit": "2"}).respond(
            status_code=200, json=page
        )
        _ = router.get(url=f"{base}/102").respond(
            status_code=200, json=templates[1]
        )
        listed = CliRunner().invoke(
            cli=cli,
            args=[
                "api",
                "call",
                "api_list_all_interview_templates",
                "--query",
                '{"limit":2}',
            ],
            env={"HACKERRANK_API_TOKEN": "synthetic"},
            catch_exceptions=False,
        )
        assert listed.exit_code == 0
        data = parse_api_object(text=listed.output)["data"]
        assert data == page
        assert _is_json_object(data)
        returned_templates = data["data"]
        assert _is_json_array(returned_templates)
        selected_template = returned_templates[1]
        assert _is_json_object(selected_template)
        selected_id = selected_template["id"]
        assert isinstance(selected_id, str)
        shown = CliRunner().invoke(
            cli=cli,
            args=[
                "api",
                "call",
                "api_show_interview_template",
                "--path",
                jsonlib.dumps(obj={"template_id": selected_id}),
            ],
            env={"HACKERRANK_API_TOKEN": "synthetic"},
            catch_exceptions=False,
        )
    assert shown.exit_code == 0
    assert parse_api_object(text=shown.output)["data"] == templates[1]


@dataclass(frozen=True)
class APITransport(Transport):
    """Record complete requests without external API access."""

    status: int
    content: bytes
    fail: bool
    requests: list[
        tuple[
            str,
            str,
            dict[str, str],
            dict[str, str | int] | None,
            Mapping[str, JSONValue] | None,
        ]
    ]

    @override
    def __call__(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        params: dict[str, str | int] | None,
        json: Mapping[str, JSONValue] | None,
        files: Mapping[str, tuple[str, bytes | BinaryIO, str]] | None,
    ) -> TransportResponse:
        """Capture SDK encoding and return a synthetic response."""
        assert files is None
        self.requests.append((method, url, headers, params, json))
        if self.fail:
            raise httpx.ConnectError(message="synthetic-secret")
        return TransportResponse(
            status_code=self.status,
            headers={"retry-after": "180"},
            content=self.content,
        )


def test_workspace_archives_survive_a_pending_combined_export() -> None:
    """Preserve the individual signed URLs in their original order."""
    artifacts = {
        "ai_session_archives": [
            "https://example.com/b.zip",
            "https://example.com/a.zip",
        ],
        "ai_sessions_url": {"state": "unavailable", "location": None},
    }
    payload = {"questions": [{"artifacts": artifacts}]}
    transport = APITransport(
        status=200,
        content=jsonlib.dumps(obj=payload).encode(),
        fail=False,
        requests=[],
    )
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=[
            "api",
            "call",
            "api_get_interview_artifacts",
            "--path",
            '{"interview_id":"123"}',
        ],
        env={"HACKERRANK_API_TOKEN": "synthetic"},
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert parse_api_object(text=result.output)["data"] == payload


def test_every_documented_operation_is_runnable(*, tmp_path: Path) -> None:
    """Cover all 76 operations, including writes, ATS and separate-token
    SCIM.
    """
    body = tmp_path / "body.json"
    _ = body.write_text(data="{}", encoding="utf-8")
    transport = APITransport(
        status=200, content=b'{"ok":true}', fail=False, requests=[]
    )
    cli = create_cli(transport=transport)
    for operation in api_operations().values():
        path = {
            str(object=value["name"]): "1"
            for value in operation.parameters
            if value["location"] == "path"
        }
        query = {
            str(object=value["name"]): "1"
            for value in operation.parameters
            if value["location"] == "query" and value["required"] is True
        }
        args = [
            "api",
            "call",
            operation.id,
            "--path",
            jsonlib.dumps(obj=path),
            "--query",
            jsonlib.dumps(obj=query),
        ]
        if operation.body_required:
            args.extend(["--body-file", str(object=body)])
        result = CliRunner().invoke(
            cli=cli,
            args=args,
            env={
                "HACKERRANK_API_TOKEN": "v3-synthetic",
                "HACKERRANK_SCIM_API_TOKEN": "scim-synthetic",
            },
            catch_exceptions=False,
        )
        assert result.exit_code == 0, result.output
        request = transport.requests[-1]
        assert request[0] == operation.method
        assert request[1].startswith(
            "https://services.hackerrank.com/scim/v2/"
            if operation.scim
            else "https://www.hackerrank.com/x/api/v3/"
        )
        assert request[2]["Authorization"] == (
            "Bearer scim-synthetic"
            if operation.scim
            else "Bearer v3-synthetic"
        )
        assert parse_api_object(text=result.output)["data"] == {"ok": True}


@pytest.mark.parametrize(argnames="dry_run", argvalues=[False, True])
@pytest.mark.parametrize(
    argnames="operation",
    argvalues=["api_create_question", "api_update_question"],
)
def test_question_prompt_validation_precedes_credentials(
    *, tmp_path: Path, dry_run: bool, operation: str
) -> None:
    """The SDK rejects unsupported prompt updates before any API call."""
    body = tmp_path / "body.json"
    _ = body.write_text(
        data=jsonlib.dumps(
            obj={"type": "code", "custom_system_prompt": "Hints"}
        ),
        encoding="utf-8",
    )
    transport = APITransport(
        status=200, content=b"{}", fail=False, requests=[]
    )
    arguments = [
        "api",
        "call",
        operation,
        "--path",
        '{"question_id":"1"}',
        "--body-file",
        str(object=body),
    ]
    if dry_run:
        arguments.append("--dry-run")
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=arguments,
        env={"HACKERRANK_API_TOKEN": ""},
        catch_exceptions=False,
    )
    assert result.exit_code != 0
    assert "not supported" in result.output
    assert transport.requests == []


def test_api_uses_prompt_limit_override(*, tmp_path: Path) -> None:
    """The override applies during preparation and execution."""
    payload = {"type": "fullstack", "custom_system_prompt": "x" * 40_001}
    body = tmp_path / "body.json"
    _ = body.write_text(data=jsonlib.dumps(obj=payload), encoding="utf-8")
    transport = APITransport(
        status=200, content=b"{}", fail=False, requests=[]
    )
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=[
            "api",
            "call",
            "api_create_question",
            "--body-file",
            str(object=body),
            "--system-prompt-max-chars",
            "40001",
        ],
        env={"HACKERRANK_API_TOKEN": "v3-synthetic"},
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert transport.requests[-1][4] == payload


def test_catalogue_help_and_schema_need_no_credentials() -> None:
    """Expose discoverable names and complete request schemas offline."""
    cli = create_cli(transport=None)
    listed = CliRunner().invoke(
        cli=cli, args=["api", "operations"], catch_exceptions=False
    )
    catalogue: object = jsonlib.loads(s=listed.output)
    assert _is_json_array(catalogue)
    operations: set[str] = set()
    for row in catalogue:
        assert _is_json_object(row)
        operation = row["operation"]
        assert isinstance(operation, str)
        operations.add(operation)
    assert operations == set(api_operations())
    described = CliRunner().invoke(
        cli=cli,
        args=["api", "describe", "api_create_user"],
        catch_exceptions=False,
    )
    description = parse_api_object(text=described.output)
    schema = description["operation"]
    assert _is_json_object(schema)
    assert schema["body_required"] is True
    invalid = CliRunner().invoke(cli=cli, args=["api", "describe", "missing"])
    assert invalid.exit_code != 0
    for args in [
        ["api", "--help"],
        ["api", "call", "--help"],
        ["api", "describe", "--help"],
    ]:
        result = CliRunner().invoke(cli=cli, args=args, catch_exceptions=False)
        assert result.exit_code == 0


@pytest.mark.parametrize(
    argnames="args",
    argvalues=[
        ["api", "call", "missing"],
        ["api", "call", "api_list_all_tests", "--path", "broken"],
        ["api", "call", "api_list_all_tests", "--path", "[]"],
        ["api", "call", "api_retrieve_user", "--path", '{"id":[]}'],
        ["api", "call", "api_retrieve_user", "--path", '{"id":true}'],
        ["api", "call", "api_retrieve_user"],
        ["api", "call", "api_create_user"],
        ["api", "call", "api_list_all_tests", "--query", '{"bad":{}}'],
    ],
)
def test_invalid_inputs_fail_before_network(*, args: list[str]) -> None:
    """Malformed request inputs never issue a mutation or credential
    lookup.
    """
    transport = APITransport(
        status=200, content=b"{}", fail=False, requests=[]
    )
    result = CliRunner().invoke(cli=create_cli(transport=transport), args=args)
    assert result.exit_code != 0
    assert transport.requests == []


def test_dry_run_and_stdin_body() -> None:
    """Validate writes offline and preserve exact request body values."""
    transport = APITransport(status=204, content=b"", fail=False, requests=[])
    cli = create_cli(transport=transport)
    args = [
        "api",
        "call",
        "api_update_interviewer_note",
        "--path",
        '{"interview_id":"1"}',
        "--body-file",
        "-",
    ]
    dry = CliRunner().invoke(
        cli=cli,
        args=[*args, "--dry-run"],
        env={"HACKERRANK_API_TOKEN": None},
        input='{"content":""}',
        catch_exceptions=False,
    )
    assert dry.exit_code == 0
    assert transport.requests == []
    saved = CliRunner().invoke(
        cli=cli,
        args=args,
        env={"HACKERRANK_API_TOKEN": "synthetic-secret"},
        input='{"content":"  line\\r\\n"}',
        catch_exceptions=False,
    )
    assert saved.exit_code == 0
    assert transport.requests[-1][4] == {"content": "  line\r\n"}
    assert parse_api_object(text=saved.output)["data"] is None
    invalid = CliRunner().invoke(cli=cli, args=args, input="broken")
    assert invalid.exit_code != 0


@pytest.mark.parametrize(argnames="credential", argvalues=["", "   "])
def test_missing_token(*, credential: str) -> None:
    """Empty and whitespace-only credentials fail without a request."""
    transport = APITransport(
        status=200, content=b"{}", fail=False, requests=[]
    )
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=["api", "call", "api_list_all_tests"],
        env={"HACKERRANK_API_TOKEN": credential},
    )
    assert result.exit_code != 0
    assert transport.requests == []


@pytest.mark.parametrize(argnames="failure", argvalues=[False, True])
def test_api_failures_do_not_print_credentials(*, failure: bool) -> None:
    """Keep API error bodies and transport exceptions out of command
    output.
    """
    transport = APITransport(
        status=403,
        content=b'{"errors":["synthetic-secret"]}',
        fail=failure,
        requests=[],
    )
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=["api", "call", "api_list_all_tests"],
        env={"HACKERRANK_API_TOKEN": "synthetic-secret"},
    )
    assert result.exit_code != 0
    assert "synthetic-secret" not in result.output
