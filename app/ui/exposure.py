"""Is the app reachable by anyone but the person at this computer? It has no login."""
from streamlit import config

LOCAL = {"localhost", "127.0.0.1", "::1"}


def problem() -> str:
    """Streamlit reads .streamlit/config.toml only when started from the project folder."""
    open_to = []
    if config.get_option("server.address") not in LOCAL:
        open_to.append("other devices on your network")
    hosts = config.get_option("server.allowedHosts")
    if not hosts or not set(hosts) <= LOCAL:
        open_to.append("malicious websites open in your browser")
    if not open_to:
        return ""
    return (f"This app has no login and may be reachable by {' and '.join(open_to)}. Stop it, then start it from the "
            "project folder, so that the settings in `.streamlit/config.toml` apply.")
