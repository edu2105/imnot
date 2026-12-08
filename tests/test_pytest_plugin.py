"""The pytest plugin (imnot/pytest_plugin.py), run inside throwaway projects with pytester.

Each project runs in its own pytest process: that is how a user gets the plugin (through the entry
point), and an in-process run would re-import httpx halfway (pytester restores sys.modules).
"""

from __future__ import annotations

import subprocess
import sys
import time

from imnot.client import ImnotClient, ImnotError

PARTNER_YAML = """\
partner: staylink
datapoints:
  - name: rooms
    pattern: fetch
    endpoints:
      - method: GET
        path: /staylink/rooms
        response:
          status: 200
  - name: hotels
    pattern: paginated
    pagination:
      style: page_number_url
      items_field: results
      next_url_field: next
      previous_url_field: previous
    endpoints:
      - method: GET
        path: /staylink/hotels
        response:
          status: 200
"""

TEST_ROOMS = """\
import httpx

def test_rooms(imnot_session):
    imnot_session.set_payload("staylink", "rooms", {"rooms": 3})
    response = httpx.get(imnot_session.url + "/staylink/rooms?hotel=H1", headers=imnot_session.headers)
    assert response.json() == {"rooms": 3}
    assert imnot_session.requests()[0]["query"] == "hotel=H1"
"""


def make_partner(pytester, directory="partners", yaml_text=PARTNER_YAML):
    partner_dir = pytester.path / directory / "staylink"
    partner_dir.mkdir(parents=True)
    (partner_dir / "partner.yaml").write_text(yaml_text)
    return partner_dir


def wait_until_up(url):
    with ImnotClient(url, timeout=1.0) as client:
        for _ in range(150):
            try:
                client.health()
                return
            except ImnotError:
                time.sleep(0.1)
    raise AssertionError(f"imnot did not start at {url}")


def test_fixtures_start_a_server_from_the_rootdir_partners(pytester):
    make_partner(pytester)
    pytester.makepyfile(TEST_ROOMS)
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_server_is_started_once_and_each_test_gets_its_own_session(pytester):
    make_partner(pytester)
    pytester.makepyfile(
        """
        seen = []

        def test_one(imnot, imnot_session):
            seen.append((imnot.url, imnot_session.id))

        def test_two(imnot, imnot_session):
            seen.append((imnot.url, imnot_session.id))
            assert seen[0][0] == seen[1][0]
            assert seen[0][1] != seen[1][1]
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=2)


def test_pagination_links_use_the_real_port_and_payload_files_are_seeded(pytester):
    partner_dir = make_partner(pytester)
    (partner_dir / "payloads").mkdir()
    (partner_dir / "payloads" / "hotels.json").write_text('[{"id": 1}, {"id": 2}, {"id": 3}]')
    pytester.makepyfile(
        """
        import httpx

        def test_next_link(imnot):
            page = httpx.get(imnot.url + "/staylink/hotels?size=2").json()
            assert page["next"].startswith(imnot.url + "/staylink/hotels")
            assert httpx.get(page["next"]).json()["results"] == [{"id": 3}]
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_partners_dir_ini_option_is_relative_to_the_rootdir_not_the_cwd(pytester, monkeypatch):
    make_partner(pytester, directory="mocks/partners")
    pytester.makeini("[pytest]\nimnot_partners_dir = mocks/partners\n")
    pytester.makepyfile(TEST_ROOMS)
    monkeypatch.chdir(pytester.mkdir("elsewhere"))
    result = pytester.runpytest_subprocess("-c", str(pytester.path / "tox.ini"), str(pytester.path))
    result.assert_outcomes(passed=1)


def test_missing_partners_dir_fails_with_a_clear_message(pytester):
    pytester.makepyfile(TEST_ROOMS)
    result = pytester.runpytest_subprocess()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*imnot: partners directory not found: *partners", "*imnot_partners_dir*"])


def test_broken_partner_yaml_fails_the_run_and_shows_the_server_output(pytester):
    make_partner(pytester, yaml_text=PARTNER_YAML.replace("pattern: fetch", "pattern: fetchh"))
    pytester.makepyfile(TEST_ROOMS)
    result = pytester.runpytest_subprocess()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*imnot did not start (exited with code 1)*", "*fetchh*"])


def test_server_that_is_not_ready_in_time_fails_and_is_stopped(pytester):
    make_partner(pytester)
    pytester.makeini("[pytest]\nimnot_startup_timeout = 0\n")
    pytester.makepyfile(TEST_ROOMS)
    result = pytester.runpytest_subprocess()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*imnot did not start (not ready in 0 s)*"])


def test_start_is_retried_once_when_the_free_port_was_taken(pytester):
    make_partner(pytester)
    pytester.makeconftest(
        """
        from imnot import pytest_plugin

        real_start, calls = pytest_plugin._start_server, []

        def port_taken_the_first_time(*args):
            calls.append(args)
            if len(calls) == 1:
                raise RuntimeError("imnot did not start (exited with code 1).\\n[Errno 98] Address already in use")
            return real_start(*args)

        pytest_plugin._start_server = port_taken_the_first_time
        """
    )
    pytester.makepyfile(TEST_ROOMS + "\n    from conftest import calls\n    assert len(calls) == 2\n")
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_inherited_imnot_env_vars_do_not_reach_the_server(pytester, monkeypatch):
    make_partner(pytester)
    pytester.makepyfile(TEST_ROOMS)
    monkeypatch.setenv("IMNOT_ADMIN_KEY", "a-key-from-the-developers-shell")
    monkeypatch.setenv("IMNOT_BIND_PORT", "1")
    monkeypatch.setenv("IMNOT_PARTNERS_DIR", "/nonexistent")
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_imnot_url_uses_a_running_server_and_sends_the_admin_key(pytester, monkeypatch):
    from imnot.pytest_plugin import _free_port

    make_partner(pytester)
    url = f"http://127.0.0.1:{_free_port()}"
    command = [sys.executable, "-m", "imnot", "start", "--stateless", "--port", url.rsplit(":", 1)[1]]
    command += ["--partners-dir", str(pytester.path / "partners"), "--admin-key", "k" * 32]
    server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_until_up(url)
        same_server = f"\ndef test_same_server(imnot):\n    assert imnot.url == '{url}'\n"
        pytester.makepyfile(TEST_ROOMS + same_server)
        monkeypatch.setenv("IMNOT_ADMIN_KEY", "k" * 32)
        pytester.runpytest_subprocess(f"--imnot-url={url}").assert_outcomes(passed=2)
        monkeypatch.setenv("IMNOT_URL", url)
        pytester.runpytest_subprocess().assert_outcomes(passed=2)
        assert server.poll() is None  # the plugin never stops a server it did not start
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_imnot_url_with_nothing_listening_fails_with_a_clear_message(pytester, monkeypatch):
    pytester.makepyfile(TEST_ROOMS)
    monkeypatch.setenv("IMNOT_URL", "http://127.0.0.1:9")
    result = pytester.runpytest_subprocess()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*imnot: no server answering at http://127.0.0.1:9 (--imnot-url / IMNOT_URL)*"])


def test_no_server_is_started_when_no_test_asks_for_the_fixture(pytester):
    # No partners directory: starting a server would fail the run.
    pytester.makepyfile("def test_nothing(): pass")
    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_plugin_can_be_disabled(pytester):
    make_partner(pytester)
    pytester.makepyfile(TEST_ROOMS)
    result = pytester.runpytest_subprocess("-p", "no:imnot")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*fixture 'imnot_session' not found*"])


def test_plugin_module_imports_neither_the_server_nor_httpx():
    code = (
        "import sys, imnot.pytest_plugin; "
        "heavy = [m for m in ('fastapi', 'uvicorn', 'httpx', 'starlette', 'imnot.cli') if m in sys.modules]; "
        "assert not heavy, heavy"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_python_dash_m_imnot_runs_the_cli():
    from importlib.metadata import version

    out = subprocess.run([sys.executable, "-m", "imnot", "--version"], check=True, capture_output=True, text=True)
    assert out.stdout.strip() == f"imnot, version {version('imnot')}"
