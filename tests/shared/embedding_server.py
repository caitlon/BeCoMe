"""A local HTTP server that answers like a hosted ``/embeddings`` endpoint."""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding

VECTOR_SIZE = 8


class EmbeddingHandler(BaseHTTPRequestHandler):
    """Answers any POST with one vector for each input text.

    The vector is hashed from the text, so a test about the similarity of two documents gets
    vectors that differ with their content. A handler with other vectors overrides
    :meth:`vectors`.
    """

    def vectors(self, inputs: list[str]) -> list[list[float]]:
        """Embed the texts of one request.

        :param inputs: The texts.
        :return: One vector of :data:`VECTOR_SIZE` numbers for each text.
        """
        return DeterministicFakeEmbedding(size=VECTOR_SIZE).embed_documents(inputs)

    def do_POST(self) -> None:
        """Answer with the vectors, in the shape of the OpenAI API."""
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        inputs = body.get("input", [""])
        if isinstance(inputs, str):
            inputs = [inputs]
        self.reply(
            200,
            {
                "data": [
                    {"embedding": vector, "index": i}
                    for i, vector in enumerate(self.vectors(inputs))
                ],
                "model": body.get("model", "fake"),
                "usage": {"prompt_tokens": 0, "total_tokens": 0},
            },
        )

    def reply(self, status: int, payload: dict[str, Any]) -> None:
        """Send one JSON answer.

        :param status: The HTTP status.
        :param payload: The body.
        """
        response = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format_str: str, *args: Any) -> None:
        """Keep the output of pytest free of one line for each request."""


@contextmanager
def serve(handler: type[BaseHTTPRequestHandler]) -> Iterator[str]:
    """Run a server on a free loopback port for as long as the block lasts.

    :param handler: The class that answers its requests.
    :yield: The base URL an embeddings client takes.
    """
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
