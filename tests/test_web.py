import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from yt2mp3 import engine, web


@pytest.fixture
def server(tmp_path):
    saved = tmp_path / "Song [abc].mp3"
    saved.write_bytes(b"ID3 fake mp3")
    requests = []

    def fake_download(request, listener):
        requests.append(request)
        listener({"type": "item", "title": "Song"})
        if "fail" in request.url:
            raise engine.DownloadFailed("That post is private.")
        listener({"type": "saved", "path": str(saved)})
        return engine.Result(files=[saved])

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(web.Jobs(fake_download), {"127.0.0.1"}))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection(*httpd.server_address, timeout=5)
        default = {"Content-Type": "application/json"} if body is not None else {}
        data = json.dumps(body) if isinstance(body, dict) else body
        connection.request(method, path, body=data, headers={**default, **(headers or {})})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    call.requests = requests
    yield call
    httpd.shutdown()
    httpd.server_close()


def wait_for(call, job_id):
    for _ in range(100):
        job = json.loads(call("GET", f"/api/jobs/{job_id}")[2])
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job never finished")


def test_page_and_info(server):
    status, headers, body = server("GET", "/")
    assert status == 200 and b"yt2mp3" in body and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    info = json.loads(server("GET", "/api/info")[2])
    assert info["formats"][0] == "auto" and info["folder"]


def test_job_lifecycle_and_download_of_its_files(server):
    status, _, body = server("POST", "/api/jobs", {"url": "https://youtu.be/jNQXAC9IVRw", "format": "mp3",
                                                    "bitrate": 320, "limit": "5", "newOnly": True,
                                                    "slides": "1,5", "sound": False})
    assert status == 202
    job = wait_for(server, json.loads(body)["id"])
    assert job["status"] == "done" and job["title"] == "Song" and job["message"] == "Saved 1 file"
    request = server.requests[-1]
    assert (request.format, request.bitrate, request.limit, request.new_only) == ("mp3", 320, 5, True)
    assert (request.slides, request.sound) == ("1,5", False)
    assert [j["id"] for j in json.loads(server("GET", "/api/jobs")[2])] == [job["id"]]
    status, headers, data = server("GET", job["files"][0]["url"])
    assert status == 200 and data == b"ID3 fake mp3" and "attachment" in headers["Content-Disposition"]
    assert server("GET", f"/files/{job['id']}/1/other.mp3")[0] == 404
    assert server("GET", "/files/999/0/x")[0] == 404


def test_failures_are_reported_on_the_job(server):
    job = wait_for(server, json.loads(server("POST", "/api/jobs", {"url": "https://x.com/fail/status/1"})[2])["id"])
    assert job["status"] == "failed" and job["message"] == "That post is private."


@pytest.mark.parametrize(("body", "headers", "status"), [
    ("url=https://youtu.be/x", {"Content-Type": "application/x-www-form-urlencoded"}, 403),  # cross-site form
    ({"url": "https://youtu.be/x"}, {"Host": "evil.example:8008"}, 403),  # DNS rebinding
    ({"url": "file:///etc/passwd"}, {}, 400),
    ({"url": "https://youtu.be/x", "format": "exe"}, {}, 400),
    ({"url": "https://youtu.be/x", "bitrate": "loud"}, {}, 400),
    ("[1, 2]", {"Content-Type": "application/json"}, 400),
])
def test_rejects_cross_site_and_invalid_requests(server, body, headers, status):
    assert server("POST", "/api/jobs", body, headers)[0] == status
    assert not server.requests


def test_rejects_foreign_host_for_reads_too(server):
    assert server("GET", "/api/info", headers={"Host": "evil.example"})[0] == 403


def test_saved_files_are_kept_even_if_a_later_listener_event_is_missed(tmp_path):
    path = Path(tmp_path / "a.mp3")
    jobs = web.Jobs(lambda request, listener: engine.Result(files=[path]))
    job = jobs.start(engine.Request("https://youtu.be/jNQXAC9IVRw"))
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.01)
    assert job.files == [path]
