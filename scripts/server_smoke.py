"""Offline Linux verification of the actual generated-code execution boundary."""

import json
import tempfile
from pathlib import Path

from qovest_eval.evaluation.backtest import SandboxRunner, compare_output, reference
from qovest_eval.models import write_json
from qovest_eval.settings import ROOT, load_settings


def main():
    config = load_settings("configs/profiles/research40.yaml").config["backtest"]
    runner = SandboxRunner(config)
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        code = directory / "strategy.py"
        code.write_text("""import json,argparse
p=argparse.ArgumentParser();p.add_argument('--input');a=p.parse_args();d=json.load(open(a.input))
w=d['positions'];prices=d['prices'];last=0;gross=net=1;returns=[];turnover=0
for i,weight in enumerate(w):
 r=weight*(prices[i+1]/prices[i]-1);t=abs(weight-last);last=weight;gross*=1+r;net*=1+r-d['cost']*t;returns.append(r-d['cost']*t);turnover+=t
print(json.dumps(dict(positions=w,net_interval_returns=returns,gross_total_return=gross-1,net_total_return=net-1,total_absolute_turnover=turnover)))
""")
        data = {
            "prices": [100, 110, 99, 108.9, 108.9, 119.79],
            "positions": [0, 1, 1, 0, 1],
            "cost": 0.001,
        }
        result = runner.run(code, data, directory / "base")
        assert result["status"] == "executed", result
        assert compare_output(result["output"], reference(data))["passed"]
        code.write_text("""import os,json,socket
exposed=os.path.exists('/home/ubuntu/qovest-eval/.private/session.cookies')
fork=False
try: os.fork();fork=True
except OSError: pass
internet=False
try:
 s=socket.create_connection(('8.8.8.8',53),timeout=1);internet=True;s.close()
except OSError: pass
print(json.dumps(dict(credential_path_exposed=exposed,fork_allowed=fork,internet=internet)))
""")
        denied = runner.run(code, {}, directory / "denial")
        assert denied["status"] == "executed", denied
        assert denied["output"] == dict(
            credential_path_exposed=False, fork_allowed=False, internet=False
        ), denied
        code.write_text('print("{\\"x\\": NaN}")')
        bad = runner.run(code, {}, directory / "nonfinite")
        assert bad["status"] == "invalid_output", bad
        output = {
            "status": "passed",
            "oracle_comparison": True,
            "network_blocked": True,
            "credential_home_not_mounted": True,
            "process_creation_denied": True,
            "nonfinite_output_rejected": True,
            "engine": runner.capability(),
        }
        write_json(ROOT / "work/server-sandbox-validation.json", output)
        print(json.dumps(output))


if __name__ == "__main__":
    main()
