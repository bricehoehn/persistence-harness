"""Dedicated local Strata server for a single harness. Run with the profile's Python.

The engine, renderer and tokenizer are Strata's. Supply the small extra operations
the harness needs over the authenticated connection, without a second model.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys


def complete_call(body, tools, frontend):
    """Require a declared function and complete, unambiguous parameter tags."""
    start = re.match(r"<function=([^<>\s]+)>", body.strip())
    if not start or start[1] not in tools:
        return False
    rest = body.strip()[start.end():].lstrip()
    names = set()
    while rest != "</function>":
        param = re.match(r"<parameter=([^<>\s]+)>", rest)
        if not param or param[1] in names:
            return False
        names.add(param[1])
        value = rest[param.end():]
        end = frontend.param_end(value, final=True, name=param[1], allow_reopen=False)
        if end < 0 or not value.startswith("</parameter>", end):
            return False
        rest = value[end + len("</parameter>"):].lstrip()
    return True


def handler_for(server, frontend, factory):
    def make_handler(service):
        if not service.api_key:
            raise ValueError("A private server key is required")

        class AnswerCallsOnly(service.parser_cls):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.stream_tools = self.recover = False
                self.aliases.clear()

            def _prefixed(self, fresh):
                return ""

            def _loose_open(self, after):
                return None

            def _function_end(self):
                return -1

            def _finish_call(self, body):
                if not self.bare and complete_call(body, self.schemas, frontend):
                    return super()._finish_call(body)
                self._reset_scan()
                self.state, self.lead, self.bare = "content", False, False
                raw = frontend.CALL_START + body + frontend.CALL_END
                return [frontend.Event("content", self._track(raw))]

            def _release(self, deliver):

                return super()._release(False)

        service.parser_cls = AnswerCallsOnly

        class HarnessHandler(factory(service)):
            def do_GET(self):
                if self.path not in ("/health", "/props", "/v1/models"):
                    return self.send_error(404)
                if self.path == "/health" or self._authorized():
                    return super().do_GET()

            def _post(self):
                if not self._authorized() or not self._own_page("local inference"):
                    return
                if self.path in ("/v1/chat/completions", "/slots/0?action=save",
                                 "/slots/0?action=restore"):
                    return super()._post()
                if self.path not in ("/tokenize", "/apply-template", "/specials"):
                    return self._json(404, {"error": "unsupported operation"})
                try:
                    body = json.loads(self._body())
                    tok = service.tok
                    if self.path == "/specials":
                        result = {"tokens": sorted(tok.special_tokens)}
                    elif self.path == "/tokenize":
                        ids = tok.encode(body["content"], parse_special=body["parse_special"])
                        result = {"tokens": ([{"id": i, "piece": list(tok.token_bytes(i))}
                                              for i in ids] if body.get("with_pieces") else ids)}
                    else:
                        messages, tools, kw = server.openai_to_messages(
                            service.with_shared(body, "openai"))
                        self._no_local_images(messages)
                        if body.get("count_only"):
                            result = {"count": len(service.encode_prompt(
                                messages, tools, kw, store=False))}
                        else:
                            result = {"prompt": service.render_prompt(messages, tools, kw)}
                except (TypeError, KeyError, ValueError) as exc:
                    return self._json(400, {"error": str(exc)})
                return self._json(200, result)

        return HarnessHandler
    return make_handler


def _release_once(proc):
    """Ask Windows to reclaim unused pages of this exact child, never a PID lookup."""
    import ctypes
    from ctypes import wintypes

    trim = ctypes.WinDLL("psapi", use_last_error=True).EmptyWorkingSet
    trim.argtypes = [wintypes.HANDLE]
    trim.restype = wintypes.BOOL

    if not trim(int(proc._handle)):
        raise ctypes.WinError(ctypes.get_last_error())


def _release_after_load(engine_type):
    class HarnessEngine(engine_type):
        _trimmed_child = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)


            child = self.proc
            if child is None or self.ended or child is self._trimmed_child:
                return
            self._trimmed_child = child
            try:
                _release_once(child)
            except (AttributeError, OSError, TypeError, ValueError) as exc:
                print(f"[harness] Post-load RAM release skipped: {exc}", file=sys.stderr)
            else:
                print("[harness] Post-load RAM release completed.", file=sys.stderr)

    return HarnessEngine


def main():
    profile, template, model, vision, name, context, image_budget, stop_line = sys.argv[1:9]
    raw = Path(profile).read_bytes()
    if hashlib.sha256(raw).hexdigest() != os.environ.pop("HARNESS_STRATA_DIGEST"):
        raise ValueError("Strata profile changed during startup")
    cfg = json.loads(raw)
    runtime = Path(cfg["cwd"])
    if not runtime.is_absolute() or not os.environ.get("STRATA_API_KEY"):
        raise ValueError("Strata requires a local runtime directory and private key")
    args = cfg["args"]



    for path, facts in cfg.get("harness_artifacts", {}).items():
        stat = Path(path).stat()
        if [stat.st_size, stat.st_mtime_ns] != facts:
            raise ValueError(f"Strata component changed: {path}")

    def option(flag):
        if args.count(flag) != 1:
            raise ValueError(f"Expected one {flag}")
        return args[args.index(flag) + 1]

    if (cfg["model_name"] != name or option("--max-context") != context
            or not Path(option("--native")).samefile(model)
            or not Path(cfg["vision"]["mmproj"]).samefile(vision)
            or cfg["vision"]["max_tokens"] != int(image_budget)):
        raise ValueError("Strata profile disagrees with the harness settings")
    if any(cfg.get(k) for k in ("reasoning_loop_recovery", "reasoning_close_retry",
                                "tool_call_recovery", "tool_markup_retry", "repeat_stop_tokens")):
        raise ValueError("Automatic response rewrites must be disabled for this profile")
    packages = runtime / "venv/Lib/site-packages"
    if not packages.is_dir():
        packages = Path(sys.executable).parent / "Lib/site-packages"
    sys.path[:0] = [str(runtime / "terminal"), str(packages)]
    from serve import frontend, server
    if sys.platform == "win32" and cfg.get("arch") == "qwen4exp" and name == "qwen4-unbound-strata":
        server.StrataEngine = _release_after_load(server.StrataEngine)

    frontend._late_system_to_user = lambda messages: messages
    frontend._env_to_user = lambda messages: messages

    chat = server.ChatTemplate(template)
    server.ChatTemplate = lambda path: chat
    server.REASONING_WRAP_UP = "\n" + stop_line + "\n</think>\n\n"
    server.make_handler = handler_for(server, frontend, server.make_handler)
    return server.main(["--engine", "strata", "--config", profile, "--offline",
                        "--host", "127.0.0.1", "--owner-fd", "0", *sys.argv[9:]])


if __name__ == "__main__":
    raise SystemExit(main())
