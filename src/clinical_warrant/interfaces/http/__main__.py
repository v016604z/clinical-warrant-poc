import argparse
import uvicorn
from clinical_warrant.interfaces.http.app import create_app

parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=("mock", "live"), default="mock")
args = parser.parse_args()
uvicorn.run(create_app(mode=args.mode), host="127.0.0.1", port=8000, workers=1)
