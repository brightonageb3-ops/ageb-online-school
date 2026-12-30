"""Public SEO regression coverage using the existing isolated SQLite fixtures."""
import json
import re
import unittest
from xml.etree import ElementTree
import test_school as fixture

ROOT = "https://ageb-online-school.onrender.com"
PUBLIC = ("/", "/courses", "/trial", "/school-partnerships", "/schools")

class SearchVisibilityTest(unittest.TestCase):
    setUp = fixture.SchoolTest.setUp
    tearDown = fixture.SchoolTest.tearDown
    csrf = fixture.SchoolTest.csrf
    post = fixture.SchoolTest.post
    login = fixture.SchoolTest.login

    def test_brand_and_structured_data_visible_without_javascript(self):
        response = self.c.get("/", headers={"User-Agent":"Googlebot"})
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("<title>AGEB ONLINE SCHOOLS Uganda", body)
        self.assertIn("<h1>AGEB Online <em>Schools</em></h1>", body)
        self.assertIn('property="og:site_name" content="AGEB ONLINE SCHOOLS"', body)
        self.assertIn('name="google-site-verification" content="ISOo3uKPKw8CehIgXFaDtfaK8_YPhlQqqM9POX2CYRc"', body)
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', body, re.S)
        self.assertEqual(len(blocks), 1)
        graph = json.loads(blocks[0])["@graph"]
        sites = [node for node in graph if node["@type"] == "WebSite"]
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0]["name"], "AGEB ONLINE SCHOOLS")
        self.assertEqual(sites[0]["url"], ROOT+"/")
        self.assertEqual(sites[0]["alternateName"], ["AGEB Online Schools", "AGEB Online School"])
        org = next(node for node in graph if node["@type"] == "EducationalOrganization")
        self.assertEqual(org["name"], "AGEB ONLINE SCHOOLS")
        self.assertEqual(org["logo"], ROOT+"/static/images/ageb-logo.webp")
        self.assertNotIn("'unsafe-inline'", response.headers["Content-Security-Policy"])
        self.assertIn("public-analytics.js", body)

    def test_canonical_and_sitemap_public_only(self):
        robot = self.c.get("/robots.txt")
        self.assertEqual(robot.status_code, 200)
        self.assertIn("Sitemap: "+ROOT+"/sitemap.xml", robot.get_data(as_text=True))
        self.assertIn("Disallow: /admin/", robot.get_data(as_text=True))
        response = self.c.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        ns = {"s":"http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [node.text for node in ElementTree.fromstring(response.data).findall("s:url/s:loc", ns)]
        self.assertEqual(set(locs), {ROOT+path for path in PUBLIC})
        for path in PUBLIC:
            response = self.c.get(path, headers={"User-Agent":"Googlebot"})
            self.assertEqual(response.status_code, 200, path)
            self.assertIn('rel="canonical" href="'+ROOT+path+'"', response.get_data(as_text=True))
            self.assertNotIn("noindex", response.headers.get("X-Robots-Tag", ""))
            self.assertNotIn('name="robots" content="noindex"', response.get_data(as_text=True))
        for path in ("/login","/register","/dashboard","/admin/school-network"):
            response = self.c.get(path)
            self.assertEqual(response.headers.get("X-Robots-Tag"), "noindex", path)
            self.assertNotIn(b'application/ld+json', response.data)

    def test_authenticated_pages_keep_privacy_and_analytics_controls(self):
        self.login("admin")
        response = self.c.get("/admin/school-network")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Robots-Tag"), "noindex")
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))
        self.assertNotIn(b"public-analytics.js", response.data)
        self.assertNotIn(b'application/ld+json', response.data)
        self.assertNotIn(b"public-analytics.js", self.c.get("/").data)

    def test_rebrand_across_public_and_authenticated_views(self):
        for path in (*PUBLIC, "/login", "/register"):
            with self.c.get(path) as response:
                self.assertEqual(response.status_code, 200, path)
                self.assertIn(b"AGEB ONLINE SCHOOLS", response.data, path)
                self.assertNotRegex(response.get_data(as_text=True), r"AGEB ONLINE SCHOOL(?!S)")
        with self.c.get("/static/manifest.webmanifest") as response:
            manifest = response.get_json(force=True)
        self.assertEqual(manifest["name"], "AGEB ONLINE SCHOOLS")
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(self.c.get("/health").get_json()["status"], "ok")
        for role in ("admin", "teacher", "learner", "parent"):
            self.login(role)
            with self.c.get("/dashboard") as response:
                self.assertEqual(response.status_code, 200, role)
                self.assertIn(b"AGEB ONLINE SCHOOLS", response.data, role)
                self.assertNotRegex(response.get_data(as_text=True), r"AGEB ONLINE SCHOOL(?!S)")
