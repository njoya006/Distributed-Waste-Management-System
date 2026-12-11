# Local lab: Feature 18 stand-in on :8001, analytics API on :8006, poller every 5 s,
# read model in memory. No database or Docker needed. Run from services/analytics:
#     python -m lab.run
import os
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import uvicorn

from lab.locations_mock import ReportStore, create_mock
from lab.tokens import TokenSigner

MOCK_PORT, API_PORT = 8001, 8006


def main() -> None:
    signer = TokenSigner()
    # Set before the app reads its settings.
    os.environ["AUTH_PUBLIC_KEY"] = signer.public_pem
    os.environ["READ_MODEL_BACKEND"] = "memory"

    from app.main import create_app
    from app.poller import Poller
    from app.readmodel import MemoryReadModel

    store = ReportStore()
    # A minute back, so the seed is already older than the first data_as_of.
    store.seed(300, datetime.now(UTC) - timedelta(minutes=1))
    read_model = MemoryReadModel()
    servers = [
        uvicorn.Server(uvicorn.Config(create_mock(store), port=MOCK_PORT, log_level="warning")),
        uvicorn.Server(uvicorn.Config(create_app(read_model), port=API_PORT, log_level="warning")),
    ]
    for server in servers:
        threading.Thread(target=server.run, daemon=True).start()
    while not all(server.started for server in servers):
        time.sleep(0.1)

    stop = threading.Event()
    client = httpx.Client(base_url=f"http://127.0.0.1:{MOCK_PORT}", timeout=10)
    # Interim per #250: the poller uses an admin token until a service login exists.
    poller = Poller(
        read_model, client, signer.token("admin", "district-douala-01"), 500, timedelta(seconds=10)
    )
    threading.Thread(target=poller.run, args=(5, stop), daemon=True).start()

    supervisor = signer.token("supervisor", "district-douala-01", lifetime=timedelta(hours=8))
    citizen = signer.token("citizen", "district-douala-01", lifetime=timedelta(hours=8))
    today = datetime.now(UTC).date()
    period = f"from={today - timedelta(days=30)}T00:00:00Z&to={today + timedelta(days=1)}T00:00:00Z"
    print(
        f"""
Analytics lab running (Ctrl+C to stop)
  Feature 18 stand-in : http://localhost:{MOCK_PORT}/reports   (300 seeded reports)
  Analytics API       : http://localhost:{API_PORT}/docs

Supervisor token (district-douala-01):
{supervisor}

Citizen token (expect 403):
{citizen}

Try:
  curl -H "Authorization: Bearer $TOKEN" "http://localhost:{API_PORT}/api/v1/analytics/volume/summary?{period}"
  curl -H "Authorization: Bearer $TOKEN" "http://localhost:{API_PORT}/api/v1/analytics/volume/areas?{period}&precision=6"
  curl -X POST "http://localhost:{MOCK_PORT}/lab/activity?new=10&changed=10"  # new reports
"""
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
        for server in servers:
            server.should_exit = True


if __name__ == "__main__":
    main()
