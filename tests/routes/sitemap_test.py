import xml.etree.ElementTree as ET

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.commands.generate_sitemap as generate_sitemap
from app.constants import BASE_URL
from app.routes import static

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def test_sitemap_xml_route_serves_generated_urls_and_excludes_authenticated(
    tmp_path, monkeypatch
):
    build_dir = tmp_path / "client_build"
    (build_dir / "assets").mkdir(parents=True)
    (build_dir / "index.html").write_text("<!doctype html><title>spa shell</title>")

    monkeypatch.setattr(static, "root", tmp_path)
    monkeypatch.setattr(static, "JAVASCRIPT_CLIENT_BUILD_DIR", "client_build")
    monkeypatch.setattr(generate_sitemap.sitemap, "output", build_dir / "sitemap.xml")

    output_path = generate_sitemap.perform()
    assert output_path == build_dir / "sitemap.xml"

    spa_app = FastAPI()
    static.mount_public_directory(spa_app)

    with TestClient(spa_app) as client:
        response = client.get("/sitemap.xml")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")

    xml_root = ET.fromstring(response.text)
    locs: set[str] = set()
    for url_node in xml_root.findall("sm:url", SITEMAP_NS):
        loc_node = url_node.find("sm:loc", SITEMAP_NS)
        assert loc_node is not None and loc_node.text is not None
        locs.add(loc_node.text)

    base = BASE_URL.rstrip("/")
    assert f"{base}/" in locs
    assert f"{base}/login" in locs
    assert f"{base}/home" not in locs
    assert f"{base}/form" not in locs
    assert f"{base}/logout" not in locs
