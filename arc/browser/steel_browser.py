"""Steel remote browser sessions.

Local runs stay local: when ``STEEL_API_KEY`` is unset, ``steel_session`` yields
``None`` and the browser subsystem keeps its local Chromium launch.
"""

import os
from contextlib import contextmanager


@contextmanager
def steel_session():
    if not os.environ.get("STEEL_API_KEY", "").strip():
        yield None
        return
    from steel import Steel
    with Steel(max_retries=0) as client:
        session = client.sessions.create(api_timeout=900000, inactivity_timeout=300000)
        try:
            yield session.websocket_url
        finally:
            client.sessions.release(session.id)
