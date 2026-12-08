import argparse
import json
from pathlib import Path
import uvicorn
from clinical_warrant.interfaces.http.app import create_app
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository
from clinical_warrant.shared.domain.interview_contracts import RunConfig

parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=("mock", "live"), default="mock")
parser.add_argument("--db", default="runtime-data/interview-demo.sqlite3")
parser.add_argument("--config", help="UTF-8 JSON with run_config, task_policy, and knowledge_bundle")
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()
config = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else {}
required_settings = {"model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts"}
if args.mode == "live" and (not isinstance(config.get("run_config"), dict)
                            or not required_settings <= config["run_config"].keys()):
    parser.error("live mode requires explicit run_config model, limits, time_anchor and max_attempts")
repository = InterviewRepository(args.db)
run_config = RunConfig(**config["run_config"]) if "run_config" in config else None
uvicorn.run(create_app(mode=args.mode, repository=repository,
                       task_policy=config.get("task_policy"), knowledge_bundle=config.get("knowledge_bundle"),
                       config=run_config), host=args.host, port=args.port, workers=1)
