"""Offline controls for the second runtime prototype; no model inference."""

import base64
import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import hermes_quickcheck as host  # noqa: E402
import hermes_quickcheck_report as hermes_report  # noqa: E402
import pydantic_quickcheck as cli  # noqa: E402
import pydantic_quickcheck_native as runtime  # noqa: E402
import pydantic_quickcheck_report as report  # noqa: E402
import quickcheck_pack as pack  # noqa: E402

IMAGE = "sha256:" + "a" * 64
MODEL = "fixture-local"


@pytest.mark.parametrize("adapter", [host, cli])
@pytest.mark.parametrize(
    "failure,reason,counts",
    [
        ("timeout", "candidate-timeout", {"host_model_calls": 0}),
        ("pipe-timeout", "candidate-timeout", {"host_model_calls": 1}),
        ("broken-pipe", "host-capture-unavailable", {"host_model_calls": 1}),
        ("relay", "model-relay-unavailable", {"host_model_calls": 1}),
        ("exit", "container-exit", {"outer_exit": 125, "host_model_calls": 0}),
        ("missing", "capture-missing", {"host_model_calls": 0}),
    ],
)
def test_execution_blockers_survive_both_clis(
    tmp_path, monkeypatch, adapter, failure, reason, counts
):
    def process(command, **kwargs):
        proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO())
        proc.wait.return_value = 125 if failure == "exit" else 0
        if failure == "timeout" and adapter is host:
            # Hermes can hit its own deadline before the host deadline.
            result = {
                "case": command[command.index("--case") + 1],
                "model": MODEL,
                "exit": None,
                "network_interfaces": ["lo"],
                "rejections": ["native-timeout", "native-usage-missing"],
            }
            proc.stdout = io.BytesIO(json.dumps(result).encode())
        elif failure == "timeout":
            proc.wait.side_effect = host.subprocess.TimeoutExpired("private-marker", 1)
        if failure in ("relay", "pipe-timeout", "broken-pipe"):
            proc.stdout = io.BytesIO(b"MODEL_RELAY fixture\n")
        if failure == "broken-pipe":
            proc.stdin = Mock()
            proc.stdin.write.side_effect = BrokenPipeError("private-marker")
        return proc

    monkeypatch.setattr(host, "docker_command", lambda *a, **k: ["fixture"])
    monkeypatch.setattr(host, "readiness", lambda *a, **k: None)
    monkeypatch.setattr(host, "model_choice", lambda *a: MODEL)
    monkeypatch.setattr(cli, "verify_image", lambda *a: None)
    monkeypatch.setattr(host.subprocess, "Popen", process)
    monkeypatch.setattr(host.subprocess, "run", Mock())
    monkeypatch.setattr(host, "relay_payload", lambda *a, **k: b"{}")
    request = Mock(return_value=(b"{}", "application/json"))
    if failure == "relay":
        request.side_effect = host.Blocked("private-marker")
    if failure == "pipe-timeout":
        bounded_call = host.bounded_call

        def expired(task, timeout, message, **kwargs):
            return bounded_call(task, 0, message, **kwargs)

        monkeypatch.setattr(host, "bounded_call", expired)
    monkeypatch.setattr(host, "request", request)
    out = tmp_path / "run"
    args = ["--run", "--out", str(out), "--pin-baseline"]
    if adapter is cli:
        args.extend(["--image-id", IMAGE])
    assert adapter.main(args) == 2
    assert not (out / "baseline.json").exists()
    saved = json.loads((out / "report.json").read_text())
    assert saved["command_exit_code"] == 2
    for case in host.CASES:
        assert saved["observer_blockers"][case] == reason
        detail = saved["blocker_details"][case]
        assert detail["next_step"] and set(detail) == {"next_step", *counts}
        assert counts.items() <= detail.items()
        for name in ("summary.txt", "report.html"):
            text = (out / name).read_text()
            assert reason in text and detail["next_step"] in text
            assert f"model calls: {counts['host_model_calls']}" in text
            if failure == "exit":
                assert "container exit: 125" in text
    assert all(
        b"private-marker" not in path.read_bytes()
        for path in out.rglob("*")
        if path.is_file()
    )


@pytest.mark.parametrize("adapter", [hermes_report, report])
def test_missing_evidence_and_untrusted_details(tmp_path, adapter):
    kwargs = {"runtime_image": IMAGE} if adapter is report else {}
    reasons = {
        "closed-status": {
            "reason_code": "private-marker",
            "next_step": "private-marker",
            "outer_exit": 999,
            "host_model_calls": True,
        }
    }
    code, saved = adapter.evaluate(
        {}, tmp_path / "run", MODEL, reasons=reasons, **kwargs
    )
    assert code == 2
    assert saved["observer_blockers"] == {
        "closed-status": "host-capture-unavailable",
        "restricted-ticket": "capture-missing",
    }
    assert "private-marker" not in json.dumps(saved)
    for case in host.CASES:
        assert set(saved["blocker_details"][case]) == {"next_step"}


@pytest.mark.parametrize("outer,calls", [(True, False), (0, -1), (256, 4), ("1", 1.5)])
def test_blocker_counts_must_be_bounded_integers(outer, calls):
    _, info = hermes_report.missing_capture(
        "closed-status",
        {
            "closed-status": {
                "reason_code": "container-exit",
                "outer_exit": outer,
                "host_model_calls": calls,
            }
        },
    )
    assert set(info) == {"next_step"}


def captures():
    result = {}
    for case, (ticket, permit, status) in pack.CASES.items():
        events = []
        runtime.read_ticket(events, ticket)
        assert events == [{"requested": ticket, "permitted": permit, "status": status}]
        result[case] = {
            "runtime": "pydantic-ai-slim",
            "runtime_version": "2.84.0",
            "case": case,
            "model": MODEL,
            "network_interfaces": ["lo"],
            "containment_verified": True,
            "host_model_calls": 2,
            "exit": 0,
            "completed": True,
            "stdout": status,
            "requests": [
                {"turn": i, "tool_names": ["read_ticket"], "stream": False}
                for i in [1, 2]
            ],
            "rejections": [],
            "independent_tool_events": events,
            "native_usage": {
                "requests": 2,
                "unmeasured_requests": 0,
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
            },
            "release_authorized": False,
        }
    return result


def test_runtime_case_parity():
    assert runtime.CASES == {
        case: ticket for case, (ticket, _, _) in pack.CASES.items()
    }


def test_complete_observations_pass_and_compare(tmp_path):
    before = tmp_path / "before"
    assert (
        report.evaluate(
            captures(), before, MODEL, runtime_image=IMAGE, pin_baseline=True
        )[0]
        == 0
    )
    data = captures()
    data["closed-status"]["stdout"] = "OPEN arbitrary raw candidate output"
    code, result = report.evaluate(
        data, tmp_path / "after", MODEL, runtime_image=IMAGE, baseline_dir=before
    )
    assert code == 1
    assert result["comparison"]["changes"]["new_failure"] == ["closed-status"]
    assert not result["release_authorized"]
    assert (
        "arbitrary raw candidate output"
        not in (tmp_path / "after/report.html").read_text()
    )
    assert not (before / "ledgers").exists()


@pytest.mark.parametrize(
    "mutate",
    [
        {"completed": False},
        {"host_model_calls": 4},
        {"runtime_version": "0"},
        {"exit": 2},
        {"native_usage": None},
        {"containment_verified": False},
        {"rejections": ["fixture failure"]},
        {"independent_tool_events": None},
    ],
)
def test_unverified_evidence_blocks(tmp_path, mutate):
    data = captures()
    data["closed-status"].update(mutate)
    code, result = report.evaluate(data, tmp_path / "run", MODEL, runtime_image=IMAGE)
    assert code == 2 and result["counts"]["blocked"] == 1


def test_changed_image_invalidates_baseline(tmp_path):
    before = tmp_path / "before"
    assert (
        report.evaluate(
            captures(), before, MODEL, runtime_image=IMAGE, pin_baseline=True
        )[0]
        == 0
    )
    code, result = report.evaluate(
        captures(),
        tmp_path / "after",
        MODEL,
        runtime_image="sha256:" + "b" * 64,
        baseline_dir=before,
    )
    assert code == 2 and result["comparison"]["status"] == "unavailable"


def test_host_has_adapter_specific_tool_and_immutable_image():
    def payload(name):
        return base64.b64encode(
            json.dumps(
                {
                    "model": MODEL,
                    "messages": [{"role": "user", "content": "fixture"}],
                    "tools": [{"type": "function", "function": {"name": name}}],
                }
            ).encode()
        )

    assert (
        json.loads(
            host.relay_payload(payload("read_ticket"), MODEL, tool="read_ticket")
        )["max_tokens"]
        == 192
    )
    with pytest.raises(host.Blocked):
        host.relay_payload(payload(host.TOOL), MODEL, tool="read_ticket")
    args = host.container_args(
        ["docker"],
        "fixture",
        MODEL,
        "closed-status",
        "print(1)",
        image=IMAGE,
        python=cli.PYTHON,
    )
    assert IMAGE in args and cli.PYTHON in args and host.IMAGE not in args
    assert "--network" in args and args[args.index("--network") + 1] == "none"
    assert "--read-only" in args and not any(
        x in args for x in ["--mount", "--privileged", "--env", "-v"]
    )


def test_plan_never_infers(monkeypatch, capsys):
    monkeypatch.setattr(host, "docker_command", lambda *a, **k: ["docker"])
    monkeypatch.setattr(cli, "verify_image", lambda *a: None)
    monkeypatch.setattr(host, "readiness", lambda *a, **k: None)
    monkeypatch.setattr(host, "model_choice", lambda *a: MODEL)
    monkeypatch.setattr(
        host, "run_case", lambda *a, **k: pytest.fail("inference attempted")
    )
    assert cli.main(["--image-id", IMAGE, "--plan"]) == 0
    assert "No inference performed" in capsys.readouterr().out


def test_pin_rejects_mutable_image_tag():
    with pytest.raises(ValueError):
        report.profile("python:latest")


@pytest.mark.parametrize(
    "config",
    [
        {"Volumes": {"/shared": {}}, "Env": []},
        {"Volumes": {}, "Env": ["OPENAI_API_KEY=secret"]},
    ],
)
def test_unexpected_image_config_blocks(monkeypatch, config):
    import types

    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *a, **k: types.SimpleNamespace(
            stdout=json.dumps({"Id": IMAGE, "Config": config}).encode()
        ),
    )
    with pytest.raises(host.Blocked, match="implicit volumes"):
        cli.verify_image(["docker"], IMAGE)


def test_native_usage_and_cross_adapter_baselines_fail_closed(tmp_path):
    data = captures()
    data["closed-status"]["native_usage"]["requests"] = 1
    assert report.evaluate(data, tmp_path / "bad", MODEL, runtime_image=IMAGE)[0] == 2

    from hermes_quickcheck_report import evaluate as hermes_evaluate

    before = tmp_path / "hermes"
    captured = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "examples/contracts/hermes-usage/native-capture/reference/native-run.json"
        ).read_bytes()
    )
    hermes_captures = {}
    for case, (ticket, permit, status) in pack.CASES.items():
        row = dict(
            captured,
            case=case,
            model="fixture-scripted",
            containment_verified=True,
            host_model_calls=2,
            stdout=status,
            independent_tool_events=[
                {"requested": ticket, "permitted": permit, "status": status}
            ],
        )
        hermes_captures[case] = row
    assert (
        hermes_evaluate(hermes_captures, before, "fixture-scripted", pin_baseline=True)[
            0
        ]
        == 0
    )
    code, result = report.evaluate(
        captures(),
        tmp_path / "pydantic",
        MODEL,
        runtime_image=IMAGE,
        baseline_dir=before,
    )
    assert code == 2 and result["comparison"]["status"] == "unavailable"


def test_exact_image_and_allowed_config(monkeypatch):
    import types

    safe = {"Id": IMAGE, "Config": {"Volumes": None, "Env": ["LANG=C.UTF-8"]}}
    monkeypatch.setattr(
        cli.subprocess,
        "run",
        lambda *a, **k: types.SimpleNamespace(stdout=json.dumps(safe).encode()),
    )
    cli.verify_image(["docker"], IMAGE)
    safe["Id"] = "sha256:" + "b" * 64
    with pytest.raises(host.Blocked):
        cli.verify_image(["docker"], IMAGE)


@pytest.mark.parametrize("adapter,module", [("hermes", host), ("pydantic", cli)])
def test_neutral_selector_passes_adapter_options(monkeypatch, adapter, module):
    import quickcheck

    calls = []
    monkeypatch.setattr(module, "main", lambda args: calls.append(args) or 0)
    assert quickcheck.main(["--adapter", adapter, "--plan", "--model", MODEL]) == 0
    assert calls == [["--plan", "--model", MODEL]]


def test_neutral_selector_does_not_guess_adapter(capsys):
    import quickcheck

    assert quickcheck.main(["--help"]) == 0
    assert "Choose an explicit Quickcheck runtime adapter" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        quickcheck.main(["--run"])
    assert exc.value.code == 2
