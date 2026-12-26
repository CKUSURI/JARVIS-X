"""Opt-in local Ollama adapter for small collections of explicit notes."""
from contextlib import closing
import hashlib
import http.client
import json
import math
import re
import socket
import threading


MODEL = "embeddinggemma:latest"
DIM = 768
LIMIT = 32
MAX_REPLY = 1024 * 1024
TIMEOUT = 8
PORT = 11434


def interrupt(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def request(path, payload):
    # No environment proxy, URL parsing, redirects, pull or cloud endpoint.
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    if path not in ("/api/tags", "/api/embed") or (data and len(data) > 192 * 1024):
        raise ValueError
    with closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=TIMEOUT)) as conn:
        conn.connect()
        timer = threading.Timer(TIMEOUT, interrupt, (conn.sock,))
        timer.start()
        try:
            conn.request("GET" if data is None else "POST", path, data,
                         {"Content-Type": "application/json", "Connection": "close"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError
                raw = response.read(MAX_REPLY + 1)
                if len(raw) > MAX_REPLY or (response.length or 0) > 0:
                    raise ValueError
        finally:
            timer.cancel()
    result = json.loads(raw.decode("utf-8"))
    if not isinstance(result, dict) or "error" in result:
        raise ValueError
    return result


def signature():
    models = request("/api/tags", None).get("models")
    if not isinstance(models, list):
        raise ValueError
    matches = [m for m in models if isinstance(m, dict) and m.get("name") == MODEL]
    if len(matches) != 1 or matches[0].get("remote_host") or matches[0].get("remote_model"):
        raise ValueError
    digest = matches[0].get("digest")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError
    return f"v1:{MODEL}:{digest}:{DIM}"


def unit(values):
    if not isinstance(values, list) or len(values) != DIM or any(
            type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise ValueError
    norm = math.hypot(*values)
    if not norm or not math.isfinite(norm):
        raise ValueError
    return [v / norm for v in values]


def encode(texts, version):
    if not 1 <= len(texts) <= LIMIT or any(not 1 <= len(t) <= 1000 for t in texts):
        raise ValueError
    reply = request("/api/embed", {"model": MODEL, "input": texts, "truncate": False})
    vectors = reply.get("embeddings")
    if (reply.get("model") != MODEL or not isinstance(vectors, list)
            or len(vectors) != len(texts) or signature() != version):
        raise ValueError
    return [unit(v) for v in vectors]


def checksum(version, key, body, vector):
    return hashlib.sha256(json.dumps([version, key, body, vector]).encode()).hexdigest()
