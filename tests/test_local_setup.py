"""The local stack's ports and settings agree everywhere they are written (#47).

docker-compose.yml decides the ports of Postgres, the simulator and Grafana,
and `monitor run` decides the control plane's. The settings, .env.example, the
Makefile and the docs must name the same ones.
"""

import inspect
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from dotenv import dotenv_values
from fastapi.testclient import TestClient

import monitor.cli as cli
from monitor.config import Settings
from monitor.simulator.app import create_app

ROOT = Path(__file__).parent.parent
SERVICES = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
PAGES = [ROOT / "README.md", ROOT / "grafana/README.md", *sorted((ROOT / "docs").rglob("*.md"))]
CONTROL_PLANE_PATHS = ("usage", "cost", "inventory", "probes", "slo", "alerts", "metrics", "health")


def published(service: str) -> int:
    """The port on this machine that Compose publishes a service on."""
    (mapping,) = SERVICES[service]["ports"]
    return int(mapping.split(":")[-2])


POSTGRES, SIMULATOR, GRAFANA = (published(name) for name in ("postgres", "simulator", "grafana"))
CONTROL_PLANE = inspect.signature(cli.run).parameters["port"].default.default


def default(setting: str) -> str:
    return Settings.model_fields[setting].default


def test_the_four_services_have_different_ports() -> None:
    assert len({POSTGRES, SIMULATOR, GRAFANA, CONTROL_PLANE}) == 4


def test_the_default_settings_reach_the_compose_services() -> None:
    assert urlsplit(default("database_url")).port == POSTGRES
    assert urlsplit(default("anthropic_base_url")).port == SIMULATOR
    assert urlsplit(default("openai_base_url")).port == SIMULATOR
    assert urlsplit(default("dashboard_url")).port == GRAFANA


def test_copying_the_example_env_file_connects_to_the_compose_database() -> None:
    database = SERVICES["postgres"]["environment"]

    url = urlsplit(dotenv_values(ROOT / ".env.example")["DATABASE_URL"])
    assert (url.hostname, url.port) == ("localhost", POSTGRES)
    assert (url.username, url.password) == (
        database["POSTGRES_USER"],
        database["POSTGRES_PASSWORD"],
    )
    assert url.path == f"/{database['POSTGRES_DB']}"


def test_copying_the_example_env_file_changes_no_setting() -> None:
    assert Settings(_env_file=ROOT / ".env.example") == Settings(_env_file=None)


def test_the_example_env_file_names_only_settings_that_exist() -> None:
    names = {name.lower() for name in dotenv_values(ROOT / ".env.example")}

    assert names <= set(Settings.model_fields)


def test_compose_passes_the_seed_in_the_env_file_to_the_simulator() -> None:
    assert SERVICES["simulator"]["environment"]["SEED"] == "${SEED:-42}"


@pytest.mark.parametrize("page", PAGES, ids=lambda page: str(page.relative_to(ROOT)))
def test_a_page_names_the_ports_the_services_use(page: Path) -> None:
    body = page.read_text()

    for port, path in re.findall(r"(?:localhost|127\.0\.0\.1):(\d+)/?([a-z]*)", body):
        assert int(port) in (POSTGRES, SIMULATOR, GRAFANA, CONTROL_PLANE), f"{port}/{path}"
        if path == "d":
            assert int(port) == GRAFANA, "dashboards are served by Grafana"
        if path in CONTROL_PLANE_PATHS:
            assert int(port) == CONTROL_PLANE, f"/{path} is served by the control plane"


def test_the_http_reference_names_the_control_plane_port() -> None:
    body = (ROOT / "docs/reference/api-http.md").read_text()

    assert set(re.findall(r"127\.0\.0\.1:(\d+)", body)) == {str(CONTROL_PLANE)}


LABELLED = {
    "Grafana": GRAFANA,
    "Simulator": SIMULATOR,
    "Postgres": POSTGRES,
    "Control plane": CONTROL_PLANE,
}


@pytest.mark.parametrize("file", ["Makefile", "README.md", "docs/tutorials/quickstart.md"])
def test_each_address_is_listed_beside_its_service(file: str) -> None:
    """The demo prints these lines, and the README and the quick start repeat them."""
    listed = re.findall(
        r"^.*?(Grafana|Simulator|Postgres|Control plane)(?: \(HTTP API\))?[:| ]+[<`]?"
        r"(?:http://)?(?:localhost|127\.0\.0\.1):(\d+)",
        (ROOT / file).read_text(),
        flags=re.MULTILINE,
    )

    assert {name: int(port) for name, port in listed} == LABELLED


def test_the_simulator_listens_on_the_port_compose_publishes() -> None:
    (mapping,) = SERVICES["simulator"]["ports"]
    inside = mapping.split(":")[-1]

    assert f'"--port", "{inside}"' in (ROOT / "Dockerfile").read_text()
    assert f"localhost:{inside}/health" in SERVICES["simulator"]["healthcheck"]["test"][-1]


def test_postgres_is_ready_only_once_it_accepts_network_connections() -> None:
    """On first boot its setup server answers on the socket alone, then restarts."""
    assert "-h 127.0.0.1" in SERVICES["postgres"]["healthcheck"]["test"][-1]


@pytest.mark.parametrize("service", sorted(SERVICES))
def test_every_service_reports_when_it_is_ready(service: str) -> None:
    """`make up` waits for this, so a collect straight after it finds the simulator."""
    assert SERVICES[service]["healthcheck"]["test"]


@pytest.mark.parametrize("service", sorted(SERVICES))
def test_a_service_is_published_on_this_machine_only(service: str) -> None:
    """The database password is well known, and the simulator accepts any key (#48)."""
    (mapping,) = SERVICES[service]["ports"]

    assert mapping.startswith("127.0.0.1:")


def test_the_simulator_says_it_is_up() -> None:
    answer = TestClient(create_app(scenarios=[])).get("/health")

    assert (answer.status_code, answer.json()) == (200, {"status": "ok", "service": "simulator"})
