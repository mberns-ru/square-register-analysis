"""Entry point kept at the repo root for Streamlit Community Cloud.

The app lives in frontend/app.py. The hosted app at squareanalysis.streamlit.app was deployed with
"app.py" as its main file path, and Community Cloud can't change that path without deleting and redeploying
the app (which would risk losing the URL). This file just runs frontend/app.py, so both of these work:

    streamlit run app.py
    streamlit run frontend/app.py
"""

import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().parent / "frontend" / "app.py"), run_name="__main__")
