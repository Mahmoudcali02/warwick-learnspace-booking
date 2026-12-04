"""Washington Space: Flask application factory."""
from datetime import datetime
from pathlib import Path

from flask import Flask

from .config import Settings

BASE = Path(__file__).resolve().parent.parent      # the booking-app folder


def create_app(settings: Settings | None = None, clock=None) -> Flask:
    """Build the app. Tests pass their own settings (a temporary database) and a fixed clock."""
    settings = settings or Settings()
    app = Flask(__name__, template_folder=str(BASE / "frontend"), static_folder=str(BASE / "static"))
    app.config.update(SECRET_KEY=settings.secret_key, BOOKING_SETTINGS=settings,
                      BOOKING_CLOCK=clock or datetime.now,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

    from .login import make_login
    app.config["LOGIN"] = make_login(settings.login_mode)     # demo now, Warwick single sign on later

    from .analytics import ReportCache
    app.extensions["report_cache"] = ReportCache()            # shared by the dashboard and its charts

    from . import web
    web.init_app(app)

    @app.cli.command("retention")
    def retention_command():
        """Remove personal details of people who graduated over a year ago. Schedule it to run daily."""
        removed = web.get_retention().run()
        print(f"Removed personal details of {len(removed)} graduates.")

    from .auth import bp as auth_bp
    from .routes import bp as main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    return app