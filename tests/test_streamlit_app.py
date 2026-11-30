from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_streamlit_app_renders_all_tabs_without_widget_id_errors():
    app_path = Path(__file__).resolve().parents[1] / "app.py"

    app = AppTest.from_file(str(app_path)).run()

    assert not app.exception


def test_streamlit_app_renders_short_knockout_scenario():
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path))
    app.session_state["live_prediction_probability"] = 0.3
    app.session_state["live_market_implied_probability"] = 0.5
    app.session_state["live_derivative_type"] = "knock_out"
    app.session_state["live_strike"] = 105.0

    app.run()

    assert not app.exception
