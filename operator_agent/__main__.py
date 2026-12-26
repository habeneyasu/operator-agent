"""python -m operator_agent <command>

  describe   print what the health check answers (no network)
  relay      run the operator front door over the Sim Hours relay (needs SIMHOURS_RELAY_KEY in .env)
"""

from __future__ import annotations

import faulthandler
import json
import os
import signal
import sys

from .llm import OpenAICompatible, load_env
from .mcp_io import world_factory
from .service import OperatorService


def main(argv: list[str]) -> int:
    load_env()
    cmd = argv[0] if argv else ""
    if cmd == "describe":
        svc = OperatorService(model=None, transport_factory=world_factory)  # type: ignore[arg-type]
        print(json.dumps(svc.describe(), indent=2))
        return 0
    if cmd == "relay":
        from .relay import RELAY_URL, Relay
        key = os.environ.get("SIMHOURS_RELAY_KEY", "")
        if not key.startswith("swrelay."):
            print("SIMHOURS_RELAY_KEY is missing from .env (Sim Hours shows it once when the endpoint is registered "
                  "with transport: relay)", file=sys.stderr)
            return 2
        svc = OperatorService(model=OpenAICompatible.from_env(), transport_factory=world_factory,
                              deliver_deadline_s=float(os.environ.get("DELIVER_DEADLINE_S", "60")))
        resumed = svc.resume_open_session()
        if resumed:
            print(f"[relay] resumed open session {resumed}")
        relay = Relay(svc, key, url=os.environ.get("SIMHOURS_RELAY_URL") or RELAY_URL)
        signal.signal(signal.SIGTERM, relay.stop)
        faulthandler.register(signal.SIGUSR1, all_threads=True)  # kill -USR1 <pid>: every thread's stack to the log
        try:
            relay.run_forever()
        except KeyboardInterrupt:
            pass
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
