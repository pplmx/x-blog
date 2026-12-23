"""AppException envelope and global handler contract tests."""

import json

import pytest

from app.core.exceptions import AppException, ErrorCode


def test_error_codes_are_stable_strings():
    assert ErrorCode.NOT_FOUND.value == "NOT_FOUND"
    assert ErrorCode.INVALID_INPUT.value == "INVALID_INPUT"
    assert ErrorCode.DUPLICATE_NAME.value == "DUPLICATE_NAME"


def test_app_exception_to_dict_preserves_code_message_details():
    exc = AppException(
        ErrorCode.INVALID_INPUT,
        "bad value",
        status_code=422,
        details={"field": "title"},
    )
    assert exc.status_code == 422
    assert exc.to_dict() == {
        "code": "INVALID_INPUT",
        "message": "bad value",
        "details": {"field": "title"},
    }


def test_app_exception_defaults_empty_details():
    exc = AppException(ErrorCode.NOT_FOUND, "missing", status_code=404)
    assert exc.to_dict()["details"] == {}


@pytest.mark.asyncio
async def test_global_handler_renders_app_exception_envelope():
    from app.main import app, app_exception_handler

    exc = AppException(
        ErrorCode.FORBIDDEN,
        "denied",
        status_code=403,
        details={"reason": "scope"},
    )
    response = await app_exception_handler(None, exc)  # type: ignore[arg-type]
    assert response.status_code == 403
    payload = json.loads(response.body)
    assert payload == {
        "error": {
            "code": "FORBIDDEN",
            "message": "denied",
            "details": {"reason": "scope"},
        }
    }
    assert app.exception_handlers[AppException] is app_exception_handler
