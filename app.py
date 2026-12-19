import os
from flask import Flask, render_template, jsonify

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "set-a-secret-key-in-hosting")

@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

@app.route("/")
def home():
    return render_template("index.html", whatsapp="256769793990")
@app.route("/sitemap.xml")
def sitemap():
    from flask import Response

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url>
        <loc>https://ageb-online-school.onrender.com/</loc>
    </url>
</urlset>"""

    return Response(xml, mimetype="application/xml")
@app.route("/health")
def health():
    return jsonify(status="ok", school="AGEB ONLINE SCHOOL")

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
