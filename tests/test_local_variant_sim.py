#!/usr/bin/env python3
"""Unit tests for geneforgelang.plugins.variant_sim.

The tests exercise the real plugin code: dynamic engine loading, parameter
validation and the HTTP/JSON annotation layer.  The sequence engine is a
deterministic on-disk stand-in and the REST engines are served by a local
stub HTTP server, so no network access is required.
"""

import http.server
import json
import os
import socket
import sys
import threading
import urllib.parse

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _candidate in (
    os.path.join(_HERE, "src"),
    os.path.join(_ROOT, "src"),
    _ROOT,
):
    _candidate = os.path.normpath(_candidate)
    if os.path.isdir(os.path.join(_candidate, "geneforgelang")) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from geneforgelang.plugins import variant_sim as variant_sim_module  # noqa: E402
from geneforgelang.plugins.variant_sim import VariantSimulationPlugin  # noqa: E402


# ---------------------------------------------------------------------------
# Deterministic stand-in for the dynamically loaded sequence engine
# ---------------------------------------------------------------------------
_STUB_SOURCE = '''
"""Deterministic stand-in for the repository simulate_variant_effect engine."""

_BASES = "TCAG"
_AAS = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"

GENETIC_CODE = {}
_i = 0
for _b1 in _BASES:
    for _b2 in _BASES:
        for _b3 in _BASES:
            GENETIC_CODE[_b1 + _b2 + _b3] = _AAS[_i]
            _i += 1

CODON_TABLE = dict(GENETIC_CODE)
GENETIC_CODE_TABLE = dict(GENETIC_CODE)
STANDARD_GENETIC_CODE = dict(GENETIC_CODE)
CODONS = dict(GENETIC_CODE)


def translate_dna(sequence, genetic_code=None):
    code = genetic_code or GENETIC_CODE
    seq = str(sequence).upper().replace("U", "T")
    return "".join(
        code.get(seq[i:i + 3], "X")
        for i in range(0, len(seq) - len(seq) % 3, 3)
    )


def translate(sequence, genetic_code=None):
    return translate_dna(sequence, genetic_code)


def introduce_point_mutation(sequence, position, new_base):
    seq = list(str(sequence).upper())
    index = int(position)
    if index < 0:
        index += len(seq)
    if not 0 <= index < len(seq):
        raise IndexError("position out of range")
    seq[index] = str(new_base).upper()
    return "".join(seq)


def simulate_variant_effect(sequence, position, new_base):
    return {"mutated_sequence": introduce_point_mutation(sequence, position, new_base)}
'''


# ---------------------------------------------------------------------------
# Fixtures: plugin with a deterministic sequence engine
# ---------------------------------------------------------------------------
@pytest.fixture
def plugin(tmp_path, monkeypatch):
    """Instantiate the plugin against a deterministic on-disk engine."""
    fake_root = tmp_path / "repo"
    package_dir = fake_root / "src" / "geneforgelang" / "plugins"
    package_dir.mkdir(parents=True)
    (fake_root / "src" / "simulate_variant_effect.py").write_text(
        _STUB_SOURCE, encoding="utf-8"
    )
    fake_module_file = package_dir / "variant_sim.py"
    fake_module_file.write_text("", encoding="utf-8")

    monkeypatch.setattr(variant_sim_module, "__file__", str(fake_module_file))
    return VariantSimulationPlugin()


# ---------------------------------------------------------------------------
# Local stub HTTP server used as a stand-in for the REST annotation engines
# ---------------------------------------------------------------------------
class _StubRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # pragma: no cover - silence server logs
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b""
        record = {
            "method": self.command,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": raw_body.decode("utf-8", "replace"),
        }
        self.server.requests.append(record)

        status, body = self.server.responder(record)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    do_GET = _handle
    do_POST = _handle


class _StubHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture
def stub_server():
    server = _StubHTTPServer(("127.0.0.1", 0), _StubRequestHandler)
    server.requests = []
    server.responder = lambda record: (200, "{}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _base_url(server):
    return "http://127.0.0.1:{0}".format(server.server_address[1])


def _point_plugin_at_stub(plugin, server):
    base = _base_url(server)
    plugin.ENSEMBL_VEP_URL = base + "/vep"
    plugin.NCBI_ESEARCH_URL = base + "/esearch"
    plugin.NCBI_ESUMMARY_URL = base + "/esummary"
    plugin.GNOMAD_GRAPHQL_URL = base + "/gnomad"
    return base


def _routing_responder(routes, default=(200, "{}")):
    def responder(record):
        for suffix, response in routes:
            if record["path"].endswith(suffix):
                return response
        return default

    return responder


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---------------------------------------------------------------------------
# Sequence engine loading / delegation
# ---------------------------------------------------------------------------
def test_plugin_loads_sequence_engine_and_translates(plugin):
    assert plugin.simulate_variant_effect_module is not None
    assert hasattr(plugin.simulate_variant_effect_module, "translate_dna")

    result = plugin.execute("translate_dna", {"dna_sequence": "ATG"}, {})
    assert result == "M"

    longer = plugin.execute("translate_dna", {"dna_sequence": "ATGTTT"}, {})
    assert longer == "MF"


def test_translate_dna_requires_sequence(plugin):
    with pytest.raises(ValueError):
        plugin.execute("translate_dna", {}, {})


def test_introduce_point_mutation_uses_engine(plugin):
    mutated = plugin.execute(
        "introduce_point_mutation",
        {"dna_sequence": "ATG", "position": 0, "new_base": "C"},
        {},
    )
    assert mutated == "CTG"


def test_introduce_point_mutation_requires_all_parameters(plugin):
    with pytest.raises(ValueError):
        plugin.execute("introduce_point_mutation", {"dna_sequence": "ATG"}, {})
    with pytest.raises(ValueError):
        plugin.execute(
            "introduce_point_mutation",
            {"dna_sequence": "ATG", "position": 0},
            {},
        )


def test_simulate_variant_effect_returns_mutated_sequence(plugin):
    result = plugin.execute(
        "simulate_variant_effect",
        {
            "dna_sequence": "ATG",
            "sequence": "ATG",
            "position": 0,
            "new_base": "C",
        },
        {},
    )
    assert "CTG" in json.dumps(result)


def test_missing_sequence_engine_fails_closed(tmp_path, monkeypatch):
    fake_module_file = tmp_path / "empty" / "geneforgelang" / "plugins" / "variant_sim.py"
    monkeypatch.setattr(variant_sim_module, "__file__", str(fake_module_file))
    with pytest.raises(FileNotFoundError):
        VariantSimulationPlugin()


# ---------------------------------------------------------------------------
# HTTP / JSON transport layer
# ---------------------------------------------------------------------------
def test_http_json_parses_response(plugin, stub_server):
    stub_server.responder = lambda record: (200, json.dumps({"ok": True, "n": 3}))
    base = _point_plugin_at_stub(plugin, stub_server)

    payload = plugin._http_json(base + "/vep")

    assert payload == {"ok": True, "n": 3}
    assert len(stub_server.requests) == 1


def test_http_json_form_encodes_body(plugin, stub_server):
    stub_server.responder = lambda record: (200, json.dumps({"esearchresult": {}}))
    base = _point_plugin_at_stub(plugin, stub_server)

    plugin._http_json(base + "/esearch", form={"db": "clinvar", "term": "BRCA1"})

    request = stub_server.requests[0]
    assert request["method"] == "POST"
    assert urllib.parse.parse_qs(request["body"]) == {
        "db": ["clinvar"],
        "term": ["BRCA1"],
    }
    assert request["headers"]["content-type"] == "application/x-www-form-urlencoded"


def test_http_json_sends_json_payload(plugin, stub_server):
    stub_server.responder = lambda record: (200, json.dumps({"data": {}}))
    base = _point_plugin_at_stub(plugin, stub_server)

    plugin._http_json(base + "/gnomad", json_payload={"query": "q", "variables": {"a": 1}})

    request = stub_server.requests[0]
    assert json.loads(request["body"]) == {"query": "q", "variables": {"a": 1}}
    assert request["headers"]["content-type"] == "application/json"


def test_http_json_rejects_empty_body(plugin, stub_server):
    stub_server.responder = lambda record: (200, "   ")
    base = _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="empty response body"):
        plugin._http_json(base + "/vep")


def test_http_json_rejects_invalid_json(plugin, stub_server):
    stub_server.responder = lambda record: (200, "<html>not json</html>")
    base = _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="did not return valid JSON"):
        plugin._http_json(base + "/vep")


def test_http_json_raises_on_http_error(plugin, stub_server):
    stub_server.responder = lambda record: (500, "engine exploded")
    base = _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="HTTP 500"):
        plugin._http_json(base + "/vep")


def test_http_json_raises_when_host_unreachable(plugin):
    unreachable = "http://127.0.0.1:{0}/vep".format(_free_port())

    with pytest.raises(RuntimeError, match="Could not reach"):
        plugin._http_json(unreachable)


def test_api_key_header_is_sent_only_to_ncbi(plugin, stub_server, monkeypatch):
    monkeypatch.setenv("NCBI_API_KEY", "secret-key")
    base = _point_plugin_at_stub(plugin, stub_server)
    # The plugin keys the API key off the NCBI host substring in the URL.
    plugin.NCBI_ESEARCH_URL = base + "/eutils.ncbi.nlm.nih.gov/esearch"
    stub_server.responder = lambda record: (200, json.dumps({"esearchresult": {"idlist": []}}))

    plugin._http_json(plugin.NCBI_ESEARCH_URL, form={"db": "clinvar"})
    plugin._http_json(plugin.GNOMAD_GRAPHQL_URL, json_payload={"query": "q"})

    ncbi_request, gnomad_request = stub_server.requests
    assert ncbi_request["headers"].get("api_key") == "secret-key"
    assert "api_key" not in gnomad_request["headers"]


def test_api_key_header_absent_without_environment_variable(plugin, stub_server, monkeypatch):
    monkeypatch.delenv("NCBI_API_KEY", raising=False)
    base = _point_plugin_at_stub(plugin, stub_server)
    plugin.NCBI_ESEARCH_URL = base + "/eutils.ncbi.nlm.nih.gov/esearch"
    stub_server.responder = lambda record: (200, json.dumps({"esearchresult": {"idlist": []}}))

    plugin._http_json(plugin.NCBI_ESEARCH_URL, form={"db": "clinvar"})

    assert "api_key" not in stub_server.requests[0]["headers"]


# ---------------------------------------------------------------------------
# ClinVar annotation
# ---------------------------------------------------------------------------
def test_clinvar_records_returns_summaries(plugin, stub_server):
    esearch_body = {
        "esearchresult": {"idlist": ["111", "222"]},
        "idlist": ["111", "222"],
    }
    esummary_body = {
        "result": {
            "uids": ["111", "222"],
            "111": {"title": "BRCA1 variant A", "clinical_significance": "Pathogenic"},
            "222": {"title": "BRCA1 variant B", "clinical_significance": "Benign"},
        },
        "uids": ["111", "222"],
    }
    stub_server.responder = _routing_responder(
        [("/esearch", (200, json.dumps(esearch_body))),
         ("/esummary", (200, json.dumps(esummary_body)))]
    )
    _point_plugin_at_stub(plugin, stub_server)

    result = plugin._clinvar_records("BRCA1[gene]")

    assert result["clinvar_uids"] == ["111", "222"]
    assert len(result["records"]) == 2
    assert {record["title"] for record in result["records"]} == {
        "BRCA1 variant A",
        "BRCA1 variant B",
    }


def test_clinvar_records_raises_when_summaries_missing(plugin, stub_server):
    esearch_body = {"esearchresult": {"idlist": ["999"]}, "idlist": ["999"]}
    stub_server.responder = _routing_responder(
        [("/esearch", (200, json.dumps(esearch_body))),
         ("/esummary", (200, json.dumps({"result": {"uids": []}})))]
    )
    _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="no summary records"):
        plugin._clinvar_records("BRCA1[gene]")


# ---------------------------------------------------------------------------
# gnomAD frequency annotation
# ---------------------------------------------------------------------------
def test_gnomad_frequency_returns_variant(plugin, stub_server):
    variant = {
        "variantId": "1-1234-A-G",
        "genome": {"af": 0.001, "an": 1000, "ac": 1},
        "exome": {"af": 0.002, "an": 2000, "ac": 4},
    }
    stub_server.responder = lambda record: (200, json.dumps({"data": {"variant": variant}}))
    _point_plugin_at_stub(plugin, stub_server)

    result = plugin._gnomad_frequency("1-1234-A-G")

    assert result["variantId"] == "1-1234-A-G"
    assert result["genome"]["af"] == 0.001


def test_gnomad_frequency_raises_when_variant_absent(plugin, stub_server):
    stub_server.responder = lambda record: (200, json.dumps({"data": {"variant": None}}))
    _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="no record for variant"):
        plugin._gnomad_frequency("1-9999-A-T")


def test_gnomad_frequency_raises_on_graphql_errors(plugin, stub_server):
    stub_server.responder = lambda record: (
        200,
        json.dumps({"errors": [{"message": "bad hgvs"}]}),
    )
    _point_plugin_at_stub(plugin, stub_server)

    with pytest.raises(RuntimeError, match="reported errors"):
        plugin._gnomad_frequency("not-a-valid-hgvs")
