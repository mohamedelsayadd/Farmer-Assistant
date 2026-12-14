import json
import logging

import pytest
from agents import FunctionTool
from agents.tool_context import ToolContext

import httpx

from agent.tools import (
    PLANT_DIAGNOSIS_FAILED_REPLIES,
    SUPPORT_TOOLS,
    TOOLS,
    AgentContext,
    ask_device_choice,
    get_current_alerts,
    get_current_readings,
    get_devices_ids,
    get_devices_status,
    get_last_duration_summary,
    get_specific_time_readings,
    paginate_snapshot,
    plant_diseases_detection,
    register_complaint,
    reply_language,
)
from conftest import FakeToolCache, build_settings
from models.schemas.chat import UploadedImage
from providers.renile_client import ReNileClient
from services.chat_request_processor import IMAGE_UPLOAD_MESSAGE

SCHEMAS = {
    tool.name: {"description": tool.description, "parameters": tool.params_json_schema}
    for tool in TOOLS + SUPPORT_TOOLS
}


def test_tool_schemas_do_not_expose_jwt_or_runtime() -> None:
    tool_payload = json.dumps(SCHEMAS).lower()

    assert "jwt" not in tool_payload
    assert "authorization" not in tool_payload
    assert "runtime" not in tool_payload
    assert "image" not in json.dumps([schema["parameters"] for schema in SCHEMAS.values()]).lower()


def test_exposed_tool_names() -> None:
    assert {tool.name for tool in SUPPORT_TOOLS} == {"get_devices_status", "register_complaint"}
    assert {tool.name for tool in TOOLS} == {
        "plant_diseases_detection",
        "get_current_readings",
        "get_current_alerts",
        "get_devices_ids",
        "ask_device_choice",
        "get_last_duration_summary",
        "get_specific_time_readings",
    }


@pytest.mark.parametrize(
    "name",
    ["get_devices_ids", "plant_diseases_detection", "get_devices_status", "get_current_alerts", "ask_device_choice"],
)
def test_argumentless_tools_have_no_agent_arguments(name: str) -> None:
    assert SCHEMAS[name]["parameters"]["properties"] == {}


@pytest.mark.parametrize("name", ["get_last_duration_summary", "get_specific_time_readings"])
def test_historical_tool_schemas_are_safe(name: str) -> None:
    parameters = SCHEMAS[name]["parameters"]

    assert parameters["required"] == ["device_id", "start_time"]
    assert set(parameters["properties"]) == {"device_id", "start_time"}
    assert "data_type" not in parameters["properties"]


def test_register_complaint_schema_has_only_complaint_fields() -> None:
    parameters = SCHEMAS["register_complaint"]["parameters"]

    assert set(parameters["properties"]) == {"device", "name", "phone", "description"}
    assert "key" not in json.dumps(SCHEMAS["register_complaint"]).lower()


BACKEND_CURRENT_READINGS = {
    "project_name": "Farm 1",
    "generated_at": "2026-08-09T12:00:00Z",
    "devices": [
        {
            "device_id": "device-1",
            "device_name": "Device 1",
            "readings": [
                {
                    "sensor": "Battery_level",
                    "value": 99,
                    "unit": "%",
                    "lower_limit": 20,
                    "upper_limit": 100,
                    "status": "normal",
                    "timestamp": "2026-06-19T10:00:00Z",
                    "age_seconds": 143,
                }
            ],
        }
    ],
}

BACKEND_DEVICES_IDS = [{"_id": "device-1", "name": "Device 1"}]

BACKEND_DEVICES_STATUS = {
    "devices": [
        {
            "id": "device-1",
            "name": "Device 1",
            "connectivityType": "4G",
            "connectivityRenewType": "manual",
            "expiration_date": "2026-09-01",
            "readings": {
                "temperature": {
                    "value": 28.5,
                    "unit": "°C",
                    "last_read_at": "2026-09-23T10:00:00+03:00",
                    "normal_range": {"min": 15, "max": 35},
                }
            },
        }
    ]
}


BACKEND_OPEN_ALERTS = [
    {"id": "alert-1", "device": "device-1", "sensor": "Temperature", "started_at": "2026-12-08T06:00:00Z", "read": False},
    {"id": "alert-2", "device": "foreign", "sensor": "Humidity", "started_at": "2026-12-08T07:00:00Z", "read": True},
]


class FakeReNileClient:
    def __init__(self, open_alerts: list[dict] | None = None) -> None:
        self.open_alerts = BACKEND_OPEN_ALERTS if open_alerts is None else open_alerts

    async def get_open_alerts(self, jwt: str) -> list[dict]:
        assert jwt == "runtime-jwt"
        return self.open_alerts

    async def get_current_readings(self, jwt: str) -> dict:
        assert jwt == "runtime-jwt"
        return BACKEND_CURRENT_READINGS

    async def get_devices_ids(self, jwt: str) -> list[dict]:
        assert jwt == "runtime-jwt"
        return BACKEND_DEVICES_IDS

    async def get_devices_status(self, jwt: str) -> dict:
        assert jwt == "runtime-jwt"
        return BACKEND_DEVICES_STATUS

    async def get_last_duration_summary(self, jwt: str, device_id: str, start_time: str) -> dict:
        assert jwt == "runtime-jwt"
        assert device_id == "device-1"
        assert start_time == "2026-06-01 00:00"
        return {
            "CO2": {
                "labels": ["2026-06-01T00:00:00.000Z"],
                "data": [{"$numberDecimal": "505.94"}],
            }
        }

    async def get_specific_time_readings(self, jwt: str, device_id: str, start_time: str) -> dict:
        assert jwt == "runtime-jwt"
        assert device_id == "device-1"
        assert start_time == "2026-06-01 00:00"
        return {
            "CO2": {
                "labels": ["2026-06-01T04:00:00.000Z"],
                "data": [{"$numberDecimal": "532.55"}],
            }
        }


class FakePlantDiseaseClient:
    async def predict(self, image_bytes: bytes, filename: str, content_type: str | None) -> dict:
        assert image_bytes == b"fake-image"
        assert filename == "plant.jpg"
        assert content_type == "image/jpeg"
        return {
            "is_plant": True,
            "disease": "potato early blight",
            "is_healthy": False,
            "confidence": 0.636,
            "source": "yolo",
            "message": "نصيحة عربية",
        }


def _context(tool_cache: FakeToolCache | None = None, image: UploadedImage | None = None) -> AgentContext:
    return AgentContext(
        conversation_id="conversation-1",
        jwt="runtime-jwt",
        renile_client=FakeReNileClient(),  # type: ignore[arg-type]
        tool_cache=tool_cache or FakeToolCache(),  # type: ignore[arg-type]
        plant_disease_client=FakePlantDiseaseClient(),  # type: ignore[arg-type]
        image=image,
    )


async def invoke(tool: FunctionTool, context: AgentContext, **arguments: str) -> str:
    """Run a decorated tool the way the SDK runner does, including its failure handler."""
    tool_arguments = json.dumps(arguments)
    tool_context = ToolContext(
        context=context, tool_name=tool.name, tool_call_id="call-1", tool_arguments=tool_arguments
    )
    return await tool.on_invoke_tool(tool_context, tool_arguments)


async def test_current_readings_tool_returns_backend_response_unchanged() -> None:
    result = await invoke(get_current_readings, _context())

    assert json.loads(result) == BACKEND_CURRENT_READINGS


def test_current_readings_schema_has_only_start_device() -> None:
    parameters = SCHEMAS["get_current_readings"]["parameters"]

    assert set(parameters["properties"]) == {"start_device"}
    assert parameters["properties"]["start_device"]["type"] == "integer"
    assert parameters["properties"]["start_device"]["default"] == 1
    assert "page" not in json.dumps(parameters).lower()


def _snapshot(devices_per_project: dict[str, int]) -> dict:
    return {
        "generated_at": "2026-11-25T08:29:55Z",
        "project_count": len(devices_per_project),
        "device_count": sum(devices_per_project.values()),
        "projects": [
            {
                "project_id": f"id-{name}",
                "project_name": name,
                "devices": [{"device_id": f"{name}-{i}", "device_name": f"{name}_{i:02d}", "readings": []} for i in range(count)],
            }
            for name, count in devices_per_project.items()
        ],
    }


def _page_device_names(page: dict) -> list[str]:
    return [device["device_name"] for project in page["projects"] for device in project["devices"]]


def test_paginate_snapshot_splits_devices_across_projects() -> None:
    snapshot = _snapshot({"B": 4, "A": 8})

    first = paginate_snapshot(snapshot, 1, 10)
    second = paginate_snapshot(snapshot, 11, 10)

    assert _page_device_names(first) == [f"A_{i:02d}" for i in range(8)] + ["B_00", "B_01"]
    assert [project["project_name"] for project in first["projects"]] == ["A", "B"]
    assert first["pagination"] == {"total_devices": 12, "first_device": 1, "last_device": 10, "has_more": True}
    assert _page_device_names(second) == ["B_02", "B_03"]
    assert second["pagination"] == {"total_devices": 12, "first_device": 11, "last_device": 12, "has_more": False}
    assert second["device_count"] == 12 and second["generated_at"] == snapshot["generated_at"]


def test_paginate_snapshot_small_account_fits_one_page_and_out_of_range_is_empty() -> None:
    snapshot = _snapshot({"A": 3})

    assert _page_device_names(paginate_snapshot(snapshot, 1, 10)) == ["A_00", "A_01", "A_02"]
    assert paginate_snapshot(snapshot, 1, 10)["pagination"]["has_more"] is False
    assert paginate_snapshot(snapshot, 50, 10)["projects"] == []
    assert paginate_snapshot(snapshot, 0, 10)["projects"] == []


async def test_current_readings_tool_returns_requested_page_from_one_cached_snapshot() -> None:
    snapshot = _snapshot({"A": 25})
    tool_cache = FakeToolCache({("get_current_readings", "{}"): snapshot})

    result = json.loads(await invoke(get_current_readings, _context(tool_cache), start_device=21))

    assert _page_device_names(result) == [f"A_{i:02d}" for i in range(20, 25)]
    assert result["pagination"]["has_more"] is False
    assert tool_cache.stored_results == []


async def test_current_readings_tool_logs_do_not_include_jwt(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    await invoke(get_current_readings, _context())

    assert "runtime-jwt" not in caplog.text
    assert "tool_call_completed tool_name=get_current_readings" in caplog.text


async def test_current_readings_tool_caches_result_per_conversation() -> None:
    tool_cache = FakeToolCache()

    await invoke(get_current_readings, _context(tool_cache))

    assert tool_cache.stored_results == [("conversation-1", "get_current_readings", {}, BACKEND_CURRENT_READINGS)]


async def test_current_alerts_tool_adds_device_names_and_is_not_cached(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    tool_cache = FakeToolCache()

    result = json.loads(await invoke(get_current_alerts, _context(tool_cache)))

    assert result == {
        "alerts": [
            {**BACKEND_OPEN_ALERTS[0], "device_name": "Device 1"},
            {**BACKEND_OPEN_ALERTS[1], "device_name": None},
        ]
    }
    assert [tool for _, tool, _, _ in tool_cache.stored_results] == ["get_devices_ids"]
    assert "runtime-jwt" not in caplog.text


async def test_current_alerts_tool_without_alerts_skips_device_list() -> None:
    tool_cache = FakeToolCache()
    context = _context(tool_cache)
    context.renile_client = FakeReNileClient(open_alerts=[])  # type: ignore[assignment]

    result = json.loads(await invoke(get_current_alerts, context))

    assert result == {"alerts": []}
    assert tool_cache.stored_results == []


async def test_renile_open_alerts_calls_alert_events_api(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _renile_client_answering(monkeypatch, {"events": BACKEND_OPEN_ALERTS})

    events = await ReNileClient(build_settings()).get_open_alerts("runtime-jwt")

    assert events == BACKEND_OPEN_ALERTS
    assert [(r.method, r.url.path, r.headers["Authorization"]) for r in requests] == [
        ("GET", "/api/v1/alert-events/open", "JWT runtime-jwt")
    ]


@pytest.mark.parametrize("body", [[], {"events": None}, {"detail": "error"}])
async def test_renile_open_alerts_rejects_unexpected_shape(monkeypatch: pytest.MonkeyPatch, body: object) -> None:
    _renile_client_answering(monkeypatch, body)

    with pytest.raises(ValueError):
        await ReNileClient(build_settings()).get_open_alerts("runtime-jwt")


async def test_devices_ids_tool_returns_backend_response_unchanged() -> None:
    result = await invoke(get_devices_ids, _context())

    assert json.loads(result) == BACKEND_DEVICES_IDS


async def test_devices_status_tool_fetches_fresh_and_saves_result(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    tool_cache = FakeToolCache({("get_devices_status", "{}"): {"devices": [{"id": "stale"}]}})

    result = await invoke(get_devices_status, _context(tool_cache))

    assert json.loads(result) == BACKEND_DEVICES_STATUS
    assert [(tool, arguments, stored) for _, tool, arguments, stored in tool_cache.stored_results] == [
        ("get_devices_status", {}, BACKEND_DEVICES_STATUS)
    ]
    assert "runtime-jwt" not in caplog.text


def _renile_client_answering(
    monkeypatch: pytest.MonkeyPatch, body: object, status_code: int = 200
) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status_code, json=body)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs)
    )
    return requests


async def test_renile_devices_status_calls_devices_summary_api(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _renile_client_answering(monkeypatch, BACKEND_DEVICES_STATUS)

    response = await ReNileClient(build_settings()).get_devices_status("runtime-jwt")

    assert response == BACKEND_DEVICES_STATUS
    assert [(r.method, r.url.path, r.headers["Authorization"]) for r in requests] == [
        ("GET", "/api/v1/devices/summary", "JWT runtime-jwt")
    ]


@pytest.mark.parametrize("body", [[], {"devices": None}, {"detail": "error"}])
async def test_renile_devices_status_rejects_unexpected_shape(monkeypatch: pytest.MonkeyPatch, body: object) -> None:
    _renile_client_answering(monkeypatch, body)

    with pytest.raises(ValueError):
        await ReNileClient(build_settings()).get_devices_status("runtime-jwt")


async def test_renile_create_complaint_posts_with_api_key_not_jwt(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _renile_client_answering(monkeypatch, {"id": "complaint-1", "status": "new"}, status_code=201)

    response = await ReNileClient(build_settings()).create_complaint("device-1", "Ali", "01001234567", "وصف")

    assert response == {"id": "complaint-1", "status": "new"}
    [request] = requests
    assert (request.method, request.url.path, request.headers["x-api-key"]) == (
        "POST",
        "/api/v1/complaints",
        "test-complaints-key",
    )
    assert "Authorization" not in request.headers
    assert json.loads(request.content) == {
        "device_id": "device-1",
        "name": "Ali",
        "phone": "01001234567",
        "description": "وصف",
    }


async def test_last_duration_summary_tool_returns_processed_api_response() -> None:
    result = await invoke(
        get_last_duration_summary, _context(), device_id="device-1", start_time="2026-06-01 00:00"
    )

    assert json.loads(result) == {
        "device_id": "device-1",
        "start_time": "2026-06-01 00:00",
        "data_type": "month",
        "daily_rows": [{"date": "2026-06-01", "CO2": 505.94}],
    }


async def test_specific_time_readings_tool_returns_processed_api_response() -> None:
    result = await invoke(
        get_specific_time_readings, _context(), device_id="Device 1", start_time="2026-06-01 00:00"
    )

    assert json.loads(result) == {
        "device_id": "device-1",
        "start_time": "2026-06-01 00:00",
        "data_type": "day",
        "hourly_rows": [{"timestamp": "2026-06-01T04:00:00.000Z", "CO2": 532.55}],
    }


async def test_plant_diseases_detection_tool_returns_backend_response_unchanged() -> None:
    tool_cache = FakeToolCache()
    image = UploadedImage(filename="plant.jpg", content_type="image/jpeg", content=b"fake-image")

    context = _context(tool_cache, image=image)

    result = await invoke(plant_diseases_detection, context)

    assert json.loads(result) == {
        "is_plant": True,
        "disease": "potato early blight",
        "is_healthy": False,
        "confidence": 0.636,
        "source": "yolo",
        "message": "نصيحة عربية",
    }
    assert tool_cache.stored_results == []
    assert context.plant_prediction == json.loads(result)


async def test_plant_diseases_detection_tool_requires_an_image() -> None:
    context = _context()

    result = await invoke(plant_diseases_detection, context)

    assert result == PLANT_DIAGNOSIS_FAILED_REPLIES["ar"]
    assert context.plant_prediction is None


class FailingPlantDiseaseClient:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def predict(self, image_bytes: bytes, filename: str, content_type: str | None) -> dict:
        raise self.error


_PREDICT_REQUEST = httpx.Request("POST", "http://plant/api/v1/predict")


@pytest.mark.parametrize(
    ("error", "logged"),
    [
        (httpx.HTTPStatusError("boom", request=_PREDICT_REQUEST, response=httpx.Response(500, request=_PREDICT_REQUEST)), "status_code=500"),
        (httpx.ReadTimeout("timed out", request=_PREDICT_REQUEST), "status_code=None error_type=ReadTimeout"),
    ],
)
@pytest.mark.parametrize(("user_messages", "language"), [(["شخص النبات"], "ar"), (["What disease is this?"], "en")])
async def test_plant_tool_failure_returns_fixed_reply(
    caplog: pytest.LogCaptureFixture, error: Exception, logged: str, user_messages: list[str], language: str
) -> None:
    context = _context(image=UploadedImage(filename="plant.jpg", content_type="image/jpeg", content=b"fake-image"))
    context.plant_disease_client = FailingPlantDiseaseClient(error)  # type: ignore[assignment]
    context.user_messages = user_messages

    result = await invoke(plant_diseases_detection, context)

    assert result == PLANT_DIAGNOSIS_FAILED_REPLIES[language]
    assert context.plant_failed is True
    assert context.plant_prediction is None
    assert "plant_diagnosis_failed conversation_id=conversation-1" in caplog.text
    assert logged in caplog.text


@pytest.mark.parametrize(
    ("user_messages", "expected"),
    [
        (["عايز قراءات امبارح"], "ar"),
        (["Show yesterday readings"], "en"),
        (["عايز readings امبارح"], "ar"),
        (["What happened yesterday?", IMAGE_UPLOAD_MESSAGE], "en"),
        ([IMAGE_UPLOAD_MESSAGE], "ar"),
        (["Show yesterday readings", "8"], "en"),
        ([], "ar"),
    ],
)
def test_reply_language(user_messages: list[str], expected: str) -> None:
    assert reply_language(user_messages) == expected


@pytest.mark.parametrize(
    ("user_messages", "expected"),
    [
        (["ايه اللي حصل في مزرعتي امبارح"], "من فضلك اختار الجهاز المطلوب:\n1. Device 1\n\nاكتب اسم الجهاز أو رقم الاختيار."),
        (["What happened yesterday?"], "Please choose the device you mean:\n1. Device 1\n\nReply with the device name or its number."),
    ],
)
async def test_ask_device_choice_lists_real_devices_in_order(user_messages: list[str], expected: str) -> None:
    tool_cache = FakeToolCache()
    context = _context(tool_cache)
    context.user_messages = user_messages

    result = await invoke(ask_device_choice, context)

    assert result == expected
    assert tool_cache.stored_results == [("conversation-1", "get_devices_ids", {}, BACKEND_DEVICES_IDS)]


class NoDevicesReNileClient(FakeReNileClient):
    async def get_devices_ids(self, jwt: str) -> list[dict]:
        return []


class DownReNileClient(FakeReNileClient):
    async def get_devices_ids(self, jwt: str) -> list[dict]:
        raise httpx.ConnectError("renile down")


@pytest.mark.parametrize("client", [NoDevicesReNileClient(), DownReNileClient()])
async def test_ask_device_choice_without_devices_or_on_failure_returns_unavailable(
    caplog: pytest.LogCaptureFixture, client: FakeReNileClient
) -> None:
    context = _context()
    context.renile_client = client  # type: ignore[assignment]
    context.user_messages = ["قراءات امبارح"]

    result = await invoke(ask_device_choice, context)

    assert result == "عذراً، البيانات غير متاحة حالياً."
    assert "device_choice_failed conversation_id=conversation-1" in caplog.text


def _complaint_context(user_messages: list[str] | None = None) -> AgentContext:
    context = _context(FakeToolCache({("get_devices_status", "{}"): BACKEND_DEVICES_STATUS}))
    context.renile_client = ReNileClient(build_settings())
    context.user_messages = ["الجهاز واقف", "Ali 01001234567"] if user_messages is None else user_messages
    return context


COMPLAINT_ARGS = {"name": "Ali", "phone": "01001234567", "description": "الجهاز واقف"}


async def test_register_complaint_resolves_device_name_and_logs_only_the_id(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    requests = _renile_client_answering(monkeypatch, {"id": "complaint-1", "status": "new"}, status_code=201)

    result = await invoke(register_complaint, _complaint_context(), device="device 1", **COMPLAINT_ARGS)

    assert json.loads(result) == {"registered": True}
    assert [json.loads(r.content)["device_id"] for r in requests] == ["device-1"]
    assert "complaint_registered conversation_id=conversation-1 complaint_id=complaint-1" in caplog.text
    for secret in ("01001234567", "Ali", "test-complaints-key", "runtime-jwt"):
        assert secret not in caplog.text


async def test_register_complaint_rejects_foreign_device_without_calling_api(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _renile_client_answering(monkeypatch, {"id": "complaint-1"}, status_code=201)

    result = await invoke(register_complaint, _complaint_context(), device="ffffffffffffffffffffffff", **COMPLAINT_ARGS)

    assert json.loads(result) == {"registered": False, "devices": ["Device 1"]}
    assert requests == []


async def test_register_complaint_reports_invalid_phone(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"error": "Invalid complaint", "field": "phone", "message": "phone must be 7-15 digits."}
    _renile_client_answering(monkeypatch, body, status_code=400)

    result = await invoke(register_complaint, _complaint_context(), device="device-1", **COMPLAINT_ARGS)

    assert json.loads(result) == {"registered": False, "invalid_field": "phone"}


@pytest.mark.parametrize(("status_code", "logged"), [(500, "status_code=500"), (401, "status_code=401")])
async def test_register_complaint_api_failure_is_logged_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, status_code: int, logged: str
) -> None:
    _renile_client_answering(monkeypatch, {"message": "error"}, status_code=status_code)

    result = await invoke(register_complaint, _complaint_context(), device="device-1", **COMPLAINT_ARGS)

    assert json.loads(result) == {"registered": False}
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors == [f"complaint_failed conversation_id=conversation-1 {logged}"]
    assert "01001234567" not in caplog.text


async def test_register_complaint_timeout_is_logged_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs)
    )

    result = await invoke(register_complaint, _complaint_context(), device="device-1", **COMPLAINT_ARGS)

    assert json.loads(result) == {"registered": False}
    assert "complaint_failed conversation_id=conversation-1 error_type=ConnectTimeout" in caplog.text


async def test_register_complaint_rejects_phone_the_user_never_typed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    requests = _renile_client_answering(monkeypatch, {"id": "complaint-1"}, status_code=201)

    result = await invoke(
        register_complaint, _complaint_context(["الجهاز واقف", "أيوه"]), device="device-1", **COMPLAINT_ARGS
    )

    assert json.loads(result) == {"registered": False, "missing": "name_and_phone"}
    assert requests == []
    assert "complaint_phone_not_from_user conversation_id=conversation-1" in caplog.text
    assert "01001234567" not in caplog.text


@pytest.mark.parametrize(
    ("typed", "phone"),
    [("اسمي علي ٠١٠٠١٢٣٤٥٦٧", "01001234567"), ("Ali +20 100 123 4567", "+201001234567"), ("Ali 0100 123 4567", "01001234567"),
     ("Ali 01001234567", "+20 100 123 4567"), ("Ali 01001234567", "00201001234567"), ("Ali +201001234567", "01001234567")],
)
async def test_register_complaint_accepts_phone_the_user_typed(
    monkeypatch: pytest.MonkeyPatch, typed: str, phone: str
) -> None:
    requests = _renile_client_answering(monkeypatch, {"id": "complaint-1"}, status_code=201)

    result = await invoke(
        register_complaint,
        _complaint_context([typed]),
        device="device-1",
        **{**COMPLAINT_ARGS, "phone": phone},
    )

    assert json.loads(result) == {"registered": True}
    assert len(requests) == 1
