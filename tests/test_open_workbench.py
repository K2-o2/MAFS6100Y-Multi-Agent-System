"""The one-click launcher chooses an unused port and opens a real view."""

import socket

from tools.open_workbench import VIEWS, find_port, view_url


def test_views_match_workbench_pages():
    assert VIEWS == ("factors", "discovery", "pipeline", "improvements", "workflows", "launch")


def test_view_url_points_at_the_requested_page():
    assert view_url(8765, "factors") == "http://127.0.0.1:8765/?view=factors"


def test_find_port_skips_a_busy_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        busy = occupied.getsockname()[1]
        assert find_port(busy) > busy
