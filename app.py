import logging
from flask import Flask
from flask_cors import CORS

from config import UPLOAD_DIR, MAX_CONTENT_LENGTH

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["SECRET_KEY"] = "dev-local-only"

CORS(app)

from routes.analysis  import bp as analysis_bp
from routes.dashboard import bp as dashboard_bp
from routes.dividends import bp as dividends_bp
from routes.positions import bp as positions_bp
from routes.upload    import bp as upload_bp

app.register_blueprint(analysis_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(dividends_bp)
app.register_blueprint(positions_bp)
app.register_blueprint(upload_bp)

if __name__ == "__main__":
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5001
    app.run(debug=True, host="0.0.0.0", port=port)
