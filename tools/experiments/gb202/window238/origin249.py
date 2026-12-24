# SPDX-License-Identifier: MIT
"""Build a pair's offline configuration from authenticated G03 observations.

The caller verifies the private manifest, control, spent record and current
ledger. This snapshot supplies a lower bound only. A new operation still
needs fresh observations, its own identity, hardware bindings and recovery.
"""
from copy import deepcopy
import re

from tools.experiments.gb202.window238 import gateway


_STAGE = {"APPGEN", "PROXY", "app_hash", "boot", "file", "group_end",
          "instance", "profile", "services"}
_COUNTS = ("admitted", "completed", "refused")
_FINAL = {"pid", "generation", "revision", "at", "interval", "open",
          "active", "pending", "unknown", *_COUNTS}


def _require(ok):
    if not ok:
        raise ValueError("inconsistent G03 pair origin")


def _positive(value):
    return type(value) is int and value > 0


def _wire(spec):
    _require(type(spec) is list and len(spec) == 2 and _positive(spec[0])
             and spec[0] <= 65536 and re.fullmatch("[0-9a-f]{64}", spec[1]))


def _floor(cfg, committed, returned, bound, final):
    # All observations are from the new generation, on the same guest clock.
    _require(committed["started"] is True and committed["unknown"] == 0)
    _require(_positive(committed["revision"]) and _positive(committed["at"]))
    previous = committed
    for index, row in enumerate((committed, returned, bound, final)):
        _require(type(row["pid"]) is int and row["pid"] == cfg["PROXY"]
                 and row["generation"] == cfg["APPGEN"])
        _require(all(type(row[k]) is int and row[k] >= 0
                     for k in ("at", "revision", "unknown", "admitted", "refused")))
        if index == 0:
            continue
        _require(row["interval"] is None and row["revision"] == committed["revision"] + 1
                 and row["at"] > previous["at"] and row["admitted"] == row["completed"])
        _require(all(type(row[k]) is int and row[k] == 0 for k in ("active", "pending", "unknown")))
        _require(type(row["completed"]) is int)
        _require(all(row[k] >= previous[k] for k in _COUNTS if k in previous))
        previous = row
    _require(bound["open"] is True and final["open"] is True and final.keys() == _FINAL)
    return dict(final)


def build(state, bindings, closed, clean, previous, *, wire, template):
    """Accept four decoded archive documents and the verified B48 expected dict.

    Supply fresh [length, digest] lists for the continuous SSE body and its
    zero-ID template. Add physical_uuids and any B-specific fields separately.
    Never pass the result back through a serializer for the old request.
    """
    try:
        site, audit = bindings["data"], clean["data"]
        _require(closed["leg"] == "G" and closed["operation"] == state["operation"])
        _require(closed["grant"] is state["grant"] is False and closed["spent"] is state["spent"] is True)
        _require(closed["committed"] is closed["service_verified"] is closed["slot_released"] is True)
        _require(audit["clean"] is audit["committed"] is audit["protection"] is True
                 and audit["health"] == site["C"]["health"] == [200, 200, 401]
                 and site["C"]["verified"] is site["stable"] is True)
        cfg = state["cfg"]
        _require(cfg.keys() == _STAGE and cfg == site["cfg"])
        _require(previous["app_hash"] == gateway.BASE_SHA256
                 and cfg["app_hash"] == closed["installed"] == audit["returned"]["digest"]
                 == gateway.RESULT_SHA256)
        _require(cfg["boot"] == audit["boot"])
        _require(all(cfg[k] == previous[k] for k in ("boot", "instance", "profile")))
        _require(re.fullmatch("[0-9a-f]{64}", previous["listener"]))
        _require(type(previous["nft_version"]) is str and previous["nft_version"])
        _require(_positive(cfg["PROXY"]) and cfg["PROXY"] > 1 and cfg["PROXY"] != previous["PROXY"]
                 and re.fullmatch("[0-9a-f]{32}", cfg["APPGEN"]) and cfg["APPGEN"] != previous["APPGEN"])
        services = cfg["services"]
        _require(services.keys() == previous["services"].keys()
                 and services["inference-auth-proxy"]["MainPID"] == str(cfg["PROXY"]))
        for name, service in services.items():
            _require(service["ActiveState"] == "active" and service["SubState"] == "running")
            if name not in ("inference-auth-proxy", "srbminer-workload"):
                _require(service == previous["services"][name])

        # The actual stock process can be a child of the service's MainPID.
        resources = audit["resources"]
        for key in ("stock", "birth", "miner", "runtime", "gateway_birth"):
            _require(_positive(state[key]) and state[key] == site[key])
            if key != "gateway_birth":
                _require(resources[key] == state[key])
        _require(state["status"] == site["status"] == [state["runtime"], state["miner"], False, 0, 0])
        _require(state["stock"] > 1 and state["stock"] != cfg["PROXY"])
        _require(state["runtime"] == previous["runtime"] and state["miner"] >= previous["miner"])
        _require(state["protection"] == site["guard"] == previous["protection"]
                 and state["protection"]["safe"] is True)
        watch = state["watch"]
        _require(watch["identity"] == cfg["group_end"] and watch["populated"] == 1
                 and watch["freeze"] == watch["final"] == resources["frozen"] == 0)
        floor = _floor(cfg, audit["rows"]["committed"], resources, site["floor"], state["floor"])

        _wire(wire)
        _wire(template)
        _require(template[0] == wire[0] + len(b',"request_id":"' + b"0" * 32 + b'"')
                 and wire[1] != template[1] and wire[1] != previous["wire"][1]
                 and template[1] != previous["template"][1])
        # state.last_seen is the snapshot's wall time. Both guest observations
        # start at the last open floor and are independent mutable copies.
        return deepcopy(dict(cfg, listener=previous["listener"], nft_version=previous["nft_version"],
                             wire=wire, template=template, stock=state["stock"], birth=state["birth"],
                             gateway_birth=state["gateway_birth"], miner=state["miner"],
                             runtime=state["runtime"], protection=state["protection"],
                             floor=floor, last_seen=floor.copy(),
                             reconciled=(cfg["PROXY"], cfg["APPGEN"], floor["at"], floor["unknown"])))
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise ValueError("malformed G03 pair origin") from exc
