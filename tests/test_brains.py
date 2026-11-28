import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from rca_investigator.llm import CloudClient, LLMError, brain_label
from rca_investigator.web import create_app


class FakeCloud(BaseHTTPRequestHandler):
    """A tiny OpenAI-compatible server: plain, JSON and streamed replies."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeCloud.last = {"body": body, "auth": self.headers.get("Authorization")}
        if body["model"] == "broken":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"overloaded")
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in ["Cloud ", "says ", "hello."]:
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        content = ('```json\n{"facts": []}\n```' if "response_format" in body
                   else "A plain cloud answer.")
        reply = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(reply)


@pytest.fixture(scope="module")
def cloud_url():
    server = HTTPServer(("127.0.0.1", 0), FakeCloud)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_cloud_client_chat_json_and_stream(cloud_url):
    client = CloudClient(cloud_url, "fast-model", api_key="secret")
    assert client.chat("hi") == "A plain cloud answer."
    assert FakeCloud.last["auth"] == "Bearer secret"
    assert client.chat_json("facts?", {"type": "object"}) == {"facts": []}
    assert "".join(client.chat_stream("hi")) == "Cloud says hello."
    assert client.host == "127.0.0.1"


def test_cloud_errors_are_reported(cloud_url):
    with pytest.raises(LLMError, match="500"):
        CloudClient(cloud_url, "broken").chat("hi")
    with pytest.raises(LLMError, match="cannot reach"):
        CloudClient("http://127.0.0.1:9/v1", "x", timeout=2).chat("hi")


def test_brain_labels():
    assert brain_label("qwen2.5:3b").startswith("Small")
    assert brain_label("qwen2.5:7b").startswith("Bigger")
    assert brain_label("llama3.1:70b").startswith("Large")


def test_choosing_the_cloud_brain(cloud_url):
    class Local:
        def chat(self, prompt, system=None, json_schema=None, temperature=0.1):
            return "local answer"

    app = TestClient(create_app(memory_dir=None, vision={}, brains={
        "local:qwen2.5:3b": lambda: Local(), "cloud": lambda: CloudClient(cloud_url, "fast-model")}))
    info = app.get("/api/info").json()
    assert {b["id"] for b in info["brains"]} == {"local:qwen2.5:3b", "cloud"}
    assert info["default_brain"] == "local:qwen2.5:3b"
    assert next(b for b in info["brains"] if b["where"] == "cloud")["label"].startswith("Cloud")

    def ask(brain):
        sid = "brain-test-" + "".join(c if c.isalnum() else "-" for c in brain or "none")
        return app.post("/api/chat", json={"session": sid[:60],
                                           "message": "What is a root cause analysis exactly?",
                                           "brain": brain}).text

    assert "Cloud says hello." in ask("cloud").replace('", "', "")
    assert "local answer" in ask("local:qwen2.5:3b")
    assert "local answer" in ask("made-up-brain")  # unknown choices fall back to the default
    trace = app.get("/api/admin/traces").json()
    assert any(d["route"] == "brain" for t in trace for d in t["decisions"])
