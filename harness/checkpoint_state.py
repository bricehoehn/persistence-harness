"""Offline checks for an optional stopped-run cache. Runtime identity is checked on load."""

import hashlib
import json
import re
import shutil
from pathlib import Path

from . import model_state

DIRECTORY = f"data/{model_state.STATE_DIR}"
RECORD = f"{DIRECTORY}/{model_state.RECORD_FILE}"
SLOT = f"{DIRECTORY}/{model_state.SLOT_FILE}"
MAX_RECORD = 1024 * 1024


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def request_hint(s, tools: list) -> str | None:
    """Require the entire current request prefix and archive tip on the private copy."""
    if not s.save_model_state or not s.model_state_reload or s.external_inference:
        return None
    prefix = model_state.request_prefix(s, tools)
    item = model_state.last_item(s.db_path)
    if not item or not prefix:
        return None
    names = [p.name if p else None for p in (s.model_file, s.vision_file, s.lora_file)]
    return _digest([prefix, item, names])


def _eligible(record: dict, hint: str) -> bool:
    if not isinstance(record, dict) or type(record.get("version")) is not int:
        return False
    identity = record.get("identity")
    if not _has_identity(identity):
        return False
    names = [identity.get(key) for key in ("model_file", "vision_file", "lora_file")]
    return (
        record["version"] == model_state.RECORD_VERSION
        and record.get("file") == model_state.SLOT_FILE
        and not {"loading_since", "asked_at"} & record.keys()
        and type(record.get("tokens")) is int
        and record["tokens"] > 0
        and type(record.get("bytes")) is int
        and record["bytes"] > 0
        and _digest([record.get("prefix"), record.get("item"), names]) == hint
    )


def _has_identity(identity) -> bool:
    if not isinstance(identity, dict):
        return False
    required = {key for key in model_state.IDENTITY if not key.startswith("lora_")}
    if identity.get("lora_file"):
        required = set(model_state.IDENTITY)
    return (
        required <= identity.keys()
        and isinstance(identity["build"], str)
        and bool(identity["build"])
        and isinstance(identity["args"], list)
        and bool(identity["args"])
        and all(isinstance(arg, str) for arg in identity["args"])
        and bool(re.fullmatch("[0-9a-f]{64}", str(identity["model_sample_sha256"])))
    )


def _binding(made: dict) -> str:

    hashes = {entry["path"].casefold(): entry["sha256"] for entry in made["files"]}
    if hashes["life.toml"] != made["life_toml_sha256"]:
        raise ValueError("Settings changed")
    return _digest(
        [
            made["life_folder"],
            hashes["data/life.db"],
            hashes["life.toml"],
            made["first_request"],
        ]
    )


def candidate(record_path: Path, slot: Path, made: dict, destination: Path | None) -> dict:
    """Verify fixed, path-checked inputs. Publish the pair together inside private staging."""
    request = made["first_request"]
    if (
        not isinstance(request, dict)
        or not request.get("state_hint")
        or request.get("rendered") is not True
        or request.get("picture_faults")
    ):
        raise ValueError("No eligible request")
    with record_path.open("rb") as source:
        raw = source.read(MAX_RECORD + 1)
    if len(raw) > MAX_RECORD:
        raise ValueError("Oversized state record")
    record = json.loads(raw.decode("utf-8"))
    if not _eligible(record, request["state_hint"]) or slot.stat().st_size != record["bytes"]:
        raise ValueError("Incompatible state")
    summary = {
        "status": "candidate",
        "checkpoint_sha256": _binding(made),
        "record_sha256": hashlib.sha256(raw).hexdigest(),
        "slot_sha256": record["sha256"],
        "bytes": record["bytes"],
        "tokens": record["tokens"],
    }
    if "inference_state" in made and made["inference_state"] != summary:
        raise ValueError("State does not match this checkpoint")
    if destination is None:
        _verify(slot, summary)
    else:
        if (
            shutil.disk_usage(destination.parent).free
            < model_state.MIN_FREE_BYTES + record["bytes"]
        ):
            raise ValueError("Insufficient free space")

        destination.mkdir()
        saved = destination / model_state.SLOT_FILE
        shutil.copyfile(slot, saved)
        _verify(saved, summary)
        (destination / model_state.RECORD_FILE).write_bytes(raw)
    return summary


def _verify(slot: Path, summary: dict) -> None:
    if (
        slot.stat().st_size != summary["bytes"]
        or model_state.checksum(slot) != summary["slot_sha256"]
    ):
        raise ValueError("Incomplete state")
