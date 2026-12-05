"""Start the prototype with: python run.py  (creates and seeds the database on the first run)."""
import os

from backend import create_app
from backend.config import Settings
from backend.database import Database
from backend.seed import rename_sample_people, seed

settings = Settings()
if not os.path.exists(settings.database):
    os.makedirs(os.path.dirname(settings.database), exist_ok=True)
    db = Database(settings.database)
    db.init_schema()
    info = seed(db)
    db.close()
    print(f"Created sample database with {info['bookings']} bookings. Clash demo day: {info['demo_day']}.")
else:
    db = Database(settings.database)
    db.init_schema()      # adds any new tables, such as the waitlist, to an existing database
    rename_sample_people(db)
    db.close()

app = create_app(settings)

with app.test_request_context():         # train the Ask Washington Space model now, so the first chat is instant
    from backend.web import get_service
    report = get_service().assistant_model().report
    print(f"Ask Washington Space model trained on {report['sentences']} sentences: "
          f"{report['type_accuracy']:.0%} right on the kind of space in sentences it never saw.")

if __name__ == "__main__":
    app.run(debug=False, port=int(os.environ.get("PORT", 5000)))