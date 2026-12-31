"""Offline tests of server sizing. No real server, service restart or run."""

import plistlib
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext
from unittest.mock import patch

import httpx

from harness import (
    context_limits,
    context_resize,
    context_size,
    endpoint,
    model_inspection,
    run_prepare,
)
from harness.config import Settings
from harness.gguf import Head
from harness.model_choices import ModelChoices
from harness.run_options import RunOptions
from macos import context_service as service, setup_local
from ui.runs import Runs, Refused

URL = "http://127.0.0.1:8329/v1"
ROW = {"id": "demo", "meta": {"n_ctx_train": 1048576}}
VALUES = {"url": URL, "model": "demo", "context": 32768}
PROPS = {"default_generation_settings": {"n_ctx": 32768}, "total_slots": 2}


def profile():
    return endpoint.profile(URL, "demo", 32768, False)


def settings():
    return Settings(Path("data"), Path("world"), **profile())


class Sizes(unittest.TestCase):
    def test_catalog(self):
        model = ModelChoices(setup_local.model(VALUES))
        (one,) = model.choices()
        raw = model.resolve(one["id"], one["revision"])
        for n in (32768, 65536, 131072, 80321):
            schema, preview, text = run_prepare._project(
                raw, RunOptions(context_tokens=n), catalog=True
            )
            self.assertEqual(schema["context_tokens"]["default"], 32768)
            self.assertEqual(preview["context_tokens"], n)
            data = tomllib.loads(text)
            self.assertEqual(data["server_url"], URL)
            self.assertNotIn("context_tokens", data)
            self.assertEqual(
                data["notes_max_tokens"],
                context_limits.limits(n, external=True)["notes_max_tokens"],
            )

    def test_invalid(self):
        for n in (32767, True, 1.5, 2147483648):
            with self.assertRaises(ValueError):
                setup_local.model(dict(VALUES, context=n))
        with self.assertRaises(ValueError):
            setup_local.model(dict(VALUES, url="http://example.com:8080/v1"))

    def test_existing(self):
        s = settings()
        self.assertGreaterEqual(context_resize.largest(s), 131072)
        raw = setup_local.model(VALUES)
        choices = ModelChoices(raw)
        (choice,) = choices.choices()
        text = choices.resolve(choice["id"], choice["revision"]) + "temperature = 0.67\n"
        with (
            patch.object(context_resize, "target_settings", return_value=s),
            patch.object(context_resize, "_load_opening", return_value=None),
        ):
            change = context_resize.prepared(Path("unused"), text.encode(), 65536)
        self.assertEqual(s.context_tokens, 32768)
        after = tomllib.loads(change.raw.decode())
        self.assertEqual(after["context_tokens"], 65536)
        self.assertEqual(after["temperature"], 0.67)
        self.assertEqual(after["server_url"], URL)
        self.assertEqual(after["line_role"], "events")
        self.assertNotIn("engine_file", after)

    def test_other_engines(self):
        for change in (
            {"inference": "cloud"},
            {"inference": "managed"},
            {"engine_file": "mine"},
            {"strata_config": "own"},
            {"cloud_connection": "vendor"},
        ):
            self.assertFalse(context_size.external(profile() | change))

    def probe(self, records, props=PROPS):
        seen = []

        def get(req):
            seen.append(req.url.path)
            self.assertEqual(req.method, "GET")
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data": records})
            self.assertEqual(req.url.path, "/props")
            return httpx.Response(200, json=props)

        with patch.object(
            endpoint.EndpointModel,
            "_client",
            return_value=httpx.Client(transport=httpx.MockTransport(get)),
        ):
            return model_inspection.context(profile()), seen

    def test_discovery(self):
        data, paths = self.probe([ROW])
        self.assertEqual(data, {"loaded": 32768, "trained": 1048576})
        self.assertEqual(paths, ["/v1/models", "/props"])
        self.assertIsNone(self.probe([ROW], {})[0]["loaded"])
        self.assertEqual(self.probe([dict(ROW, loaded_context_length=49000)])[0]["loaded"], 32768)

    def test_ambiguous(self):
        for rows in ([], [ROW, ROW], [{"id": "other"}]):
            data, paths = self.probe(rows)
            self.assertTrue(data["unconfirmed"])
            self.assertEqual(paths, ["/v1/models"])
        self.assertIsNone(self.probe([ROW, {"id": "other"}])[0]["loaded"])

    def test_catalog_probe_cannot_choose_a_url(self):
        catalog = ModelChoices(setup_local.model(VALUES))
        runs = object.__new__(Runs)
        runs._catalog = SimpleNamespace(current=lambda: catalog)
        (row,) = catalog.choices()
        query = dict(model=row["id"], revision=row["revision"])
        self.assertEqual(runs.context_profile(query)["server_url"], URL)
        for bad in (dict(query, url=URL), dict(query, revision="stale")):
            with self.assertRaises(Refused):
                runs.context_profile(bad)

    def test_unsupported_props_and_unusable_sizes(self):
        data, _ = self.probe([dict(ROW, loaded_context_length=65536)], ["unexpected"])
        self.assertEqual(data["loaded"], 65536)
        for invalid in ("32768", -1, False, 0, 1.5):
            self.assertIsNone(
                endpoint.context_report(ROW, {"default_generation_settings": {"n_ctx": invalid}})[
                    "loaded"
                ]
            )

    def test_busy_and_remote_requests_cannot_restart(self):
        begin = SimpleNamespace(still=nullcontext, working=True)
        runs = SimpleNamespace(_turn=nullcontext(), starting=begin)
        host = SimpleNamespace(page=lambda: SimpleNamespace(runs=runs))
        body = {"id": "demo", "revision": "rev", "size": 65536}
        with patch.object(service, "restart") as restart:
            self.assertEqual(service.request(host, "POST", body, None)[0], 409)
            self.assertEqual(service.request(host, "POST", body, "remote")[0], 403)
            self.assertEqual(service.request(host, "GET", body, None)[0], 403)
            restart.assert_not_called()

    def test_restart_requires_all_runs_idle(self):
        begin = SimpleNamespace(still=nullcontext, working=False)
        runs = SimpleNamespace(
            _turn=nullcontext(), starting=begin, context_profile=lambda ref: profile()
        )
        host = SimpleNamespace(
            page=lambda: SimpleNamespace(runs=runs), _run_with_card=lambda: "", data=Path(".")
        )
        body = {"id": "x", "revision": "r", "size": 65536}
        with (
            patch.object(service, "restart") as restart,
            patch.object(
                service.model_inspection, "context", return_value=dict(loaded=32768, trained=131072)
            ),
            patch.object(service.power, "running_lives", side_effect=[None, [Path("other")], []]),
        ):
            for _ in range(2):
                self.assertEqual(service.request(host, "POST", body, None)[0], 409)
            restart.assert_not_called()
            self.assertEqual(service.request(host, "POST", body, None)[0], 200)
            restart.assert_called_once_with(host.data, profile(), 65536)

    def test_service_identity(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(service.os, "getuid", return_value=0, create=True),
        ):
            path = Path(tmp) / "engine.plist"
            argv = [str(Path(tmp) / "llama-server"), "--ctx-size=32768", "-np", "1"]
            job = dict(Label=service.LABEL, ProgramArguments=argv, RunAtLoad=True)
            path.write_bytes(plistlib.dumps(job))
            snap = SimpleNamespace(st_uid=0, st_mode=0o100600, st_size=path.stat().st_size)
            fields = f"pid = 42\npath = {path}\nprogram = {argv[0]}".encode()
            with (
                patch.object(Path, "lstat", return_value=snap),
                patch.object(service, "launch", return_value=fields),
            ):
                self.assertEqual(service.managed(path.parent, (42, 12, argv))[0], path)
                with self.assertRaises(ValueError):
                    service.managed(path.parent, (43, 12, argv))
                with self.assertRaises(ValueError):
                    service.managed(path.parent, (42, 12, argv + ["-c", "40000"]))

    def test_runtime(self):
        s = settings()
        s.context_tokens = 65536
        client = endpoint.EndpointModel(
            s,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200, json=PROPS if r.url.path == "/props" else {"data": [ROW]}
                )
            ),
        )
        with client.http, self.assertRaisesRegex(endpoint.ModelFatal, "32768"):
            client.check()

    def test_estimate(self):
        head = Head(
            {
                "general.architecture": "x",
                "x.block_count": 32,
                "x.full_attention_interval": 4,
                "x.attention.head_count": 16,
                "x.attention.head_count_kv": 2,
                "x.embedding_length": 2048,
            },
            {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "fake.gguf"
            file.touch()
            with patch.object(service.gguf, "head", return_value=head):
                got = service.estimate(["-m", str(file), "-ctk", "q8_0", "--cache-type-v=q8_0"])
                self.assertEqual(got["each"], 4352)
        self.assertEqual(service.estimate(["--port", "8329"]), {})

    def test_external_not_restarted(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(service, "listener", return_value=(2, 1, [])),
            patch.object(service, "launch") as launch,
        ):
            self.assertFalse(service.inspect(Path(tmp), profile()).get("managed"))
            with self.assertRaises(OSError):
                service.restart(Path(tmp), profile(), 65536)
            launch.assert_not_called()

    def test_training_length_is_advisory(self):
        s = settings()
        s.context_tokens = 65536
        row = {"id": "demo", "meta": {"n_ctx_train": 32768}, "loaded_context_length": 65536}
        model = endpoint.EndpointModel(
            s,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, json={"data": [row]} if req.url.path == "/v1/models" else {}
                )
            ),
        )
        with model.http:
            model.check()

    def test_timeout_does_not_relaunch(self):
        with (
            patch.object(service, "launch") as launch,
            patch.object(service.time, "monotonic", side_effect=[0, 6]),
        ):
            with self.assertRaises(TimeoutError):
                service._bootstrap(Path("test"), "gui/42/demo")
            launch.assert_called_once_with("print", "gui/42/demo")

    def test_managed_restart_and_rollback(self):
        for fail in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                path = home / "engine.plist"
                job = dict(
                    ProgramArguments=["llama-server", "-np", "1", "-c", "32768"],
                    Label=service.LABEL,
                )
                old = plistlib.dumps(job)
                path.write_bytes(old)

                calls = []

                def launch(*args):
                    calls.append(args[0])
                    if args[0] == "print" and calls[-2:] == ["print", "print"]:
                        raise subprocess.CalledProcessError(113, args)
                    if args[0] == "bootstrap" and fail and path.read_bytes() != old:
                        raise subprocess.CalledProcessError(1, args)

                with (
                    patch.object(service, "listener", return_value=(9, 10, [])),
                    patch.object(service, "managed", return_value=(path, old, job, "gui/42/demo")),
                    patch.object(service, "launch", side_effect=launch),
                    patch.object(service.time, "sleep"),
                ):
                    if fail:
                        with self.assertRaises(subprocess.CalledProcessError):
                            service.restart(home, profile(), 65536)
                        self.assertEqual(path.read_bytes(), old)
                        self.assertEqual(calls, ["bootout"] + ["print", "print", "bootstrap"] * 2)
                    else:
                        service.restart(home, profile(), 65536)
                        self.assertEqual(
                            plistlib.loads(path.read_bytes())["ProgramArguments"][-1], "65536"
                        )


if __name__ == "__main__":
    unittest.main()
